"""审计与变更历史。

seedtrial-bugfix-15 修复：审计口是发证主链路的硬边界，不再是恒抛的空桩，
也不允许发证端吞掉审计异常。

- ``must_audit_ok``：审计口健康闸，核验 audit_logs 可读；异常即 ``AuditTraceError``。
- ``record_audit_trace``：在调用方事务内落审计痕并回读核验，未落即抛错。
- ``reconcile_audit_cert``：账实核对，每张正式证必须有同证号的发证审计痕。

甲路径（同败）：发证事务内『正式证插入 + 发证审计痕落库』同提交，
审计行未落地则证书插入一并回滚，正式证册零落笔。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Query

from auth import AuthHeader, require_user
from db import connect, now_iso

router = APIRouter(tags=["audit"])

#: 并发修段占位键：审计证书互斥（两路发证抢同一临界区）。
AUDIT_CERT_MUTEX_KEY = "审计证书互斥"
#: 正式发证审计动作（与 certificate_svc 证号互钉）。
FORMAL_CERT_AUDIT_ACTION = "正式审定发证"
#: 互斥落败会话只记的争用痕动作。
MUTEX_CONTENTION_ACTION = "审计证书互斥争用"


class AuditTraceError(RuntimeError):
    """审计口不可用或审计痕未落地；发证事务必须同败回滚，禁止吞掉。"""


def must_audit_ok(conn: sqlite3.Connection) -> None:
    """审计口健康闸：确认审计表存在且可读。

    这是发证边界调用的审计口；任何 sqlite 错误都包装成 ``AuditTraceError`` 上抛，
    由发证事务决定整笔回滚（甲路径），调用方不得 ``except: pass``。
    """
    try:
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='audit_logs'"
        ).fetchone()
        if row is None:
            raise AuditTraceError("audit_logs 表不存在，审计口不可用")
        conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()
    except AuditTraceError:
        raise
    except sqlite3.Error as exc:
        raise AuditTraceError(f"审计口核验失败: {exc}") from exc


# 兼容旧名称：历史埋点/调用方可能引用 audit_mouth_ok。
audit_mouth_ok = must_audit_ok


def record_audit_trace(
    conn: sqlite3.Connection,
    actor: str,
    action: str,
    target: str,
    payload: dict | None = None,
) -> int:
    """在调用方当前事务内插入审计痕并回读核验，返回审计行 id。

    回读失败或插入异常一律抛 ``AuditTraceError``，使同事务内的证书写入一并回滚。
    """
    detail = json.dumps(payload or {}, ensure_ascii=False)
    try:
        cur = conn.execute(
            """INSERT INTO audit_logs(actor,action,target,detail_json,created_at)
               VALUES (?,?,?,?,?)""",
            (actor, action, target, detail, now_iso()),
        )
        audit_id = int(cur.lastrowid)
        row = conn.execute(
            "SELECT id, action, target FROM audit_logs WHERE id=?", (audit_id,)
        ).fetchone()
    except sqlite3.Error as exc:
        raise AuditTraceError(f"审计痕写入失败: {exc}") from exc
    if row is None or row["action"] != action or row["target"] != target:
        raise AuditTraceError(f"审计痕回读核验失败: action={action} target={target}")
    return audit_id


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def lock_expired(acquired_at: str | None, ttl_seconds: int | None, now: datetime | None = None) -> bool:
    """行锁 TTL 过期判定（崩溃残留兜底；正常临界区由 finally 主动释放）。"""
    acquired = _parse_iso(acquired_at)
    if acquired is None or not ttl_seconds:
        return False
    now = now or datetime.now(timezone.utc)
    return (now - acquired).total_seconds() > int(ttl_seconds)


def reconcile_audit_cert(conn: sqlite3.Connection, season_id: int | None = None) -> dict:
    """账实核对：正式证 ↔ 同证号发证审计痕。

    返回 ``ok``（无空痕正式证）、计数与 ``missing_trace`` 明细。
    只做只读核对，不自行补痕、不修改账册。
    """
    sql = """
        SELECT c.id AS cert_id, c.season_id, c.variety_id, c.cert_no,
               c.created_at AS cert_created_at, c.created_by,
               (SELECT a.id FROM audit_logs a
                 WHERE a.action = ? AND a.target = c.cert_no
                 ORDER BY a.id DESC LIMIT 1) AS audit_id
        FROM certificates c
        WHERE c.cert_kind = 'formal'
    """
    params: list = [FORMAL_CERT_AUDIT_ACTION]
    if season_id is not None:
        sql += " AND c.season_id = ?"
        params.append(season_id)
    sql += " ORDER BY c.id"
    rows = conn.execute(sql, params).fetchall()

    missing_trace: list[dict] = []
    matched = 0
    for r in rows:
        item = dict(r)
        if item["audit_id"] is None:
            missing_trace.append(
                {
                    "cert_id": item["cert_id"],
                    "season_id": item["season_id"],
                    "variety_id": item["variety_id"],
                    "cert_no": item["cert_no"],
                    "cert_created_at": item["cert_created_at"],
                    "created_by": item["created_by"],
                    "reason": "formal_cert_without_audit_trace",
                }
            )
        else:
            matched += 1

    contention = conn.execute(
        "SELECT COUNT(*) AS c FROM audit_logs WHERE action = ?",
        (MUTEX_CONTENTION_ACTION,),
    ).fetchone()["c"]
    return {
        "ok": not missing_trace,
        "formal": len(rows),
        "matched": matched,
        "missing": len(missing_trace),
        "missing_trace": missing_trace,
        "contention": int(contention),
        "mutex_key": AUDIT_CERT_MUTEX_KEY,
        "issue_action": FORMAL_CERT_AUDIT_ACTION,
    }


@router.get("/api/audit/reconcile")
def audit_reconcile(
    authorization: AuthHeader,
    season_id: int | None = Query(None),
):
    """审计空痕 ↔ 正式证账实核对（操作审计页/总览页共用的真灯源）。"""
    require_user(authorization)
    with connect() as conn:
        return reconcile_audit_cert(conn, season_id)


@router.get("/api/audit/logs")
def audit_logs(
    authorization: AuthHeader,
    limit: int = Query(80, ge=1, le=300),
    action: str | None = None,
):
    require_user(authorization)
    clauses = ["1=1"]
    params: list = []
    if action:
        clauses.append("action=?")
        params.append(action)
    sql = "SELECT * FROM audit_logs WHERE " + " AND ".join(clauses) + " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/audit/history")
def change_history(authorization: AuthHeader, table: str | None = None, limit: int = 80):
    require_user(authorization)
    with connect() as conn:
        if table:
            rows = conn.execute(
                "SELECT * FROM change_history WHERE table_name=? ORDER BY id DESC LIMIT ?",
                (table, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM change_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    return {"items": [dict(r) for r in rows]}
