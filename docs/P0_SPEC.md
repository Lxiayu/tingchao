# P0 SPEC · 高并发客服工作台最小闭环

> 版本：2026-11-15 ｜ 分支：`p0-workbench` ｜ 目标：夜间完成 P0，停手待审。
> 原则：**只做能改变客服动作的事**；不新增展示型功能；不自动发送；界面不放讲解。
> 基线提交：`0618cce checkpoint: 决赛前现状（P0 开工基线）`

---

## 0. 目标（Definition of Goal）

让一个客服在 8 个并发会话下，能在 **3 秒内**完成：

1. 看出**先回谁**（平台 / 剩余时间 / 风险）；
2. 点开会话，**一眼看到情绪与风险**（情绪必须首屏，赛题主题）；
3. **100ms 内**拿到一条**本店素材**（相似案例/要点/片段），带来源、匹配度、缺失槽位；
4. **插入并编辑 → 发送**：消息进对话、倒计时停止、状态变"已回复"；
5. 难例自动转云端增强，**不阻塞首响**；断网仍可用；
6. 所有数字可回放验证（本地覆盖率、上云比例、P50/P95、Top-1/3）。

**P0 做完即停手，等审查；不做 P1/P2。**

---

## 1. P0 范围（必须做）

| # | 模块 | 交付 |
|---|---|---|
| 1 | 数据模型 | sessions 增 `platform / sla_policy / last_buyer_at / last_agent_at / reply_status / conversation_version`；新表 `sent_messages`；迁移与测试 |
| 2 | 发送闭环 | `POST /api/actions/send-reply`；`GET /api/sessions/{id}/sent-messages`；前端发送后追加气泡、停表、刷新状态 |
| 3 | SLA 雷达 | 平台映射（固定演示映射）；三套 SLA 策略（可配置）；剩余时间；排序/筛选；右栏芯片 |
| 4 | 候选引擎 | 语料挖掘脚本（432 对→模板）；槽位抽取；特征排序；`GET /api/sessions/{id}/suggestions`；Top-1/3 回放 |
| 5 | 右栏 | 四块：雷达 / 情绪+判断（含迷你曲线）/ 主建议+插入 / 折叠 tabs；情绪首屏；16 卡迁入 tabs |
| 6 | 路由与降级 | 本地/云端/澄清三路；上云计数；云端超时回退；保守 Mock 模板 |
| 7 | 验证 | 157+ 新测试；回放脚本；P50/P95/覆盖率/上云比例/可接受率基线 |

## 2. 非目标（P0 不做）

- 千牛壳复刻；看板重做；流程编排扩展；彩排/时光机进主线；
- 线性模型/ONNX/流式/缓存/并发仿真；
- 真实平台接入；真实买家发送；全自动回复；
- 大段说明文案/产品介绍进入工作区；
- 新的 Agent 角色或新的展示卡。

---

## 3. 用户故事与验收

### US-1 接待队列
作为客服，我打开工作台能看到 8 个会话的平台、剩余时间、风险，按紧迫度排序。
**验收**：左栏/右栏雷达显示平台徽标+倒计时；超时标红；筛选"全部/未回复/即将超时/高风险"；点击切换会话。

### US-2 情绪首屏
作为客服，我点开会话，首屏能看到当前情绪、强度、趋势、迷你曲线、风险与路由。
**验收**：不滚动可见；情绪标签/分数/趋势/迷你曲线来自本地层（0 token）；完整曲线在 tab。

### US-3 本地素材
作为客服，我在 100ms 内看到一条本店素材，带来源、匹配度、缺失槽位；可"换一版"。
**验收**：Top-3 返回；主建议 1 条；来源显示（历史回复/话术库/案例）；缺失必填槽位不展示为"可发"；低置信显示"建议云端/澄清"。

### US-4 发送闭环
作为客服，我插入并编辑后发送，消息出现在对话里，倒计时停止，状态变已回复。
**验收**：`send-reply` 落库；UI 追加客服气泡；`reply_status=responded`；`last_agent_at` 更新；`conversation_version+1`；刷新后仍在。

### US-5 难例升级
作为客服，高风险/低置信/疑似反讽的会话，本地先给安全首句，云端异步增强，不阻塞。
**验收**：路由标记"云端增强中"；本地建议立即可用；云端返回原位替换；超时保留本地；断网可用。

### US-6 模板边界
作为客服，我看到的不是"AI 冷模板"，而是"本店素材/相似案例/回复要点"，最终由我编辑发送。
**验收**：主按钮"插入并编辑"；不自动发送；每条带来源；同场景至少 2 种语气变体；低置信不展示模板。

---

## 4. 数据模型与迁移

