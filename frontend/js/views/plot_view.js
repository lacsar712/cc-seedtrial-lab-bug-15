export const plotView = `
<section class="view" v-if="tab===2">
  <header class="view-head"><h2>小区布设</h2><p class="muted">重复区与候选/对照角色；小区与性状是 DUS 判定的田间证据，不替代发证审计钉</p></header>
  <div class="toolbar">
    <select v-model.number="selectedSeason"><option v-for="s in seasons" :key="s.id" :value="s.id">{{ s.code }}</option></select>
    <button class="btn" @click="loadPlots">刷新小区</button>
  </div>
  <div class="badge-row" v-if="plots.length">
    <span class="pill">小区总数 {{ plots.length }}</span>
    <span class="pill ok">候选区 {{ plotRoleCount('candidate') }}</span>
    <span class="pill warn">对照区 {{ plotRoleCount('check') }}</span>
    <span class="pill">重复数区间 {{ plotReplicateSpan() }}</span>
  </div>
  <table class="data-table stripe">
    <thead><tr><th>小区</th><th>品种</th><th>重复</th><th>角色</th><th>面积㎡</th></tr></thead>
    <tbody>
      <tr v-for="p in plots" :key="p.id">
        <td>{{ p.plot_code }}</td><td>{{ p.variety_name }} <span class="muted">{{ p.variety_code }}</span></td>
        <td class="num">{{ p.replicate_no }}</td><td><span class="pill">{{ p.plot_role }}</span></td>
        <td class="num">{{ p.area_m2 }}</td>
      </tr>
    </tbody>
  </table>
  <p class="hint">布设完整性只支撑 DUS 封存与正式发证前置校验；「审计失败仍提交正式」的账实核对在总览页/操作审计页：每张正式证必须钉有同证号发证审计痕。</p>
</section>`;
