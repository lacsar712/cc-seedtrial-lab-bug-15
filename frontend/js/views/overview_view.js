export const overviewView = `
<section class="view" v-if="tab===0">
  <header class="view-head"><h2>审定总览</h2><p class="muted">试验季 · 小区 · DUS · 证书同源计数；审计空痕与正式证账实同灯</p></header>
  <div class="cards">
    <div class="card"><div class="k">试验季</div><div class="v">{{ overview.seasons }}</div></div>
    <div class="card"><div class="k">小区</div><div class="v">{{ overview.plots }}</div></div>
    <div class="card"><div class="k">性状行</div><div class="v">{{ overview.phenotype_rows }}</div></div>
    <div class="card"><div class="k">DUS已封</div><div class="v">{{ overview.dus_sealed }}</div></div>
    <div class="card"><div class="k">正式证</div><div class="v">{{ overview.certs_formal }}</div></div>
    <div class="card"><div class="k">草案证</div><div class="v">{{ overview.certs_draft }}</div></div>
    <div class="card lamp-card" :class="(overview.paint_chip && overview.paint_chip.aligned) ? 'lamp-ok' : 'lamp-bad'">
      <div class="k">{{ overview.paint_title || "审计账实灯" }}</div>
      <div class="v lamp-chip-text">
        <span class="st-paint-dot" :class="(overview.paint_chip && overview.paint_chip.aligned) ? 'dot-ok' : 'dot-bad'"></span>
        {{ (overview.paint_chip && overview.paint_chip.chip) || "灯态未知" }}
      </div>
    </div>
  </div>

  <div class="panel reconcile-panel" :class="overview.audit_reconcile && overview.audit_reconcile.ok ? 'is-ok' : 'is-bad'">
    <h3>审计空痕 ↔ 正式证 账实核对</h3>
    <template v-if="overview.audit_reconcile">
      <p class="reconcile-banner">
        <span class="pill" :class="overview.audit_reconcile.ok ? 'ok' : 'bad'">
          {{ overview.audit_reconcile.ok
              ? '账实相符：' + overview.audit_reconcile.matched + ' 张正式证全部钉有发证审计痕'
              : '审计空痕 ×' + overview.audit_reconcile.missing + '：存在正式证已落而发证审计痕缺失，总览灯亮红' }}
        </span>
      </p>
      <div class="badge-row">
        <span class="pill">正式证 {{ overview.audit_reconcile.formal }}</span>
        <span class="pill ok">已钉痕 {{ overview.audit_reconcile.matched }}</span>
        <span class="pill bad">空痕 {{ overview.audit_reconcile.missing }}</span>
        <span class="pill warn">互斥争用痕 {{ overview.audit_reconcile.contention }}</span>
        <span class="pill">互斥键 {{ overview.audit_reconcile.mutex_key }}</span>
      </div>
      <table class="data-table" v-if="overview.audit_reconcile.missing_trace && overview.audit_reconcile.missing_trace.length">
        <thead><tr><th>空痕正式证号</th><th>季</th><th>品种</th><th>开立人</th><th>缺失口径</th></tr></thead>
        <tbody>
          <tr v-for="m in overview.audit_reconcile.missing_trace" :key="m.cert_id" class="torn-row">
            <td><strong>{{ m.cert_no }}</strong></td>
            <td class="num">{{ m.season_id }}</td>
            <td class="num">{{ m.variety_id }}</td>
            <td>{{ m.created_by }}</td>
            <td><span class="pill bad">缺『正式审定发证』同证号痕</span></td>
          </tr>
        </tbody>
      </table>
      <p class="hint" v-else>无审计空痕；新发证与审计痕同事务落库，历史撕裂账不会被新成功洗绿。</p>
      <p class="hint">核对口：GET /api/audit/reconcile（操作审计页可查争用痕与逐条日志）。</p>
    </template>
    <p class="muted" v-else>账实核对数据加载中…</p>
  </div>

  <div class="panel">
    <h3>当前试验季看板</h3>
    <div class="toolbar">
      <select v-model.number="selectedSeason"><option v-for="s in seasons" :key="s.id" :value="s.id">{{ s.code }} · {{ s.crop }}</option></select>
      <button class="btn" @click="loadSeasonBoard">刷新</button>
    </div>
    <p class="muted" v-if="seasonBoard">入试 {{ seasonBoard.entries }} · 小区 {{ seasonBoard.plots }} · DUS {{ formatMap(seasonBoard.dus_by_status) }} · 证书 {{ formatMap(seasonBoard.certs_by_kind) }}</p>
    <p class="hint" v-if="seasonBoard && seasonBoard.audit_reconcile">
      本季账实：正式证 {{ seasonBoard.audit_reconcile.formal }} · 有痕 {{ seasonBoard.audit_reconcile.matched }}
      · 空痕 <span :class="seasonBoard.audit_reconcile.missing ? 'danger-text' : ''">{{ seasonBoard.audit_reconcile.missing }}</span>
      · 争用痕 {{ seasonBoard.audit_reconcile.contention }}
      <span class="pill" :class="seasonBoard.audit_reconcile.ok ? 'ok' : 'bad'">{{ seasonBoard.audit_reconcile.ok ? '本季相符' : '本季有空痕' }}</span>
    </p>
  </div>
</section>`;