### 4.1 sessions 新字段

| 字段 | 类型 | 含义 | 来源 |
|---|---|---|---|
| `platform` | TEXT | taobao/jd/douyin | 固定演示映射（见 4.3） |
| `sla_policy` | TEXT | `taobao_3min` / `jd_30s` / `douyin_90s` | 按 platform |
| `last_buyer_at` | TEXT | 最后一条买家消息时间 | chat_messages |
| `last_agent_at` | TEXT | 最后一条客服消息/发送记录时间 | chat_messages + sent_messages |
| `reply_status` | TEXT | `pending` / `responded` | last_buyer_at > last_agent_at ? pending : responded |
| `conversation_version` | INTEGER | 发送时 +1，用于防竞态 | 默认 1 |

### 4.2 sent_messages

```sql
CREATE TABLE IF NOT EXISTS sent_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT, text TEXT, source TEXT, template_id TEXT,
  match_score REAL, slots_json TEXT, latency_ms REAL,
  ai_text TEXT, edited INTEGER, created_at TEXT);
CREATE INDEX idx_sent_session ON sent_messages(session_id);
```

### 4.3 平台映射（演示）

- 数据无平台字段；用 `chat_messages.shop` 的确定性映射；若无 shop，用 `session_id` 哈希取模：
  - 0 → taobao，1 → jd，2 → douyin；
- 文档与 UI 标注"演示映射"；生产接入时替换为真实平台字段。

### 4.4 SLA 策略（可配置）

| key | 首响 | 每轮 | 说明 |
|---|---:|---:|---|
| taobao_3min | 180s | 180s | 淘宝/天猫 3 分钟 |
| jd_30s | 30s | 180s | 京东首响 30s、每轮 3min |
| douyin_90s | 90s | 600s | 抖音平均响应 90s |

- 计算：`deadline = last_buyer_at + sla_seconds`；`remaining = deadline - now`。
- **演示时钟**：历史数据用真实 now 会全部超时；P0 用"演示锚点"：
  `demo_deadline = server_start + demo_offset(session_id)`，offset 在 -60s~+300s 之间按 hash 分布；
  回放/评测用服务时点（last_buyer_at），不用演示锚点。
- UI 标注"演示时钟"，避免误解。

### 4.5 迁移

- `db.ensure_workbench_schema()`：启动时检查列，缺则 ALTER TABLE；创建 sent_messages；
- ETL schema 同步新增列；`run_etl` 后回填 last_buyer_at/last_agent_at/reply_status/platform/sla_policy/conversation_version；
- 旧库兼容：缺列自动补；不破坏现有查询。

---

## 5. API 契约

### 5.1 `GET /api/queue`

```
?filter=all|unanswered|due_soon|high_risk&limit=50
→ { items:[{session_id, buyer_nick, scene, platform, risk_level, remaining_sec,
            reply_status, last_buyer_at, sla_policy}], total }
```
排序：`remaining_sec` 升序（超时在前）→ 风险降序 → 等待时长降序。

### 5.2 `POST /api/actions/send-reply`

```json
{ "session_id":"S00015", "text":"...", "source":"history_template",
  "template_id":"T012", "match_score":0.91, "latency_ms":12.3,
  "ai_text":"...", "slots":{"订单号":"..."} }
→ { "ok":true, "message":{...}, "reply_status":"responded",
    "last_agent_at":"...", "conversation_version":2 }
```
- 写 sent_messages；更新 sessions；若 ai_text 与 text 不同，调用 learning.record_edit（编辑回流）；
- 不触发真实外发；仅是工作台记录。

### 5.3 `GET /api/sessions/{id}/sent-messages`
返回该会话已发送记录（按时间升序），前端与 chat_messages 合并显示。

### 5.4 `GET /api/sessions/{id}/suggestions?upto_seq=`
```
→ { "items":[{ "template_id","text","source","match","missing":[],
               "stage","slots":{...} }],
    "route":"local|cloud|clarify",
    "reason":"...", "latency_ms": 12.3 }
```
- 本地 0 token；Top-3；
- 必填槽缺失 → `missing` 非空，UI 不标"可发"；
- 无候选/低置信 → items=[] + route=cloud/clarify。

### 5.5 `GET /api/metrics/routing`
```
→ { "local": n, "cloud": n, "clarify": n, "cloud_ratio": 0.23 }
```
- 进程内计数；重启清零；回放脚本单独输出。

---

## 6. 候选引擎

### 6.1 离线语料

