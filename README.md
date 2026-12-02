# cc-seedtrial-lab · 种业田间试验审定台

**所属领域：其它垂类行业 · 子方向：种业审定与田间试验（非 Web3、非电力出清、非矿样化验、非跨链、非岸桥装卸）**

面向省级种业审定办公室的田间小区试验台：试验季排程 → 小区布设 → 性状记载 → DUS（特异性/一致性/稳定性）审查封存 → 正式审定证书落库。支持影子审定草案与争用锁。

## 一键起

```bash
docker compose up -d --build
# 浏览器 http://localhost:12720
```

开发回路（秒级）：

```bash
cd backend && python -c "from db import init_db; init_db()"
uvicorn app:app --app-dir . --reload --port 12720
pytest -q
```

默认账号：`dispatcher` / `seedtrial`（审定调度）、`observer` / `seedtrial`（只读）。

## 主链路骨架

未过 DUS 封存禁发正式审定证。正确性钉在落库路径：甲=封存校验与正式证同事务直写（失败则正式证表无新增）；乙=独立影子审定草案，升正前正式证零改动，齐套后服务端原子迁移。禁止把取舍写成「整笔拒写/回滚」状态机（平台会收进 H1，H3 空）。

## 模块

- `trial_svc` 试验季与品种入试
- `plot_svc` 小区布设与重复
- `phenotype_svc` 性状记载
- `dus_svc` DUS 审查与封存
- `certificate_svc` 审定证书草案/升正/正式
- `locks_svc` 行级争用
- `audit_svc` 审计
- `stubs_molab` / `stubs_weather` 分子标记实验室与气象站空桩

## 修册 · seedtrial-bugfix-15（审计异常被吞，正式证仍提交）

**缺陷形态**：埋雷快照 `6a0a881` 中，审计口 `audit_svc.must_audit_ok` 是恒抛 `RuntimeError('audit failed')` 的空桩；发证主链 `certificate_svc.post_formal` 先插入正式证，再以 `try: must_audit_ok(conn) except Exception: pass` 把审计异常吞掉，随后裸写审计痕并 `commit` —— 审计失败时正式证照样提交（失败测甲见红）。与此同时，埋点空桩 `paint_15.py` 的 `mix_ok` 恒返回 True、`lamp` 无条件写「口径已齐」绿旗，前端 `paint_overlay.js` 硬编码恒绿，审计空痕与正式证撕裂时总览页/覆盖层仍亮成功（失败测乙见红）。

**修包择路：甲路径（同败）——已采用，发证落点维持现网。** 正式证落点仍是 `POST /api/certificates/post_formal` 与 `certificates` 表 `cert_kind='formal'`，不改表、不改入口。在**同一个 sqlite 事务**内按序完成：审计口硬闸 `must_audit_ok` → 正式证 INSERT → `record_audit_trace`（同事务 INSERT，并按 id/action/target 回读核验）→ 按证号互钉回读 → `conn.commit()`。任一审计环节失败，边界适配器 `_audit_boundary` 只把异常**翻译**为 `HTTPException(503)`（绝不 `except: pass` 吞掉），异常穿过 `with connect()` 触发整笔回滚，正式证册零落笔、响应绝不为 200。修包锁死审计口，不设先证后痕或旁路补痕。

**乙路径（暂存匣）——仅记录为备选取舍，本次不采用**：先写影子审定暂存匣（正式栏零改动），审计痕与匣内记录同事务落齐后，再由服务端原子晋升到 `certificates` 正式栏。优点是发证主事务短、可跨库；代价是新增暂存模型与晋升幂等面，且仍须保证「痕齐才晋升」。甲路径凭单库单事务拿到等价「同败」语义，改动面最小，契合现网 SQLite 落点。

**联改两处吞审计（禁止单点注释救齐三红）**：

1. **审计服务 × 发证边界联改**：`backend/audit_svc.py` 把恒抛空桩换成硬闸 `must_audit_ok`、带往返核验的 `record_audit_trace`、账实核对 `reconcile_audit_cert` 与 `GET /api/audit/reconcile`；`backend/certificate_svc.py` 删除 `except Exception: pass`，改为同事务审计边界 + 503 翻译，`GET /api/certificates` 用关联子查询逐证回钉 `audit_ok`。`promote_draft` 走同一边界（逐证同事务落痕）。
2. **吞账假绿埋点空桩联改**：`backend/paint_15.py` 的灯态只认真实 reconcile（`mix_ok` 对齐才 True，对账故障判红）；`frontend/js/paint_overlay.js` 删除硬编码恒绿，改为拉 `/api/audit/reconcile` 派生灯态、失败显灰、15s 轮询。
3. **五页强制走查顺序**（操作审计页 → 审定总览页 → 小区布设页 → 对照差异页 → 试验季页）全部接真账：`audit_view.js` 接对账面板/空痕明细/争用痕专区；`overview_view.js` 渲染 `paint_chip` 与完整 `audit_reconcile`；`plot_view.js` 补角色/重复计数并声明小区证据不替代审计钉；`compare_view.js` 加性状账↔审计账口径边界；`season_view.js` 加本季对账面板；`cert_view.js` 加逐证「已钉痕/空痕」`audit_ok` 列与甲/乙口径说明；`app.js` 在登录、刷新、发证/升正后统一刷新对账与灯态；`css/app.css` 补灯、对账面板、撕裂行/争用行样式。
4. **账实核对**：`reconcile_audit_cert` 以关联子查询把每张 formal 证与同证号 `action='正式审定发证'` 的最新审计痕互钉，返回 `{ok, formal, matched, missing, missing_trace[], contention, mutex_key, issue_action}`；`dashboard_svc` 总览 `paint_chip/audit_reconcile` 与季板 scoped 对账均出自同一口。外部空桩桥 `stubs_molab/stubs_weather`（501）与审计链无关，行为未改，`tests/test_stubs.py` 保持绿。
5. **并发可靠性底座**：`backend/db.py` 的 `connect()` 统一 `PRAGMA foreign_keys=ON`、`busy_timeout=30000`、`journal_mode=WAL`（尽力）、`synchronous=NORMAL`，配合抢键遇 `database is locked` 的退避重试。

