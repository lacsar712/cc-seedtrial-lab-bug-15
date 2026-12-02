#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""seedtrial-bugfix-15 · 并发双请求脚本 race_st_b15_as。

场景：两路会话并发对同一已封存 DUS 的品种发起「正式发证」，抢占位键
「审计证书互斥」。服务端正确行为（甲路径·同败 + 互斥）：
  - 胜阵：200，正式证与『正式审定发证』审计痕同事务落库，证号互钉；
  - 败阵：409，只记一条『审计证书互斥争用』审计痕，正式证栏零占。

脚本做两层压迫并做账实核对：
  1) 双请求对撞轮（Barrier 同时放行）：统计真实相撞轮（一胜一败且败阵点名
     互斥键）与错峰串行轮（[200,200]，键已释放后的合法连发）；确定性相撞
     断言在 tests/st_b15_race_as.py 的抢键缝内完成；
  2) P6 压迫波（6 并发车道、P6_TOTAL 个请求），统计互斥决策落账数
     p6_score = 成功发证数 + 争用数，目标 p6_score > 110，
     且正式证增量 == 200 数、发证审计痕增量 == 正式证增量、争用痕增量 == 409 数、
     /api/audit/reconcile 账实相符。

用法：
  python3 race_st_b15_as.py                 # 连 http://127.0.0.1:12720，不通则自启临时服务
  python3 race_st_b15_as.py --base-url http://127.0.0.1:12720
  python3 race_st_b15_as.py --rounds 20 --p6-total 132
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

MUTEX_KEY = "审计证书互斥"
ISSUE_ACTION = "正式审定发证"
CONTENTION_ACTION = "审计证书互斥争用"
SEASON_CODE = "SQ-2025A"
RICE_CODE = "VN-RY-01"
P6_CONCURRENCY = 6
P6_TARGET = 110

try:
    import httpx
except ImportError:  # 给出可操作的依赖提示
    print("缺少 httpx，请先安装 requirements.txt（pip install -r requirements.txt）", file=sys.stderr)
    raise


def log(msg: str) -> None:
    print(f"[race_st_b15_as] {msg}", flush=True)


def wait_health(base_url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base_url}/api/health", timeout=2.0)
            if r.status_code == 200 and r.json().get("ok"):
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def spawn_server(db_path: Path) -> tuple[subprocess.Popen, str, Path]:
    """用当前解释器拉起 uvicorn，使用独立压力库；返回进程、base_url 与日志路径。"""
    port = 18080 + (os.getpid() % 500)
    log_path = db_path.parent / "uvicorn.log"
    log_fh = open(log_path, "wb")  # 服务端日志直接落文件，避免 PIPE 缓冲填满导致子进程阻塞
    env = dict(os.environ)
    env["SEEDTRIAL_DB"] = str(db_path)
    env["SEEDTRIAL_STATIC"] = str(FRONTEND)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app",
         "--app-dir", str(BACKEND), "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        cwd=str(ROOT),
    )
    log_fh.close()  # 子进程已继承该 fd；父进程关闭自己的句柄不影响服务
    base_url = f"http://127.0.0.1:{port}"
    if not wait_health(base_url, timeout=90):
        tail = ""
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
        except Exception:
            pass
        raise RuntimeError(f"自启服务未就绪: {base_url}（日志 {log_path}）\n{tail}")
    log(f"已自启压力服务 {base_url}（db={db_path}，日志={log_path}）")
    return proc, base_url, log_path


def prepare_sealed_variety(client: httpx.Client, headers: dict) -> tuple[int, int]:
    seasons = client.get("/api/trials/seasons", headers=headers).json()["items"]
    season = next(s for s in seasons if s["code"] == SEASON_CODE)
    varieties = client.get("/api/trials/varieties", headers=headers).json()["items"]
    rice = next(v for v in varieties if v["code"] == RICE_CODE)
    up = client.post(
        "/api/dus/reviews",
        headers=headers,
        json={"season_id": season["id"], "variety_id": rice["id"],
              "specificity": 0.9, "uniformity": 0.88, "stability": 0.82},
    )
    up.raise_for_status()
    seal = client.post(f"/api/dus/{up.json()['id']}/seal", headers=headers)
    seal.raise_for_status()
    return int(season["id"]), int(rice["id"])


def post_formal(client: httpx.Client, headers: dict, season_id: int, variety_id: int) -> dict:
    try:
        r = client.post(
            "/api/certificates/post_formal",
            headers=headers,
            json={"season_id": season_id, "variety_id": variety_id,
                  "conclusion": "race_st_b15_as 压力发证"},
            timeout=60.0,
        )
        try:
            body = r.json()
        except Exception:
            body = {"_raw": r.text[:300]}
        return {"status": r.status_code, "body": body}
    except Exception as exc:
        return {"status": -1, "body": {"exc": f"{type(exc).__name__}: {exc}"}}