- 脚本 `scripts/mine_templates.py`：432 对买家→客服回复；
- 事实值替换（订单/物流/商品/金额/快递/批次/买家）→ 占位符；
- 通用模式（时效/金额/日期/单号）→ 占位符；
- 政策常量（15天价保/30天）不替换，登记 `policy_refs`；
- 聚类（cos≥0.75）→ 111 簇，选代表；
- 产出 `backend/data/reply_templates.json`，字段：id/text/scene/intent/stage/required_slots/optional_slots/policy_refs/source/source_count/example_sessions/last_verified/adoption。

### 6.2 槽位

- 来源：orders/tickets/chat_messages/sessions；
- 字段：order_id, tracking_no, courier, product_name, paid_amount, qty, batch_no, buyer_nick, shop；
- 策略：必填缺失 → 不"可发"；可选缺失 → 删除从句；金额仅场景允许时填；内部字段永不填。

### 6.3 排序特征

1. 文本相关（字符 2-gram 余弦/BM25）；
2. 场景匹配（scene_minor）；
3. 阶段匹配（首响/核实/方案/承诺/收尾）；
4. 槽位完整度；
5. 风险兼容（禁语/护栏）；
6. 历史采纳（sent_messages 计数，冷启动 0）；
7. 来源优先级（话术库 > 高采纳历史 > 案例）。

过滤：场景不匹配、风险不兼容、必填槽缺失、护栏命中 → 降权/剔除。
输出 Top-3；P50 <100ms。

### 6.4 阶段识别（规则）

- 首响：此前无客服消息；
- 核实：买家发图/提到"照片/底标/单号"，或客服上一轮在要信息；
- 方案：提到换货/退款/补发/工单；
- 承诺：出现时限词（小时/工作日/明天）；
- 收尾：祝/后续/谢谢/没问题。

### 6.5 护栏

- `guardrail.check_reply`：医疗宣称/绝对化/虚构单号；
- `guardrail.check_grounding`：数字/日期/流水号必须能溯源；
- 不过 → 不展示该候选；宁可少给。

---

## 7. 路由与降级

### 7.1 路由

| 条件 | 路由 |
|---|---|
| 风险 high/critical、不良反应、维权/欺诈/仅退款、批次聚集 | cloud |
| 情绪强度≥2 或趋势下降 | cloud |
| 无候选 / 必填槽缺失 / 置信低 / 疑似反讽 | cloud 或 clarify |
| 低风险白名单 + 场景/阶段匹配 + 槽位齐 + 匹配高 | local |
| 其余 | local + 可点"增强" |

### 7.2 降级

- 云端超时 4–5s → 保留本地；后台不阻塞；
- 四级：CLOUD_OK → CLOUD_FALLBACK → LOCAL_ONLY → RULE_ONLY；角标显示；
- **修改 `_mock_reply`**：删除"24小时/一定满意"等未核验承诺，改为"我先为您核实/已提交人工处理/请补充以下信息"。

---

## 8. 右栏 UI（四块 + tabs）

> **P0.5 修订（11/15 第二轮用户反馈）**：接待雷达移至左栏；右栏改为
> 情绪曲线置顶 → 情绪工作台（云端三版/本店素材/话术库）→ 场景化待办芯片 → 底部“更多”；
> 右侧图标栏滑出覆盖式抽屉（全轨迹/工单/升级/合规/承诺）。以下为 P0 初版设计，保留作对照。

```
① 雷达（一行半）：待回/即将超时/上云比例 + 会话芯片（平台+剩余时间+风险色）
② 情绪+判断（一行+迷你曲线）：情绪/分数/趋势 | 风险/路由
③ 主建议（一条）：本店素材/相似案例 + 来源/匹配度 + [插入并编辑][换一版][看依据]
④ 折叠 tabs：完整曲线/轨迹/合规/承诺/案例/操作/片段/话术/知识
```

规则：
- 情绪首屏；完整曲线一键；
- 一条主建议；备选"换一版"；
- 不弹窗/不抢焦点/不自动滚动/不自动发送；
- **不放讲解文案**；只放数据、标签、动作；帮助用 tooltip；
- 400px 无横向滚动；首屏不滚动。

---

## 9. 模板边界（防"冷模板"）

1. 来源本店（历史回复/案例/话术库），不是模型生成；
2. 客服是作者：主按钮"插入并编辑"，不自动发送；
3. 个性化：槽位 + 情绪语气 + 历史上下文；同场景 ≥2 变体；
4. 命名"本店素材/相似案例/回复要点"，不叫"AI 回复"；
5. 低置信/缺槽/反讽 → 不展示模板；
6. 编辑回流，定期抽检删模板腔；
7. 禁止整段套话、未核验数字、自动发送。

---

## 10. 指标与验证

### 10.1 回放脚本 `scripts/replay_routing.py`

