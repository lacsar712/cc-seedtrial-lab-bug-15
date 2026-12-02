"""审定证书：正式须已封存 DUS；支持影子草案与升正。

seedtrial-bugfix-15 主链路修复（甲路径·同败）：
正式发证的『证书插入』与『发证审计痕落库』在同一事务内，审计口异常或审计行
未落地都会让整笔事务回滚，正式证册零落笔；审计异常禁止被 try/except 吞掉。
并发面用占位键「审计证书互斥」串行化发证临界区：败阵只记争用痕，不得占正式栏。
"""
from __future__ import annotations

import sqlite3
import time
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, now_iso, sealed_dus_for_variety
from audit_svc import (
    AUDIT_CERT_MUTEX_KEY,
    FORMAL_CERT_AUDIT_ACTION,
    MUTEX_CONTENTION_ACTION,
    AuditTraceError,
    lock_expired,
    must_audit_ok,
    record_audit_trace,
)
from i18n_labels import decorate_cert_item

router = APIRouter(tags=["certificate"])

MUTEX_TTL_SECONDS = 300
#: 抢键遇到 SQLite 写锁排队超时时的整体重试上限（慢盘/高负载容器兜底）。
MUTEX_LOCK_RETRY_SECONDS = 25.0


class FormalCertIn(BaseModel):
    season_id: int
    variety_id: int
    conclusion: str = Field(min_length=2, max_length=200)


class DraftCertIn(BaseModel):
    season_id: int
    variety_id: int
    conclusion: str = Field(min_length=2, max_length=200)


class PromoteIn(BaseModel):
    season_id: int
    variety_id: int


class CertMutexContended(RuntimeError):
    """占位键「审计证书互斥」被其他会话持有；败阵只允许记争用痕。"""

    def __init__(self, lock_key: str, winner_holder: str):
        self.lock_key = lock_key
        self.winner_holder = winner_holder
        super().__init__(f"lock_key={lock_key} holder={winner_holder}")


def _next_cert_no(conn, season_id: int) -> str:
    n = conn.execute(
        "SELECT COUNT(*) c FROM certificates WHERE season_id=? AND cert_kind='formal'",
        (season_id,),
    ).fetchone()["c"]
    return f"CERT-{season_id}-{n + 1:04d}"


def _audit_boundary(fn, *args, **kwargs):
    """审计边界适配器：审计口/落痕的任何失败都转成 503 并由事务回滚。

    注意这不是吞异常：异常被翻译为 HTTP 错误上抛，发证事务随之同败。
    """
    try:
        return fn(*args, **kwargs)
    except HTTPException:
        raise
    except Exception as exc:  # 审计口失败 / 审计行未落地 / 回读失败
        raise HTTPException(
            status_code=503,
            detail=f"审计边界失败，正式证与审计痕同事务回滚：{type(exc).__name__}: {exc}",
        ) from exc


def _new_mutex_holder(user: str) -> str:
    # 会话级持锁者：同账号的两个并发会话也互为不同 holder。
    return f"{user}#{uuid.uuid4().hex[:12]}"


def _try_acquire_mutex_once(holder: str) -> tuple[str, "CertMutexContended | None"]:
    """单次抢键尝试。

    返回 ``("ok", None)`` 或 ``("contended", 争用异常)``；
    遇到 ``database is locked`` 等 ``sqlite3.OperationalError`` 直接上抛，
    由 :func:`acquire_audit_cert_mutex` 退避重试——锁排队不等于争用败阵。
    """
    with connect() as conn:
        try:
            conn.execute(
                """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
                   VALUES (?,?,?,?)""",
                (AUDIT_CERT_MUTEX_KEY, holder, now_iso(), MUTEX_TTL_SECONDS),
            )
        except sqlite3.IntegrityError:
            row = conn.execute(
                "SELECT holder, acquired_at, ttl_seconds FROM row_locks WHERE lock_key=?",
                (AUDIT_CERT_MUTEX_KEY,),
            ).fetchone()
            winner = row["holder"] if row else "unknown"
            # TTL 过期的崩溃残留锁：接管后继续本路发证。
            if row is not None and lock_expired(row["acquired_at"], row["ttl_seconds"]):
                conn.execute("DELETE FROM row_locks WHERE lock_key=?", (AUDIT_CERT_MUTEX_KEY,))
                conn.execute(
                    """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
                       VALUES (?,?,?,?)""",
                    (AUDIT_CERT_MUTEX_KEY, holder, now_iso(), MUTEX_TTL_SECONDS),
                )
                conn.commit()
                return "ok", None
            # 落败会话只记审计争用痕（空痕禁提交证书）。
            record_audit_trace(
                conn,
                user_holder_actor(holder),
                MUTEX_CONTENTION_ACTION,
                AUDIT_CERT_MUTEX_KEY,
                {
                    "winner_holder": winner,
                    "loser_holder": holder,
                    "reason": "mutex_busy",
                    "ttl_seconds": MUTEX_TTL_SECONDS,
                },
            )
            conn.commit()
            return "contended", CertMutexContended(AUDIT_CERT_MUTEX_KEY, winner)
        conn.commit()
    return "ok", None


