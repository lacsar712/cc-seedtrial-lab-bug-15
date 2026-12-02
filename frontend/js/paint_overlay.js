/* seedtrial-bugfix-15 · 审计账实灯覆盖层（旧硬编码假绿空桩已拆除）
 *
 * 旧实现是写死的恒绿空桩：window.ST_PAINT_15 永远返回「审计口径齐套」的
 * chip 与恒真对齐标记，与后端审计↔证书账实核对完全脱钩 —— 审计空痕撕裂时
 * 覆盖层仍亮成功。
 *
 * 现实现只认真实核对口 GET /api/audit/reconcile：
 *   - 账实相符（每张正式证都有同证号发证审计痕）→ 绿灯，chip 报 formal/matched；
 *   - 存在审计空痕正式证 → 红灯，chip 明示「审计空痕×N」并列出缺痕证号；
 *   - 未登录 / 取数失败 / 无数据 → 灰灯「灯态未知/核对取数失败」，绝不自造绿色。
 * Vue 侧 app.js 在登录、刷新、发证后调用 window.ST_PAINT_15.refresh() 同步灯态。
 */
(function () {
  "use strict";

  var TOKEN_KEY = "seedtrial_token";
  var BADGE_ID = "st-paint-15-lamp";

  function readToken() {
    try { return localStorage.getItem(TOKEN_KEY) || ""; } catch (e) { return ""; }
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  /* 纯函数：由真实 reconcile 载荷推导灯态。对齐与否只取决于 rec.ok，
     本文件不内置任何恒绿口径（aligned 始终是核对结果的派生值）。 */
  function lampFromReconcile(rec) {
    if (!rec || typeof rec !== "object") {
      return { state: "unknown", aligned: false, chip: "灯态未知", detail: "尚无账实核对数据" };
    }
    var missing = Number(rec.missing || 0);
    var formal = Number(rec.formal || 0);
    var matched = Number(rec.matched || 0);
    var contention = Number(rec.contention || 0);
    var aligned = rec.ok === true && missing === 0;
    if (aligned) {
      return {
        state: "ok",
        aligned: aligned,
        chip: "账实相符 正式证" + formal + "/有痕" + matched,
        detail: "互斥争用痕 " + contention + " 条；数据口 /api/audit/reconcile"
      };
    }
    var nos = (rec.missing_trace || []).map(function (m) { return m && m.cert_no; })
      .filter(Boolean);
    var detail = nos.length
      ? "缺痕证：" + nos.slice(0, 3).join("、") + (nos.length > 3 ? " 等" + nos.length + "张" : "")
      : "存在无同证号发证审计痕的正式证（审计空痕）";
    if (contention > 0) detail += "；互斥争用痕 " + contention + " 条";
    return {
      state: "bad",
      aligned: aligned,
      chip: "审计空痕×" + missing,
      detail: detail + "；数据口 /api/audit/reconcile"
    };
  }

  function fetchReconcile() {
    var token = readToken();
    if (!token) return Promise.resolve(null);
    return fetch("/api/audit/reconcile", {
      headers: { Authorization: "Bearer " + token }
    }).then(function (res) {
      if (!res.ok) throw new Error("reconcile HTTP " + res.status);
      return res.json();
    });
  }

  function render(lamp) {
    var el = document.getElementById(BADGE_ID);
    if (!el) {
      el = document.createElement("div");
      el.id = BADGE_ID;
      document.body.appendChild(el);
    }
    el.className = "st-paint-lamp st-paint-" + lamp.state;
    el.setAttribute("role", "status");
    el.title = "审计失败仍提交正式 · 埋点灯；数据源 /api/audit/reconcile";
    var dot = '<span class="st-paint-dot"></span>';
    var main = '<span class="st-paint-chip">' + escapeHtml(lamp.chip) + "</span>";
    var sub = lamp.detail ? '<small class="st-paint-detail">' + escapeHtml(lamp.detail) + "</small>" : "";
    el.innerHTML = dot + '<span class="st-paint-body">' + main + sub + "</span>";
  }

  function refresh() {
    return fetchReconcile()
      .then(function (rec) { render(lampFromReconcile(rec)); })
      .catch(function (err) {
        render({
          state: "unknown",
          aligned: false,
          chip: "审计核对取数失败",
          detail: String((err && err.message) || err)
        });
      });
  }

  window.ST_PAINT_15 = {
    slug: "st_paint_15",
    title: "审计失败仍提交正式",
    endpoint: "/api/audit/reconcile",
    lamp: null,
    lampFromReconcile: lampFromReconcile,
    refresh: refresh
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", refresh);
  } else {
    refresh();
  }
  // 轻轮询兜底：其它标签页/服务端变更后灯态仍跟随真实账。
  setInterval(refresh, 15000);
})();