- 998 条消息逐条跑：候选、槽位、路由；
- 输出：本地覆盖率、上云比例、Top-1/Top-3 可接受率（先用"场景+阶段+槽位"规则判定，后续人工抽检）、P50/P95；
- 写入 `reports/P0_replay_metrics.json`。

### 10.2 验收线

- 157 旧测试全绿 + 新增 ≥30 测试；
- `suggestions` P50 <100ms；
- 发送闭环测试通过；
- 断网可用；
- 右栏首屏无滚动（前端手测/截图）。

---

## 11. 文件地图与任务拆分

| 文件 | 改动 |
|---|---|
| `backend/app/db.py` | `ensure_workbench_schema()`、迁移 |
| `backend/app/etl.py` | schema 新列、回填 |
| `backend/app/sessions.py`（新） | 平台映射/SLA/队列/状态 |
| `backend/app/templates.py`（新） | 模板加载/槽位/排序 |
| `backend/app/suggestions.py`（新） | 候选服务/路由 |
| `backend/app/main.py` | queue/send/sent/suggestions/metrics 端点 |
| `backend/app/actions.py` | send_reply |
| `backend/app/agent/pipeline.py` | 路由标记/上云计数（最小改动） |
| `backend/app/llm.py` | 保守 Mock |
| `scripts/mine_templates.py`（新） | 语料挖掘 |
| `scripts/replay_routing.py`（新） | 回放指标 |
| `frontend/src/api.js` | 新接口 |
| `frontend/src/App.jsx` | sent 状态/队列刷新 |
| `frontend/src/components/ChatWindow.jsx` | 发送闭环/合并 sent |
| `frontend/src/components/PluginPanel.jsx` | 雷达/情绪/主建议/tabs |

---

## 12. 风险与回滚

| 风险 | 兜底 |
|---|---|
| 候选质量差 | 低置信不展示；只演示高置信场景；保留云端 |
| 槽位错填 | 必填缺失不展示；接地检查 |
| 迁移破坏旧库 | 启动时备份；ALTER 只加列；测试覆盖 |
| UI 改造破坏现有 | 保留旧卡片，包进 tabs；可回退分支 |
| 时间不够 | 保 1–4；5–6 简化；P1 不做 |
| 回滚 | `git checkout main`（基线 `0618cce`）或 `git revert` |

---

## 13. 已定默认（无需再问）

- 平台：固定演示映射，标注；
- SLA：三套可配置；
- 演示时钟：服务启动锚点，UI 标注；
- 发送：只落库不真实外发；
- 情绪：首屏保留；
- 讲解：全部移出工作区。

---

## 14. Definition of Done

- [x] 数据迁移通过，旧库可用；
- [x] 发送闭环：消息进对话、停表、状态变；
- [x] 队列：8 会话可见、可排序/筛选；
- [x] 候选：Top-3、来源、槽位、护栏、P50<100ms；
- [x] 右栏四块、情绪首屏、无讲解、首屏不滚动；
- [x] 路由/降级：简单本地、高风险云、断网可用；
- [x] 回放脚本出数；
- [x] 旧测试全绿 + 新测试；
- [x] 更新 README/开发顺序表；
- [x] 提交到 `p0-workbench`，停手待审。

### 14.1 完成记录（2026-11-15 夜）

| 项 | 结果 |
|---|---|
| 测试 | **215 passed**（新增覆盖：迁移/队列/SLA/发送版本/槽位/阶段/路由/护栏/接地/Top-3/收尾识别/API 契约） |
| 回放 | n=487；收尾确认 162 条直接 handled；可动作 325 条 —— 本地 48.3% / 云端 46.5% / 澄清 5.2%；有素材 100%、可直发 97.2%；Top-1 场景 98.2%、阶段 91.1% |
| 时延 | 候选 P50 **7.9ms** / P95 **11.6ms**（0 token） |
| 发送 | `send-reply` 落库 + 状态转 responded + `conversation_version` +1；前端气泡即时出现、左栏待回数下降 |
| UI | **P0.5 按使用场景重构**：左栏千牛式接待列表（平台/倒计时/待回）；右栏情绪曲线置顶 → 情绪工作台（云端三版/本店素材/话术库）→ 待办芯片 → 底部更多；右侧图标栏垂直居中，滑出小抽屉（左侧收回按钮；全轨迹/工单/升级/合规/承诺）；回放同步 |
| 与 SPEC 差异 | 迁移实现放在 `workbench.py:init_workbench_tables()`；模板合入 `suggestions.py`；接待雷达从右栏移到左栏（原 SPEC 为右栏雷达） |
| 已知缺口 | 候选以模板+槽位为主，接受率仍靠规则代理指标；真实客服抽检与编辑距离留 P1 |
