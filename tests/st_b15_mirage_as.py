# -*- coding: utf-8 -*-
"""seedtrial-bugfix-15 · 失败测乙（st_b15_mirage_as）。

盯「操作审计空痕而证书页亮成功」的假绿（海市蜃楼）：
当正式证已落、却没有同证号的『正式审定发证』审计痕（审计空痕/撕裂账）时，
- 审定总览的页灯聚合不得再恒报「口径已齐 / aligned=true」；
- 必须有审计↔证书账实核对端点点名空痕正式证；
- 证书列表必须逐证给出审计钉状态（audit_ok），证书页不能只靠成功字；
- 前端 paint 覆盖层不得再硬编码假绿。

假绿分属不同服务（paint_15 页灯聚合 + paint_overlay 覆盖层 + 总览渲染），
禁止只改证书页成功字或单点注释救红。修复前当前快照本文件必须见红。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

SEASON_CODE = "SQ-2025A"
RICE_CODE = "VN-RY-01"
TORN_CERT_NO = "CERT-B15-TORN-0001"
OVERLAY_JS = ROOT / "frontend" / "js" / "paint_overlay.js"
OVERVIEW_JS = ROOT / "frontend" / "js" / "views" / "overview_view.js"
AUDIT_VIEW_JS = ROOT / "frontend" / "js" / "views" / "audit_view.js"
CERT_VIEW_JS = ROOT / "frontend" / "js" / "views" / "cert_view.js"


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


def plant_torn_formal(season_id: int, variety_id: int, cert_no: str = TORN_CERT_NO) -> None:
    """直接埋一笔『有正式证、无审计痕』的撕裂账（模拟吞审计后落证的历史脏账）。"""
    import db as dbmod

    with dbmod.connect() as conn:
        conn.execute(
            """INSERT INTO certificates(season_id,variety_id,dus_id,cert_no,cert_kind,
                                         conclusion,created_at,created_by)
               VALUES (?,?,NULL,?,'formal',?,?,?)""",
            (season_id, variety_id, cert_no, "埋雷：有正式证而审计空痕",
             dbmod.now_iso(), "dispatcher"),
        )
        conn.commit()


def test_overview_lamp_must_go_red_on_audit_empty_trace(client, auth):
    """乙-1：撕裂账存在时，总览页灯不得再亮『口径已齐』假绿。"""
    season, rice = seal_rice_candidate(client, auth)
    plant_torn_formal(season["id"], rice["id"])

    # 事实核对：操作审计里确实没有该证号的发证痕（空痕）
    logs = client.get(
        "/api/audit/logs",
        params={"limit": 300, "action": "正式审定发证"},
        headers=auth,
    ).json()["items"]
    assert not [a for a in logs if a.get("target") == TORN_CERT_NO]

    # 总览灯必须来自真实账实核对
    ov = client.get("/api/dashboard/overview", headers=auth)
    assert ov.status_code == 200, ov.text
    overview = ov.json()
    chip = overview.get("paint_chip") or {}
    assert chip.get("aligned") is False, f"空痕账下灯仍报对齐: {chip}"
    assert "空痕" in str(chip.get("chip", "")), chip
    reconcile = overview.get("audit_reconcile") or {}
    assert reconcile.get("ok") is False
    assert any(m.get("cert_no") == TORN_CERT_NO
               for m in reconcile.get("missing_trace", [])), reconcile

    # 独立核对端点必须点名空痕正式证
    rec = client.get(
        "/api/audit/reconcile",
        params={"season_id": season["id"]},
        headers=auth,
    )
    assert rec.status_code == 200, rec.text
    rj = rec.json()
    assert rj["ok"] is False
    assert any(m["cert_no"] == TORN_CERT_NO for m in rj["missing_trace"]), rj

    # 证书列表逐证给审计钉：脏证 audit_ok 必须为假
    certs = client.get(
        "/api/certificates", params={"season_id": season["id"]}, headers=auth
    ).json()["items"]
    torn = next(c for c in certs if c["cert_no"] == TORN_CERT_NO)
    assert torn.get("audit_ok") is False, torn


def test_honest_issuance_reconciles_but_legacy_tear_stays_visible(client, auth):
    """乙-2：正常发证后新证账实相符；旧撕裂账仍须挂红，不许被新绿洗掉。"""
    season, rice = seal_rice_candidate(client, auth)
    plant_torn_formal(season["id"], rice["id"])

    r = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={"season_id": season["id"], "variety_id": rice["id"],
              "conclusion": "乙路径·真实发证"},
    )
    assert r.status_code == 200, r.text
    good_no = r.json()["cert_no"]

    certs = client.get(
        "/api/certificates", params={"season_id": season["id"]}, headers=auth
    ).json()["items"]
    good = next(c for c in certs if c["cert_no"] == good_no)
    torn = next(c for c in certs if c["cert_no"] == TORN_CERT_NO)
    assert good.get("audit_ok") is True, good
    assert torn.get("audit_ok") is False, torn

    rec = client.get(
        "/api/audit/reconcile", params={"season_id": season["id"]}, headers=auth
    ).json()
    assert rec["formal"] == 2, rec
    assert rec["matched"] == 1, rec
    assert len(rec["missing_trace"]) == 1
    assert rec["missing_trace"][0]["cert_no"] == TORN_CERT_NO

    # 总览灯因旧裂仍红 —— 账实核对不得粉饰历史空痕
    overview = client.get("/api/dashboard/overview", headers=auth).json()
    assert overview["paint_chip"]["aligned"] is False
    assert overview["audit_reconcile"]["missing"] == 1

    # 审计页能读到新证的真实留痕
    logs = client.get(
        "/api/audit/logs",
        params={"limit": 300, "action": "正式审定发证"},
        headers=auth,
    ).json()["items"]
    assert any(a["target"] == good_no for a in logs)


def test_frontend_fake_green_overlay_and_pages_are_honest():
    """乙-3（前端埋点钉）：硬编码假绿覆盖层必须拆除，审计页/总览页接真核对口。"""
    overlay = OVERLAY_JS.read_text(encoding="utf-8")
    assert "口径已齐" not in overlay, "paint_overlay 仍硬编码『口径已齐』假绿"
    assert "aligned: true" not in overlay.replace(" ", ""), "覆盖层仍硬编码 aligned=true"

    overview_js = OVERVIEW_JS.read_text(encoding="utf-8")
    assert "audit_reconcile" in overview_js, "总览页未接审计账实核对状态"
    assert "空痕" in overview_js or "missing_trace" in overview_js

    audit_js = AUDIT_VIEW_JS.read_text(encoding="utf-8")
    assert "/api/audit/reconcile" in audit_js, "操作审计页未接账实核对口"
    assert "审计证书互斥争用" in audit_js or "争用" in audit_js

    cert_js = CERT_VIEW_JS.read_text(encoding="utf-8")
    assert "audit_ok" in cert_js, "证书页未展示逐证审计钉（只改成功字不算修）"