def double_race_round(client, headers, season_id, variety_id, barrier) -> list[dict]:
    """Barrier 同时放行的双请求对撞。"""
    out: list[dict] = [None, None]  # type: ignore[list-item]

    def worker(idx: int) -> None:
        barrier.wait(timeout=60)
        out[idx] = post_formal(client, headers, season_id, variety_id)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    return [o for o in out if o is not None]


def _audit_rows_by_action(client: httpx.Client, headers: dict, action: str) -> list[dict]:
    """按 action 过滤取审计痕（接口 limit 上限 300；默认压迫规模每动作 ≤152 行）。"""
    r = client.get(
        "/api/audit/logs",
        params={"action": action, "limit": 300},
        headers=headers,
        timeout=30.0,
    )
    r.raise_for_status()
    return r.json()["items"]


def fetch_audit_counts(client: httpx.Client, headers: dict) -> dict:
    issue = _audit_rows_by_action(client, headers, ISSUE_ACTION)
    contention = _audit_rows_by_action(client, headers, CONTENTION_ACTION)
    return {
        "issue_rows": len(issue),
        "contention_rows": len(contention),
        "contention_keys": {a.get("target") for a in contention},
        "issue_truncated": len(issue) >= 300,
        "contention_truncated": len(contention) >= 300,
    }


def snapshot_ledger(client: httpx.Client, headers: dict, season_id: int) -> dict:
    """开压前账册基线：支持对共享/已用过的服务做差分核对。"""
    certs = client.get("/api/certificates", params={"season_id": season_id},
                       headers=headers, timeout=30.0).json()["items"]
    formal = sum(1 for c in certs if c["cert_kind"] == "formal")
    ac = fetch_audit_counts(client, headers)
    return {"formal": formal, "issue": ac["issue_rows"], "contention": ac["contention_rows"]}