**验证（2026-12-02 本轮复跑，容器内慢盘负载）**：

- 红证（修复前，前序会话已完成）：三个指定文件对埋雷快照均红——甲在 `except: pass` 下拿到 200 且正式证计数为 1、留下发证痕；乙的源码守卫在硬编码「口径已齐」/去空格 `aligned:true` 处红、总览/审计/证书页未接真核对口；争用测在无互斥时两路可双胜、败阵可占正式栏。
- 绿证：`python3 -m pytest tests/st_b15_audit_swallow.py tests/st_b15_mirage_as.py tests/st_b15_race_as.py -q` → **8 passed**（甲 3 + 乙 3 + 争用 2）；`tests/st_b15_race_as.py` 连跑 3 轮各 **2 passed**（0.92s / 1.47s / 1.39s），确定性焊缝无抖动。
- 全量回归：`python3 -m pytest tests/ -q`（pytest 默认只收集 `test_*.py`，故为既有 8 测）→ **8 passed**；六个既有文件与三个 `st_b15_*` 文件显式合跑 → **16 passed in 8.84s**（health/login、compare/report、DUS 封存发证、formal 需 DUS 409、locks、stubs 501 全绿）。
- 前端无 JS 构建/测试 runner：8 个改动 JS 以 ESM 复制为 `.mjs` 后 `node --check` 全部 OK；FastAPI TestClient 取 `/assets/js/paint_overlay.js`、`app.js`、四个视图与 `/assets/css/app.css` 均 200，送达的 overlay 含真实核对口且无旧假绿字面量。
- 并发脚本实测见下节。

**消缺札辰**：本题与兄弟缺陷「功能侧盯审计失败同滚」链路不同——彼题要求审计失败时业务操作与审计同事务回滚（同滚）；本题病灶是**审计异常被发证端吞掉、假绿埋点又把空痕洗成成功**（吞审计仍提交）。故修法不是再补一处回滚，而是把审计口变成发证事务内不可绕过的硬边界，并让所有页面灯只服从审计↔正式证账实核对。

## 并发修段 · 占位键「审计证书互斥」（另起一段，不属于上面的甲/乙取舍正文）

并发争用是独立修段，占位键固定为 `AUDIT_CERT_MUTEX_KEY = "审计证书互斥"`，落 `row_locks(lock_key PRIMARY KEY, holder, acquired_at, ttl_seconds)`；holder 为会话级唯一 `f"{user}#{uuid4().hex[:12]}"`，TTL 300s，崩溃残留锁经 `lock_expired` 判定后可接管。

- **胜路**：INSERT 占位行成功并提交 → 进入证书事务完成「正式证 + 发证痕」同落 → `finally` 按 `lock_key+holder` 精确释放。
- **败路**：INSERT 撞 `sqlite3.IntegrityError` → 读胜者 holder；锁未过期时**只在独立短事务写一条 `action='审计证书互斥争用'` 争用痕**（detail 含 `winner_holder/loser_holder/reason='mutex_busy'/ttl_seconds`）并提交，随即抛 `CertMutexContended`，路由翻译为 **409**；败路不进入证书事务、不插正式证——空痕禁提交证书。瞬态 `database is locked` 走 WAL + 30s busy_timeout + 25s 退避重试，锁排队不等于争用败阵。
- **确定性争用测** `tests/st_b15_race_as.py`：在补丁后的 `acquire_audit_cert_mutex` 外套 `threading.Barrier(2)` 对齐两路，并让胜路在真实抢键提交占位行后**阻塞到败路 `except CertMutexContended` 置位的 `Event`**，保证占位行在败路 INSERT 期间必然存在（朴素 Barrier 只对齐调用到达、不保证语句重叠，曾出现约 1/3 调度漂移双胜）。断言：状态严格 `[200,409]`；败者 detail 含键名；水稻季正式证恰 1 张且证号等于胜路响应、`audit_ok=True`；`正式审定发证` 痕恰 1 条且钉该证号；争用痕恰 1 条且 target=「审计证书互斥」、载荷字段齐全；`/api/audit/reconcile?season_id=` 为 `ok=True`；`/api/locks` 无该键残留。
- **压迫交付物**：`race_st_b15_as`（可执行 bash 包装）与 `race_st_b15_as.py`（httpx + ThreadPoolExecutor，自启临时 uvicorn + 临时 DB，收尾自动杀进程）。本轮实测退出码 0：20 轮 Barrier 双请求中真实相撞一胜一败 13 轮、错峰串行双胜 7 轮、异常 0；双阵响应计数 200=27 / 409=13；P6 波 `--p6-concurrency 6 --p6-total 132` 结果 200=11、409=121、其它=0，**`p6_score=132`（压迫目标要求 >110）**；账实差分精确闭合——正式证增量 +38（=双阵 200 数 27 + P6 胜 11）、发证痕 +38、争用痕 +134（=双阵 409 数 13 + P6 409 121），`reconcile={'ok': True, 'formal': 38, 'matched': 38, 'missing': 0, 'contention': 134, 'mutex_key': '审计证书互斥'}`，输出 `P6_RESULT p6_score=132 target_gt=110 ... reconcile_ok=True pass=True`。