def user_holder_actor(holder: str) -> str:
    """holder 形如 ``dispatcher#abc123``，审计 actor 取会话用户部分。"""
    return holder.split("#", 1)[0]


def acquire_audit_cert_mutex(user: str) -> str:
    """抢占占位键「审计证书互斥」。

    成功返回本次持锁者令牌（调用方负责 finally 释放）；
    落败时在独立短事务内只写一条争用审计痕，然后抛 ``CertMutexContended``，
    绝不触碰证书册。SQLite 写锁瞬时冲突按退避重试处理，避免把锁等待误报成 500。
    """
    holder = _new_mutex_holder(user)
    deadline = time.monotonic() + MUTEX_LOCK_RETRY_SECONDS
    while True:
        try:
            outcome, contended = _try_acquire_mutex_once(holder)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() and time.monotonic() < deadline:
                time.sleep(0.05)
                continue
            raise
        if outcome == "contended":
            assert contended is not None
            raise contended
        return holder


def release_audit_cert_mutex(holder: str) -> None:
    """释放本会话持有的互斥键；清理失败由 TTL 兜底，不掩盖主链路结果。"""
    try:
        with connect() as conn:
            conn.execute(
                "DELETE FROM row_locks WHERE lock_key=? AND holder=?",
                (AUDIT_CERT_MUTEX_KEY, holder),
            )
            conn.commit()
    except sqlite3.Error:
        pass


def _cert_audit_pin_sql() -> str:
    return (
        "(SELECT a.id FROM audit_logs a "
        " WHERE a.action = '" + FORMAL_CERT_AUDIT_ACTION + "' AND a.target = c.cert_no "
        " ORDER BY a.id DESC LIMIT 1) AS audit_id"
    )


def _serialize_cert_row(row: sqlite3.Row) -> dict:
    item = decorate_cert_item(dict(row))
    # 逐证审计钉：正式证必须能读到同证号发证痕。
    item["audit_ok"] = item.get("audit_id") is not None
    return item


