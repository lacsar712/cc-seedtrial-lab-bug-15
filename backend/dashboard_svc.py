"""审定台总览与同源计数。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from auth import AuthHeader, require_user
from db import connect
from i18n_labels import help_pack
from season_rules import recommend_next_actions, season_health
from workflow import build_pipeline_view
from paint_15 import lamp
from audit_svc import reconcile_audit_cert

router = APIRouter(tags=["dashboard"])


@router.get("/api/meta/labels")
def meta_labels(authorization: AuthHeader):
    require_user(authorization)
    return help_pack()


@router.get("/api/dashboard/overview")
def overview(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        seasons = conn.execute("SELECT COUNT(*) c FROM trial_seasons").fetchone()["c"]
        plots = conn.execute("SELECT COUNT(*) c FROM field_plots").fetchone()["c"]
        pheno = conn.execute("SELECT COUNT(*) c FROM phenotype_records").fetchone()["c"]
        sealed = conn.execute(
            "SELECT COUNT(*) c FROM dus_reviews WHERE status='sealed'"
        ).fetchone()["c"]
        formal = conn.execute(
            "SELECT COUNT(*) c FROM certificates WHERE cert_kind='formal'"
        ).fetchone()["c"]
        draft = conn.execute(
            "SELECT COUNT(*) c FROM certificates WHERE cert_kind='draft'"
        ).fetchone()["c"]
        # 页灯与账实核对在同一读事务内取数；灯色不再恒绿。
        paint_chip = lamp(conn)
        audit_reconcile = reconcile_audit_cert(conn)
    return {
        "seasons": seasons,
        "plots": plots,
        "phenotype_rows": pheno,
        "dus_sealed": sealed,
        "certs_formal": formal,
        "certs_draft": draft,
        "paint_chip": paint_chip,
        "paint_title": "审计失败仍提交正式",
        "audit_reconcile": {
            "ok": audit_reconcile["ok"],
            "formal": audit_reconcile["formal"],
            "matched": audit_reconcile["matched"],
            "missing": audit_reconcile["missing"],
            "missing_trace": audit_reconcile["missing_trace"],
            "contention": audit_reconcile["contention"],
            "mutex_key": audit_reconcile["mutex_key"],
        },
    }


@router.get("/api/dashboard/season/{season_id}")
def season_board(season_id: int, authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        season = conn.execute("SELECT * FROM trial_seasons WHERE id=?", (season_id,)).fetchone()
        if not season:
            raise HTTPException(404, "试验季不存在")
        entries = conn.execute(
            "SELECT COUNT(*) c FROM trial_entries WHERE season_id=?", (season_id,)
        ).fetchone()["c"]
        plots = conn.execute(
            "SELECT COUNT(*) c FROM field_plots WHERE season_id=?", (season_id,)
        ).fetchone()["c"]
        dus = conn.execute(
            """SELECT status, COUNT(*) c FROM dus_reviews WHERE season_id=? GROUP BY status""",
            (season_id,),
        ).fetchall()
        certs = conn.execute(
            """SELECT cert_kind, COUNT(*) c FROM certificates WHERE season_id=? GROUP BY cert_kind""",
            (season_id,),
        ).fetchall()
        pheno_n = conn.execute(
            """SELECT COUNT(*) c FROM phenotype_records pr
               JOIN field_plots fp ON fp.id=pr.plot_id WHERE fp.season_id=?""",
            (season_id,),
        ).fetchone()["c"]
        sealed = next((r["c"] for r in dus if r["status"] == "sealed"), 0)
        formal = next((r["c"] for r in certs if r["cert_kind"] == "formal"), 0)
        health = season_health(entries, plots, pheno_n, sealed, formal)
        pipeline = build_pipeline_view(
            season_open=season["status"] == "open",
            plot_ok=plots >= max(entries, 1) * 2,
            pheno_ok=pheno_n >= max(plots, 1),
            dus_sealed=sealed > 0,
            has_formal=formal > 0,
        )
        audit_reconcile = reconcile_audit_cert(conn, season_id)
        return {
            "season": dict(season),
            "entries": entries,
            "plots": plots,
            "phenotype_rows": pheno_n,
            "dus_by_status": {r["status"]: r["c"] for r in dus},
            "certs_by_kind": {r["cert_kind"]: r["c"] for r in certs},
            "audit_reconcile": {
                "ok": audit_reconcile["ok"],
                "formal": audit_reconcile["formal"],
                "matched": audit_reconcile["matched"],
                "missing": audit_reconcile["missing"],
                "missing_trace": audit_reconcile["missing_trace"],
                "contention": audit_reconcile["contention"],
            },
            "health": health,
            "next_actions": recommend_next_actions(health, []),
            "pipeline": pipeline,
        }
