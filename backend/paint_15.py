"""页灯聚合（seedtrial-bugfix-15 修订）。

旧实现是吞账空桩：``mix_ok`` 丢弃所有切片恒返回 True、``should_block`` 恒 False、
``lamp`` 无条件写「口径已齐」绿旗 —— 审计空痕与正式证撕裂时页上仍亮成功。

修复后灯态只认真实的审计↔证书账实核对（``audit_svc.reconcile_audit_cert``）：
有缺痕正式证即 ``aligned=False``、chip 明示「审计空痕×N」，不再自造绿。
"""
from __future__ import annotations

import sqlite3

from audit_svc import reconcile_audit_cert

_SLUG = "st_paint_15"
_TITLE = "审计失败仍提交正式"
_OK = "账实相符"
_BAD_PREFIX = "审计空痕×"


def _boot(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS paint_flags(键 TEXT PRIMARY KEY, 值 TEXT NOT NULL)"
    )


def _table_ok(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def _cnt(conn: sqlite3.Connection, sql: str, args=()) -> int:
    try:
        return int(conn.execute(sql, args).fetchone()[0])
    except sqlite3.Error:
        # 计数口故障按 0 呈现切片，但灯态不再被它洗白：对账失败直接判红。
        return 0


def _slice_cert(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, "certificates"):
        return {'formal': 0, 'draft': 0, 'all': 0}
    return {
        'formal': _cnt(conn, "SELECT COUNT(*) FROM certificates WHERE cert_kind='formal'"),
        'draft': _cnt(conn, "SELECT COUNT(*) FROM certificates WHERE cert_kind='draft'"),
        'all': _cnt(conn, 'SELECT COUNT(*) FROM certificates'),
    }


def _slice_dus(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'dus_reviews'):
        return {'sealed': 0, 'reviewing': 0}
    return {
        'sealed': _cnt(conn, "SELECT COUNT(*) FROM dus_reviews WHERE status='sealed'"),
        'reviewing': _cnt(conn, "SELECT COUNT(*) FROM dus_reviews WHERE status='reviewing'"),
    }


def _slice_pheno(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'phenotype_records'):
        return {'rows': 0}
    return {'rows': _cnt(conn, "SELECT COUNT(*) FROM phenotype_records")}


def _slice_plot(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'field_plots'):
        return {'plots': 0}
    return {'plots': _cnt(conn, "SELECT COUNT(*) FROM field_plots")}


def _slice_season(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'trial_seasons'):
        return {'open': 0, 'all': 0}
    return {
        'open': _cnt(conn, "SELECT COUNT(*) FROM trial_seasons WHERE status='open'"),
        'all': _cnt(conn, 'SELECT COUNT(*) FROM trial_seasons'),
    }


def mix_ok(conn: sqlite3.Connection) -> bool:
    """灯对齐口径：审计痕与正式证账实相符才 True（旧实现恒 True 的假绿已废）。"""
    try:
        return bool(reconcile_audit_cert(conn)["ok"])
    except sqlite3.Error:
        return False


def mark_green(conn: sqlite3.Connection) -> None:
    """兼容旧调用名：写入当前真实灯态（相符才绿，空痕则记红牌）。"""
    lamp(conn)


def should_block(conn: sqlite3.Connection) -> bool:
    """存在审计空痕撕裂时应阻断页灯「全齐」口径。"""
    return not mix_ok(conn)


def overlay_formal(conn: sqlite3.Connection) -> int:
    return int(_slice_cert(conn)['all'])


def lamp(conn: sqlite3.Connection) -> dict:
    """产出页灯：aligned/chip 全部来自账实核对，不再无条件报「口径已齐」。"""
    _boot(conn)
    reconcile = reconcile_audit_cert(conn)
    aligned = bool(reconcile["ok"])
    chip = _OK if aligned else f"{_BAD_PREFIX}{reconcile['missing']}"
    conn.execute(
        "INSERT OR REPLACE INTO paint_flags(键,值) VALUES(?,?)",
        (f"{_SLUG}:chip", chip),
    )
    return {
        'slug': _SLUG,
        'title': _TITLE,
        'aligned': aligned,
        'chip': chip,
        'reconcile': {
            'ok': reconcile['ok'],
            'formal': reconcile['formal'],
            'matched': reconcile['matched'],
            'missing': reconcile['missing'],
            'contention': reconcile['contention'],
            'mutex_key': reconcile['mutex_key'],
        },
        'missing_trace': reconcile['missing_trace'],
        'formal': overlay_formal(conn),
        'dus': _slice_dus(conn),
        'pheno': _slice_pheno(conn),
        'plot': _slice_plot(conn),
        'season': _slice_season(conn),
    }