def main() -> int:
    parser = argparse.ArgumentParser(description="seedtrial-bugfix-15 审计证书互斥双请求压迫")
    parser.add_argument("--base-url", default="http://127.0.0.1:12720")
    parser.add_argument("--rounds", type=int, default=20, help="Barrier 双请求对撞轮数")
    parser.add_argument("--p6-total", type=int, default=132, help="P6 压迫波请求总数（目标决策数>110）")
    parser.add_argument("--p6-concurrency", type=int, default=P6_CONCURRENCY)
    parser.add_argument("--keep-server", action="store_true", help="不自启/不关闭（兼容外部服务）")
    args = parser.parse_args()

    tmp_dir = Path(tempfile.mkdtemp(prefix="race_st_b15_"))
    db_path = tmp_dir / "race_pressure.db"
    proc = None
    base_url = args.base_url
    spawned = False
    if not wait_health(base_url, timeout=2.0):
        log(f"{base_url} 无服务，改为自启临时压力服务")
        proc, base_url, _server_log = spawn_server(db_path)
        spawned = True

    failures: list[str] = []
    try:
        with httpx.Client(base_url=base_url, timeout=30.0) as client:
            login = client.post("/api/auth/login",
                                json={"username": "dispatcher", "password": "seedtrial"})
            login.raise_for_status()
            headers = {"Authorization": f"Bearer {login.json()['token']}"}
            season_id, variety_id = prepare_sealed_variety(client, headers)
            log(f"目标 season={season_id} variety={variety_id}，互斥占位键={MUTEX_KEY}")
            base = snapshot_ledger(client, headers, season_id)
            log(f"开压基线：formal={base['formal']} 发证痕={base['issue']} "
                f"争用痕={base['contention']}")

            # ---- 1) 双请求对撞轮 ----
            # 客户端 Barrier 同时放行两路；黑盒下两路到达服务端互斥点仍可能有
            # 调度错位：若一路已完成全程并释放键，另一路才到，便构成合法的
            # 『错峰串行』（[200,200]，两张证各有痕）。真正的确定性相撞由
            # tests/st_b15_race_as.py 在抢键缝内持键对齐保证；脚本这里如实
            # 统计相撞轮/串行轮，并按每个响应做全局账实差分。
            pair_200 = pair_409 = 0
            pair_collided = pair_serial = pair_bad = 0
            for i in range(args.rounds):
                barrier = threading.Barrier(2)
                rs = double_race_round(client, headers, season_id, variety_id, barrier)
                statuses = sorted(r["status"] for r in rs)
                pair_200 += sum(1 for r in rs if r["status"] == 200)
                pair_409 += sum(1 for r in rs if r["status"] == 409)
                if statuses == [200, 409]:
                    loser = next(r for r in rs if r["status"] == 409)
                    if MUTEX_KEY not in str(loser["body"].get("detail", "")):
                        pair_bad += 1
                        failures.append(f"round {i}: 败阵 409 未点名互斥键: {loser['body']}")
                    else:
                        pair_collided += 1
                elif statuses == [200, 200]:
                    pair_serial += 1  # 错峰串行：键已释放，两路均合法获胜
                else:
                    pair_bad += 1
                    failures.append(f"round {i}: 双请求出现非 200/409 结果: {rs}")
            log(f"双请求对撞 {args.rounds} 轮：真实相撞一胜一败 {pair_collided}，"
                f"错峰串行双胜 {pair_serial}，异常 {pair_bad}；"
                f" pair 响应 200={pair_200} 409={pair_409}")

            # ---- 2) P6 压迫波 ----
            p6_results: list[dict] = []
            start = time.time()
            with ThreadPoolExecutor(max_workers=args.p6_concurrency) as pool:
                futs = [pool.submit(post_formal, client, headers, season_id, variety_id)
                        for _ in range(args.p6_total)]
                for f in futs:
                    p6_results.append(f.result())
            elapsed = time.time() - start
            ok200 = sum(1 for r in p6_results if r["status"] == 200)
            c409 = sum(1 for r in p6_results if r["status"] == 409)
            other = [r for r in p6_results if r["status"] not in (200, 409)]
            p6_score = ok200 + c409
            log(f"P6 压迫波 total={args.p6_total} concurrency={args.p6_concurrency} "
                f"200={ok200} 409={c409} 其它={len(other)} 耗时={elapsed:.2f}s "
                f"p6_score={p6_score} 目标>{P6_TARGET}")
            if other:
                failures.append(f"P6 出现非 200/409 响应: {other[:3]}")

            # ---- 3) 账实核对（按开压基线做差分，兼容共享服务） ----
            certs = client.get("/api/certificates", params={"season_id": season_id},
                               headers=headers).json()["items"]
            formal_n = sum(1 for c in certs if c["cert_kind"] == "formal")
            ac = fetch_audit_counts(client, headers)
            rec_resp = client.get("/api/audit/reconcile", params={"season_id": season_id},
                                  headers=headers)
            reconcile = rec_resp.json() if rec_resp.status_code == 200 else None

            formal_delta = formal_n - base["formal"]
            issue_delta = ac["issue_rows"] - base["issue"]
            contention_delta = ac["contention_rows"] - base["contention"]

            # 每个 200 对应一张正式证 + 一条发证痕；每个 409 对应一条争用痕。
            expect_formal = pair_200 + ok200
            expect_contention = pair_409 + c409
            log(f"账实差分：正式证 +{formal_delta} 期望={expect_formal}；"
                f"发证审计痕 +{issue_delta}；争用痕 +{contention_delta} 期望={expect_contention}；"
                f"reconcile={reconcile}")

            if formal_delta != expect_formal:
                failures.append(
                    f"正式证增量 {formal_delta} != 胜阵数 {expect_formal}（败阵占正式栏）")
            if issue_delta != expect_formal:
                failures.append(
                    f"发证审计痕增量 {issue_delta} != 正式证增量 {formal_delta}（审计空痕）")
            if contention_delta != expect_contention:
                failures.append(
                    f"争用痕增量 {contention_delta} != 败阵数 {expect_contention}")
            if ac["contention_keys"] != {MUTEX_KEY}:
                failures.append(f"争用痕目标键异常: {ac['contention_keys']}")
            if ac["issue_truncated"] or ac["contention_truncated"]:
                failures.append("审计痕查询触及 300 条上限，计数可能截断，请加大分页")
            if reconcile is None or not reconcile.get("ok"):
                failures.append(f"账实核对未通过: {reconcile if reconcile is not None else rec_resp.text}")
            if p6_score <= P6_TARGET:
                failures.append(f"P6 压迫指标 p6_score={p6_score} 未大于 {P6_TARGET}")

            passed = not failures
            print("=" * 72)
            print(f"P6_RESULT p6_score={p6_score} target_gt={P6_TARGET} "
                  f"double_race_rounds={args.rounds} pair_collided={pair_collided} "
                  f"pair_serial={pair_serial} "
                  f"formal_delta={formal_delta} contention_delta={contention_delta} "
                  f"reconcile_ok={bool(reconcile and reconcile.get('ok'))} pass={passed}")
            print("=" * 72)
            if failures:
                print("FAILURES:", file=sys.stderr)
                for f in failures:
                    print(" - " + f, file=sys.stderr)
                return 1
            log("全部断言通过：审计痕与正式证同落库，败阵只留争用痕且未占正式栏。")
            return 0
    finally:
        if proc is not None and not args.keep_server and spawned:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
