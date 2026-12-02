export const auditView = `
<section class="view" v-if="tab===7">
  <header class="view-head">
    <h2>操作审计</h2>
    <p class="muted">动作留痕、字段变更，以及审计痕与正式证的账实核对（数据口 GET /api/audit/reconcile）</p>
  </header>

  <div class="panel reconcile-panel" :class="auditReconcile && auditReconcile.ok ? 'is-ok' : 'is-bad'">
    <div class="toolbar">
      <h3 style="margin:0">审计↔正式证 账实核对</h3>
      <button class="btn" @click="loadAuditReconcile">刷新核对</button>
    </div>
    <template v-if="auditReconcile">
      <p class="reconcile-banner">
        <span class="pill" :class="auditReconcile.ok ? 'ok' : 'bad'">
          {{ auditReconcile.ok ? '账实相符：每张正式证都有同证号发证审计痕' : '账实撕裂：存在审计空痕正式证，禁止亮成功' }}
        </span>
      </p>
      <div class="badge-row">
        <span class="pill">正式证 {{ auditReconcile.formal }}</span>
        <span class="pill ok">已钉发证痕 {{ auditReconcile.matched }}</span>
        <span class="pill bad">空痕 {{ auditReconcile.missing }}</span>
        <span class="pill warn">审计证书互斥争用痕 {{ auditReconcile.contention }}</span>
        <span class="pill">互斥占位键 {{ auditReconcile.mutex_key }}</span>
      </div>
      <table class="data-table" v-if="missingTraceList.length">
        <thead><tr><th>空痕正式证号</th><th>季</th><th>品种</th><th>开立人</th><th>问题</th></tr></thead>
        <tbody>
          <tr v-for="m in missingTraceList" :key="m.cert_id" class="torn-row">
            <td><strong>{{ m.cert_no }}</strong></td>
            <td class="num">{{ m.season_id }}</td>
            <td class="num">{{ m.variety_id }}</td>
            <td>{{ m.created_by }}</td>
            <td><span class="pill bad">{{ m.reason === 'formal_cert_without_audit_trace' ? 'formal_cert_without_audit_trace' : m.reason }}</span></td>
          </tr>
        </tbody>
      </table>
      <p class="hint" v-else>无缺痕正式证；历史撕裂账会一直挂红，不会被新发证的绿色洗掉。</p>
    </template>
    <p class="muted" v-else>核对数据加载中…（若取数失败请点「刷新核对」，页灯不会再硬编码为齐套）</p>
  </div>

  <div class="panel" v-if="contentionLogs.length">
    <h3>审计证书互斥争用痕（败阵只记痕、不占正式栏）</h3>
    <table class="data-table">
      <thead><tr><th>动作</th><th>占位键</th><th>败阵会话</th><th>胜阵持锁者</th><th>时刻</th></tr></thead>
      <tbody>
        <tr v-for="a in contentionLogs" :key="a.id" class="contention-row">
          <td><span class="pill warn">{{ a.action }}</span></td>
          <td>{{ a.target }}</td>
          <td class="muted">{{ contentionLoser(a) }}</td>
          <td class="muted">{{ contentionWinner(a) }}</td>
          <td class="muted">{{ a.created_at }}</td>
        </tr>
      </tbody>
    </table>
    <p class="hint">两路并发抢占位键「审计证书互斥」时，胜阵同事务落证+发证痕，败阵仅留一条「审计证书互斥争用」痕并收到 409。</p>
  </div>

  <div class="grid-2">
    <div class="panel">
      <h3>审计日志</h3>
      <table class="data-table">
        <thead><tr><th>动作</th><th>目标</th><th>操作者</th><th>时刻</th></tr></thead>
        <tbody>
          <tr v-for="a in audits" :key="a.id" :class="{ 'contention-row': a.action && a.action.indexOf('争用') >= 0 }">
            <td>
              {{ a.action }}
              <span class="pill warn" v-if="a.action && a.action.indexOf('争用') >= 0">争用</span>
            </td>
            <td>{{ a.target }}</td><td>{{ a.actor }}</td><td class="muted">{{ a.created_at }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel">
      <h3>变更历史</h3>
      <table class="data-table">
        <thead><tr><th>表</th><th>字段</th><th>旧→新</th><th>操作者</th></tr></thead>
        <tbody>
          <tr v-for="h in history" :key="h.id">
            <td>{{ h.table_name }}</td><td>{{ h.field }}</td>
            <td class="muted">{{ h.old_value }} → {{ h.new_value }}</td><td>{{ h.actor }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</section>`;
