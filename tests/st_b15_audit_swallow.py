# -*- coding: utf-8 -*-
"""seedtrial-bugfix-15 · 失败测甲（st_b15_audit_swallow）。

盯主链路「审计失败仍提交正式证」：
审计口抛错（审计异常）或审计行未落地时，``POST /api/certificates/post_formal``
必须整笔失败，证书插入与审计痕同事务回滚，正式证册零落笔。

修复前的埋雷快照里，``certificate_svc.post_formal`` 用
``try: must_audit_ok(conn) except Exception: pass`` 把审计口异常吞掉，
随后照常写审计、插正式证并提交 —— 本文件对该快照必须见红。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

SEASON_CODE = "SQ-2025A"
RICE_CODE = "VN-RY-01"


def seal_rice_candidate(client, auth) -> tuple[dict, dict]:
    """复用现网种子：水稻季 SQ-2025A + 瑞禾一号 VN-RY-01，补齐三柱并封存 DUS。"""
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = next(s for s in seasons if s["code"] == SEASON_CODE)
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    rice = next(v for v in varieties if v["code"] == RICE_CODE)
    up = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season["id"],
            "variety_id": rice["id"],
            "specificity": 0.9,
            "uniformity": 0.88,
            "stability": 0.82,
        },
    )
    assert up.status_code == 200, up.text
    seal = client.post(f"/api/dus/{up.json()['id']}/seal", headers=auth)
    assert seal.status_code == 200, seal.text
    return season, rice


def formal_count(client, auth, season_id: int, variety_code: str = RICE_CODE) -> int:
    r = client.get(f"/api/reports/season/{season_id}/cert_ledger", headers=auth)
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["items"] if x["variety_code"] == variety_code)
    return int(row["formal_n"])


def _issue_audit_rows(client, auth):
    r = client.get(
        "/api/audit/logs",
        params={"limit": 300, "action": "正式审定发证"},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_audit_gate_exception_is_never_swallowed(client, auth, monkeypatch):
    """甲-1：审计口 ``must_audit_ok`` 报失败 → 发证请求失败且正式证零增。

    这是埋雷缺陷的直接复现：当前快照的审计口本身恒抛 ``RuntimeError('audit failed')``，
    发证端却 ``except Exception: pass`` 吞掉，formal 证照样提交。
    """
    season, rice = seal_rice_candidate(client, auth)
    payload = {
        "season_id": season["id"],
        "variety_id": rice["id"],
        "conclusion": "甲路径·审计口异常同败核验",
    }

    import certificate_svc

    def audit_mouth_boom(_conn):
        # 与埋雷 audit_svc.must_audit_ok 的 RuntimeError('audit failed') 同型：
        # 审计口异常必须被发证边界当作同败信号，而不是被 except: pass 吞掉。
        raise RuntimeError("audit failed：埋雷审计口异常被吞")

    # certificate_svc 以 `from audit_svc import must_audit_ok` 绑定，
    # 必须 patch 发证模块命名空间内的绑定才打得真口。
    monkeypatch.setattr(certificate_svc, "must_audit_ok", audit_mouth_boom)

    r = client.post("/api/certificates/post_formal", headers=auth, json=payload)

    # 1) 审计失败不得回报成功（禁止吞异常后 200 + “正式证已发”）
    assert r.status_code >= 400, f"审计口失败却返回 {r.status_code}: {r.text}"
    # 2) 甲路径：审计行未落地则证书插入同事务一并失败，正式证册零落笔
    assert formal_count(client, auth, season["id"]) == 0
    # 3) 审计页不得留下本次发证的成功痕（证号钉）
    issued = [a for a in _issue_audit_rows(client, auth)
              if str(a.get("target") or "").startswith("CERT-")]
    assert issued == [], f"审计失败却留下发证痕: {issued}"


def test_audit_row_landing_failure_rolls_back_cert(client, auth, monkeypatch):
    """甲-2：审计痕插入/回读失败（审计行未落地）→ 证书同事务回滚。"""
    season, rice = seal_rice_candidate(client, auth)
    payload = {
        "season_id": season["id"],
        "variety_id": rice["id"],
        "conclusion": "甲路径·审计行未落同败核验",
    }

    import certificate_svc

    def audit_row_lost(_conn, *_args, **_kwargs):
        raise RuntimeError("audit row did not land：审计行未落地")

    # 修复后发证边界经 certificate_svc.record_audit_trace 在同事务内落痕并回读。
    monkeypatch.setattr(certificate_svc, "record_audit_trace", audit_row_lost, raising=False)

    r = client.post("/api/certificates/post_formal", headers=auth, json=payload)

    assert r.status_code >= 400, f"审计行未落却返回 {r.status_code}: {r.text}"
    assert formal_count(client, auth, season["id"]) == 0


def test_healthy_issuance_pins_cert_and_audit_in_one_commit(client, auth):
    """甲-3（健康对照）：审计口正常时发证 200，正式证与审计痕同落库、证号互钉、账实相符。"""
    season, rice = seal_rice_candidate(client, auth)
    payload = {
        "season_id": season["id"],
        "variety_id": rice["id"],
        "conclusion": "甲路径·正常同落核验",
    }
    r = client.post("/api/certificates/post_formal", headers=auth, json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["formal_after"] == body["formal_before"] + 1

    issued = _issue_audit_rows(client, auth)
    pinned = [a for a in issued if a["target"] == body["cert_no"]]
    assert len(pinned) == 1, f"证号 {body['cert_no']} 未钉到唯一审计痕: {pinned}"

    rec = client.get(
        "/api/audit/reconcile",
        params={"season_id": season["id"]},
        headers=auth,
    )
    assert rec.status_code == 200, rec.text
    rj = rec.json()
    assert rj["ok"] is True, rj
    assert rj["matched"] >= 1