@router.get("/api/certificates")
def list_certs(authorization: AuthHeader, season_id: int | None = None):
    require_user(authorization)
    pin = _cert_audit_pin_sql()
    with connect() as conn:
        if season_id:
            rows = conn.execute(
                f"""SELECT c.*, v.code AS variety_code, v.name AS variety_name,
                           ts.code AS season_code, {pin}
                   FROM certificates c
                   JOIN varieties v ON v.id=c.variety_id
                   JOIN trial_seasons ts ON ts.id=c.season_id
                   WHERE c.season_id=? ORDER BY c.id DESC""",
                (season_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                f"""SELECT c.*, v.code AS variety_code, v.name AS variety_name,
                           ts.code AS season_code, {pin}
                   FROM certificates c
                   JOIN varieties v ON v.id=c.variety_id
                   JOIN trial_seasons ts ON ts.id=c.season_id
                   ORDER BY c.id DESC LIMIT 200"""
            ).fetchall()
    return {"items": [_serialize_cert_row(r) for r in rows]}


@router.post("/api/certificates/draft")
def draft_cert(body: DraftCertIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO certificates(season_id,variety_id,dus_id,cert_no,cert_kind,conclusion,created_at,created_by)
               VALUES (?,?,?,?,?,?,?,?)""",
            (body.season_id, body.variety_id, None, None, "draft", body.conclusion, now_iso(), user),
        )
        record_audit_trace(conn, user, "审定草案", f"var:{body.variety_id}", {"cert_id": cur.lastrowid})
        conn.commit()
    return {"id": cur.lastrowid, "cert_kind": "draft"}


@router.post("/api/certificates/promote")
def promote_draft(body: PromoteIn, authorization: AuthHeader):
    """影子草案升正：与正式发证同一边界——互斥键 + 同事务逐证审计痕。"""
    user = require_dispatcher(authorization)
    try:
        holder = acquire_audit_cert_mutex(user)
    except CertMutexContended as exc:
        raise HTTPException(
            409,
            f"{AUDIT_CERT_MUTEX_KEY} 争用失败，败阵只记争用痕、不得升正：{exc}",
        ) from exc
    try:
        with connect() as conn:
            # busy_timeout=30s / WAL 已在 db.connect 统一设置。
            sealed = sealed_dus_for_variety(conn, body.season_id, body.variety_id)
            if not sealed:
                raise HTTPException(409, "无已封存 DUS，不可升正审定证")
            drafts = conn.execute(
                """SELECT * FROM certificates WHERE season_id=? AND variety_id=? AND cert_kind='draft'""",
                (body.season_id, body.variety_id),
            ).fetchall()
            if not drafts:
                raise HTTPException(404, "无可升正草案")
            _audit_boundary(must_audit_ok, conn)
            promoted = 0
            cert_no = _next_cert_no(conn, body.season_id)
            promoted_nos: list[str] = []
            for d in drafts:
                promoted_no = f"{cert_no}-P{d['id']}"
                conn.execute(
                    """UPDATE certificates SET cert_kind='formal', dus_id=?, cert_no=?, created_by=?
                       WHERE id=?""",
                    (sealed["id"], promoted_no, user, d["id"]),
                )
                _audit_boundary(
                    record_audit_trace,
                    conn, user, FORMAL_CERT_AUDIT_ACTION, promoted_no,
                    {"promoted_draft_id": d["id"], "dus_id": sealed["id"],
                     "mutex_key": AUDIT_CERT_MUTEX_KEY, "mutex_holder": holder},
                )
                promoted_nos.append(promoted_no)
                promoted += 1
            conn.commit()
        return {"promoted": promoted, "cert_nos": promoted_nos}
    except HTTPException:
        raise
    except AuditTraceError as exc:
        raise HTTPException(503, f"审计痕未落地，升正整笔回滚：{exc}") from exc
    finally:
        release_audit_cert_mutex(holder)


@router.post("/api/certificates/post_formal")
def post_formal(body: FormalCertIn, authorization: AuthHeader):
    """正式发证（甲路径·同败）。

    锁死审计口、禁旁门：先抢「审计证书互斥」键；事务内先过审计口硬闸，
    再插正式证、落发证审计痕并回读互钉，最后同事务提交。任一审计环节失败，
    整笔回滚，正式证册零落笔；审计异常绝不被吞。
    """
    user = require_dispatcher(authorization)
    try:
        holder = acquire_audit_cert_mutex(user)
    except CertMutexContended as exc:
        # 败阵会话只已有一条争用审计痕；这里返回 409，不进入证书事务。
        raise HTTPException(
            409,
            f"{AUDIT_CERT_MUTEX_KEY} 争用失败：另一路发证持键中，"
            f"本会话仅记审计争用痕，禁止提交证书（winner={exc.winner_holder}）",
        ) from exc

    try:
        with connect() as conn:
            # busy_timeout=30s / WAL 已在 db.connect 统一设置。
            sealed = sealed_dus_for_variety(conn, body.season_id, body.variety_id)
            if not sealed:
                raise HTTPException(409, "未封存 DUS，禁止正式审定证回写")

            # 审计口硬闸：失败经 _audit_boundary 转 503 并触发本事务回滚。
            _audit_boundary(must_audit_ok, conn)

            before = conn.execute(
                """SELECT COUNT(*) c FROM certificates
                   WHERE season_id=? AND variety_id=? AND cert_kind='formal'""",
                (body.season_id, body.variety_id),
            ).fetchone()["c"]
            cert_no = _next_cert_no(conn, body.season_id)
            cur = conn.execute(
                """INSERT INTO certificates(season_id,variety_id,dus_id,cert_no,cert_kind,conclusion,created_at,created_by)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    body.season_id,
                    body.variety_id,
                    sealed["id"],
                    cert_no,
                    "formal",
                    body.conclusion,
                    now_iso(),
                    user,
                ),
            )
            after = conn.execute(
                """SELECT COUNT(*) c FROM certificates
                   WHERE season_id=? AND variety_id=? AND cert_kind='formal'""",
                (body.season_id, body.variety_id),
            ).fetchone()["c"]

            # 审计痕与证书同事务落库，并按证号回读互钉（禁止先证后痕/空痕提交）。
            audit_id = _audit_boundary(
                record_audit_trace,
                conn,
                user,
                FORMAL_CERT_AUDIT_ACTION,
                cert_no,
                {
                    "before": before,
                    "after": after,
                    "dus_id": sealed["id"],
                    "mutex_key": AUDIT_CERT_MUTEX_KEY,
                    "mutex_holder": holder,
                },
            )
            pinned = conn.execute(
                "SELECT id FROM audit_logs WHERE id=? AND action=? AND target=?",
                (audit_id, FORMAL_CERT_AUDIT_ACTION, cert_no),
            ).fetchone()
            if pinned is None:
                raise AuditTraceError(f"发证审计痕与证号 {cert_no} 互钉核验失败")

            conn.commit()
        return {
            "id": cur.lastrowid,
            "cert_no": cert_no,
            "formal_before": before,
            "formal_after": after,
            "dus_id": sealed["id"],
            "audit_id": audit_id,
            "audit_ok": True,
            "mutex_key": AUDIT_CERT_MUTEX_KEY,
        }
    except HTTPException:
        raise
    except AuditTraceError as exc:
        raise HTTPException(503, f"审计痕未落地，正式证与审计痕同事务回滚：{exc}") from exc
    finally:
        release_audit_cert_mutex(holder)
