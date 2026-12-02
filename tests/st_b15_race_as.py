# -*- coding: utf-8 -*-
"""seedtrial-bugfix-15 · 争用失败测（st_b15_race_as）。

并发修段（另起）：占位键「审计证书互斥」。
两路会话并发对同一已封存品种发起正式发证、抢同一互斥键：
- 胜阵：持键完成『审计痕 + 正式证』同事务落库，返回 200；
- 败阵：只记一条「审计证书互斥争用」审计痕（含胜/败会话持锁者），返回 409，
  空痕（无有效发证审计痕）禁提交证书，正式证栏不得被败阵占用。

当前埋雷快照的发证口没有任何互斥边界，两个并发请求都会走
``must_audit_ok`` 被吞 → 各自插正式证提交（败阵占正式栏，formal_n=2），
本文件在修复前必须见红。
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

MUTEX_KEY = "审计证书互斥"
SEASON_CODE = "SQ-2025A"
RICE_CODE = "VN-RY-01"
CONTENTION_ACTION = "审计证书互斥争用"
RACE_SCRIPT = ROOT / "race_st_b15_as.py"


def seal_rice_candidate(client, auth) -> tuple[dict, dict]:
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = next(s for s in seasons if s["code"] == SEASON_CODE)
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    rice = next(v for v in varieties if v["code"] == RICE_CODE)
    up = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={"season_id": season["id"], "variety_id": rice["id"],
              "specificity": 0.9, "uniformity": 0.88, "stability": 0.82},
    )
    assert up.status_code == 200, up.text
    seal = client.post(f"/api/dus/{up.json()['id']}/seal", headers=auth)
    assert seal.status_code == 200, seal.text
    return season, rice


def make_second_dispatcher_headers() -> dict:
    """造第二个调度会话（不同 holder），返回其 Bearer 头。"""
    import db as dbmod
    import auth as authmod

    with dbmod.connect() as conn:
        row = conn.execute("SELECT id FROM users WHERE username=?",
                           ("dispatcher_b",)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users(username,password_hash,display_name,role) VALUES (?,?,?,?)",
                ("dispatcher_b", dbmod.sha_password("seedtrial"), "第二调度会话", "dispatcher"),
            )
            conn.commit()
    token = authmod.issue_token("dispatcher_b", "dispatcher")
    return {"Authorization": f"Bearer {token}"}


def _json(resp):
    try:
        return resp.json()
    except Exception:
        return {"_raw": resp.text}


def test_two_sessions_race_for_audit_cert_mutex(client, auth, monkeypatch):
    """两路并发抢键：一胜一败；败阵只留争用痕，正式证栏仅胜阵一行。"""
    season, rice = seal_rice_candidate(client, auth)
    auth_b = make_second_dispatcher_headers()

    import certificate_svc as cs

    # 确定性对撞缝：Barrier 先把两个工作线程压到抢键入口同一瞬；
    # 胜阵走完真实抢占（键行已独立事务提交）后停在缝里等待，直到败阵走完
    # 「主键冲突 → 争用痕落库 → 抛 CertMutexContended」。此时键行必然在场且
    # 未释放（胜阵尚未进入发证事务、更未 finally 释放），败阵的 INSERT 必撞主键，
    # 杜绝慢调度下一路先跑完整个临界区导致的假双胜。真实生产实现全程执行。
    barrier = threading.Barrier(2)
    loser_settled = threading.Event()
    real_acquire = getattr(cs, "acquire_audit_cert_mutex", None)
    contended_cls = getattr(cs, "CertMutexContended", None)

    def synchronized_acquire(user: str):
        barrier.wait(timeout=40)
        if real_acquire is None:  # 修复前：该边界尚不存在，放行旧链路（测试应见红）
            return None
        try:
            holder = real_acquire(user)
        except contended_cls as exc:  # type: ignore[misc]
            loser_settled.set()
            raise
        # 胜阵持键停留：等败阵争用落痕完成，再放行胜阵进入发证事务。
        assert loser_settled.wait(timeout=40), "败阵未在时限内完成争用落痕"
        return holder

    monkeypatch.setattr(cs, "acquire_audit_cert_mutex", synchronized_acquire, raising=False)

    payload = {
        "season_id": season["id"],
        "variety_id": rice["id"],
        "conclusion": "争用双请求·审计证书互斥",
    }
    results: dict[str, dict] = {}

    def fire(tag: str, headers: dict) -> None:
        try:
            r = client.post("/api/certificates/post_formal", headers=headers, json=payload)
            results[tag] = {"status": r.status_code, "json": _json(r)}
        except Exception as exc:  # TestClient 可能把服务端异常回抛到工作线程
            results[tag] = {"exc": f"{type(exc).__name__}: {exc}"}

    t_a = threading.Thread(target=fire, args=("a", auth))
    t_b = threading.Thread(target=fire, args=("b", auth_b))
    t_a.start()
    t_b.start()
    t_a.join(60)
    t_b.join(60)

    assert len(results) == 2, f"双请求未全部返回（线程仍在运行?）: {results}"
    assert "exc" not in results["a"], results["a"]
    assert "exc" not in results["b"], results["b"]

    statuses = sorted(v["status"] for v in results.values())
    assert statuses == [200, 409], f"期望一胜(200)一败(409)，实际 {results}"

    winner = next(v for v in results.values() if v["status"] == 200)
    loser = next(v for v in results.values() if v["status"] == 409)
    assert MUTEX_KEY in str(loser["json"].get("detail", "")), loser["json"]

    # 败阵不得占正式栏：该季该品种正式证恰好一行，且就是胜阵那张
    ledger = client.get(
        f"/api/reports/season/{season['id']}/cert_ledger", headers=auth
    ).json()["items"]
    row = next(x for x in ledger if x["variety_code"] == RICE_CODE)
    assert int(row["formal_n"]) == 1, f"败阵占用正式栏: {row}"

    certs = client.get(
        "/api/certificates", params={"season_id": season["id"]}, headers=auth
    ).json()["items"]
    formal = [c for c in certs if c["cert_kind"] == "formal"]
    assert len(formal) == 1, [c["cert_no"] for c in formal]
    assert formal[0]["cert_no"] == winner["json"]["cert_no"]
    assert formal[0].get("audit_ok") is True

    # 审计账：恰好一条发证痕（证号互钉）+ 恰好一条争用痕（钉占位键、记双方持锁者）
    logs = client.get("/api/audit/logs", params={"limit": 300}, headers=auth).json()["items"]
    issue = [a for a in logs if a["action"] == "正式审定发证"]
    contention = [a for a in logs if a["action"] == CONTENTION_ACTION]
    assert len(issue) == 1, [a["action"] for a in logs]
    assert issue[0]["target"] == formal[0]["cert_no"]
    assert len(contention) == 1, [a["action"] for a in logs]
    ctrace = contention[0]
    assert ctrace["target"] == MUTEX_KEY
    detail = json.loads(ctrace.get("detail_json") or "{}")
    assert detail.get("winner_holder"), detail
    assert detail.get("loser_holder"), detail
    assert detail.get("reason") == "mutex_busy", detail

    # 账实核对：唯一正式证有痕 → ok
    rec = client.get(
        "/api/audit/reconcile", params={"season_id": season["id"]}, headers=auth
    ).json()
    assert rec["ok"] is True, rec

    # 临界区结束后互斥键必须释放，不得残留占键（TTL 兜底另算）
    locks = client.get("/api/locks", headers=auth).json()["items"]
    assert not [l for l in locks if l["lock_key"] == MUTEX_KEY], locks


def test_race_script_deliverable_with_p6_target():
    """并发双请求脚本 race_st_b15_as 必须就位且带 P6 压迫指标（目标 >110）。"""
    assert RACE_SCRIPT.exists(), "缺少并发双请求脚本 race_st_b15_as.py"
    text = RACE_SCRIPT.read_text(encoding="utf-8")
    assert MUTEX_KEY in text
    assert "P6" in text
    assert "110" in text
    assert "Barrier" in text or "Thread" in text or "concurrent" in text.lower()
