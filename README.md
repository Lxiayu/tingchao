# 数据共情者 — 消费者的 AI 管家

> 欧莱雅第二届美妆科技黑客松 · 赛题1「数据共情者」参赛作品
> **AI 辅助人工客服的智能工作台 + 风险预警看板 + 不良反应法规合规助手**
>
> 定位：不做替代客服的聊天机器人，做让一线客服"看得清、跟得上、判得准"的共情辅助工具。
> 官方两大产出（智能接待辅助插件 / 风险异常预警看板）均已实现，并额外落地不良反应法规合规能力。

> ⚠️ **私人协作仓库说明**：本仓库包含本机 `backend/.env`（真实 Key）、演示数据库与构建产物，
> 仅用于团队两台电脑之间同步；请勿转为公开仓库、勿分享 ZIP。仓库权限一旦扩大，请立即轮换 Key。

---

## 一、快速启动（两种方式）

### 方式 A：一键脚本（推荐）

```bash
./start.sh              # 自动：有 frontend/dist → 单端口(8000，无需 Node)；否则 dev 双进程
./start.sh reload       # 换数据集后重灌：schema 校验 → ETL → 商品目录自动更新 → 启动
./start.sh dev          # 强制开发模式（后端 8000 + 前端 5173 热更新）
./start.sh prod         # 强制单端口（需先构建 frontend/dist）
./start.sh backend      # 只启动后端（用于 API 验证）
```

脚本自动完成：Python 版本检查 → 虚拟环境 → 依赖安装（断网可用已装依赖继续）→
官方数据入库（首次，含列名校验与旧库备份）→ 端口自适应 → 健康检查 → 启动。

**单端口模式**：前端构建产物 `frontend/dist` 存在时，后端直接托管前端——
现场机器**无需 Node/npm**，打开 `http://127.0.0.1:8000` 即可演示。

**无需 API Key 也能完整演示**：未配置 `backend/.env` 时自动进入 Mock 模式
（规则层 + 本地情感层驱动全链路，0 token 消耗，界面与接口完全一致）。

### 方式 B：手动启动

```bash
# 后端
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # 可选：填入 DASHSCOPE_API_KEY（不填则 Mock 模式）
python -m app.etl               # 首次运行：官方 8 表数据入库
uvicorn app.main:app --port 8000

# 前端
cd frontend && npm install && npm run dev   # http://localhost:5173
```

> 运行环境：Python 3.10+、Node 18+。数据库与索引缓存均随包提供，首次启动即可用。

---

## 二、角色化 Agent 流水线（多智能体协作）

系统把客服辅助拆成**职责单一、可独立验证**的角色，规则层与 LLM 层分工协作：

| 角色 | 职责 | 实现 | 成本 |
|---|---|---|---|
| 轨迹 Agent | 跨表聚合买家订单/工单/历史会话，还原服务全轨迹 | `trajectory.py` | 0 token |
| 情绪 Agent | 逐句情绪曲线 + 会话级情绪/趋势判定 | `sentiment.py`（领域词典+SnowNLP）→ LLM 复判 | 0 token + 1 次主调用 |
| 场景 Agent | 10 大类 41 小类场景识别（官方体系，另设 1 个自扩展类；**规则优先、LLM 低置信兜底**） | `scene.py` | 0 ~ 轻档 |
| 知识 Agent | 美妆 SOP/产品/成分/政策知识检索（86 块） | `rag.py`（Qwen embedding + 余弦，磁盘缓存） | 0 LLM token |
| 回复 Agent | 情绪自适应共情回复生成（3 风格候选） | `pipeline.py` + `prompts.py`（qwen-plus 单次 JSON） | 1 次主调用 |
| 合规 Agent | 回复护栏（医疗宣称/绝对化承诺/虚构单号拦截改写） | `guardrail.py` | 0 token |
| 风控 Agent | 规则风险信号 + 升级路径（SLA/处置动作） | `trajectory.py` + `actions.py` | 0 token |
| 合规登记 Agent | 不良反应法定分级/倒计时/第 24 条字段采集 | `compliance.py` | 0 token |
| 承诺追踪 Agent | 从客服话术抽取时限承诺 → **跨会话台账**（办结即关闭） | `promises.py` | 0 token |
| 多模态 Agent | 买家图片证据解析（破损/色号/皮肤/面单 + 疑似修图提示） | `vision.py`（qwen3-vl-plus） | 1 次视觉调用 |
| 彩排 Agent | 候选回复的买家反应预演（反事实模拟，仅相对比较） | `rehearsal.py` | 轻档 ×N 采样 |
| 时光机 Agent | 情绪轨迹外推 + 升级风险分解 + 反事实介入估算 | `emotion_forecast.py` | 0 token |
| 学习 Agent | 客服编辑 → 偏好规则库 → 注入后续生成 | `learning.py` | 0 token 检索 |
| 记忆 Agent | 已验证处置经验 → 案例记忆 → 检索注入 + 复盘合并（长期记忆 v1） | `memory.py` | 0 token 检索 |
| 前置接待 Agent | 智能客服接待 → 转人工 → 插件面板提示 + 中栏子页面展示记录与简报 | `handoff.py`/`botlog.py` | 轻档/0-token |
| 队列 Agent | 平台映射 + SLA 倒计时 + 待回/超时/高风险排序（演示时钟） | `workbench.py` | 0 token |
| 候选 Agent | 432 对真实回复 → 111 簇模板 + 槽位填充 + 特征排序 + 本地/云端/澄清路由 | `suggestions.py` + `scripts/mine_templates.py` | 0 token |

**两段式渐进增强**：前端先取 `/analyze/fast`（本地层，30 会话实测 **4~10ms** 端到端，0 token）立即渲染
情绪曲线、场景、风险、工单预填与合规卡；随后 `/analyze` 异步补齐共情回复与摘要（LLM 精修）。

**P0 工作台闭环（本地优先）**：左栏是**千牛式接待列表**（平台 + SLA 倒计时 + 待回/风险排序）；
右栏首屏是**买家情绪曲线**，下面是**情绪工作台**（云端三版 / 本店素材 / 话术库，均可「插入并编辑」）；
工单/升级/合规/承诺按场景以芯片推到眼前，点右侧图标栏滑出**小抽屉**（左侧收回；全轨迹/工单/升级/合规/承诺）；
轨迹、风险信号、图片证据、规则、知识等低频内容收进底部「更多」。**回放时右栏随消息位置同步**，
已回复/收尾会话不再硬推素材。发送走后端落库，对话内立即出现气泡、倒计时停止、状态变“已回复”。

---

## 三、核心 API

| 接口 | 说明 |
|---|---|
| `GET /api/sessions` | 接待列表（138 会话 + 规则风险排序） |
| `GET /api/queue` | **接待雷达**：平台/SLA 剩余时间/待回/超时/高风险排序（演示时钟） |
| `GET /api/sessions/{id}/suggestions` | **本地候选素材**（0 token，Top-3 + 槽位 + 路由，含 P50 计时） |
| `POST /api/actions/send-reply` | **发送闭环**：落库 `sent_messages`、停表、状态转已回复 |
| `GET /api/sessions/{id}/sent-messages` | 已发送记录（前端与历史消息合并显示） |
| `GET /api/metrics/routing` | 本地/云端/澄清路由计数与上云比例 |
| `GET /api/sessions/{id}/messages` | 会话消息 |
| `GET /api/sessions/{id}/trajectory` | 买家全轨迹卡片（多源融合） |
| `GET /api/sessions/{id}/analyze/fast` | **本地层分析（0 token，毫秒级）** |
| `GET /api/sessions/{id}/analyze?upto_seq=N` | 完整分析（含 LLM 回复，支持回放逐步） |
| `POST /api/actions/ticket-submit` | 确认提交工单（落库 + 推进风险状态） |
| `POST /api/actions/escalate` | 风险升级（落库 + 留痕） |
| `POST /api/actions/risk-status` | 风险事件状态流转（待处理→处理中→已解决→已验证） |
| `POST /api/vision/analyze` | **多模态图片证据解析**（qwen3-vl：类型/描述/风险/疑似修图） |
| `POST /api/sessions/{id}/rehearsal` | **回复彩排室**：候选回复的买家反应预演与推荐 |
| `POST /api/actions/record-edit` | **越改越懂你**：记录发送（采纳/编辑），编辑即蒸馏偏好规则 |
| `GET /api/learning/rules` | 本店偏好规则与学习统计 |
| `POST /api/bot/message` | **智能客服前置接待**一轮对话 + 即时转人工判定 |
| `GET /api/phrases` | **本店快捷话术库**（30 条标准话术，关键词/分类检索，0 token） |
| `POST /api/phrases` | 新建/修改话术（人工客服维护本店话术库，持久化） |
| `DELETE /api/phrases/{id}` | 删除话术（内置软删除 / 自定义硬删除） |
| `GET /api/commitments` | **跨会话服务承诺台账**（未关闭/已关闭，按当前时间判到期） |
| `POST /api/commitments/{id}/close` | 承诺办结关闭（全局台账同步） |
| `GET /api/memory/cases` | **案例记忆**：已验证处置案例（按场景检索） |
| `GET /api/memory/stats` | 案例记忆统计（总数/已验证/命中/场景分布） |
| `POST /api/memory/consolidate` | **复盘**：合并重复案例、累计命中次数 |
| `POST /api/bot/handoff` | **转人工交接简报**（情绪/风险/场景/承诺/建议开场/合规提示） |
| `GET /api/sessions/{id}/bot-handoff` | 前置智能客服完整记录（对话 + 简报） |
| `GET /api/sessions/{id}/bot-summary` | 前置客服摘要（插件面板提示卡用） |
| `GET /api/dashboard/detail` | 预警看板（风险分布/事件/合规时钟/情绪预警/工单积压/用量） |
| `GET/POST /api/workflow` | **处置流程编排**（n8n 式）流程读取/保存 |
| `POST /api/workflow/reset` | 恢复默认处置流程 |
| `POST /api/workflow/evaluate` | 对会话试跑流程（命中路径 + 启用动作 + 逐步 trace） |

---

## 四、量化评估（官方考察方向②）

| 能力 | 指标 | 结果 | 复现命令 |
|---|---|---|---|
| 场景识别（大类/小类） | Acc / Macro-F1 | 规则基线 0.911/0.922 · 0.844/0.792（0 token）；qwen-flash 见报告 | `python -m app.eval.run_scene --backend rule\|llm` |
| 高危会话识别（仅文本） | P / R / F1 | 0.833 / 0.625 / 0.714（holdout 45） | `python -m app.eval.run_risk` |
| 知识检索（RAG） | 命中@1 / 命中@3 | 0.587 / **0.993**（138 会话；混合检索：向量 + 关键词加成；query 含官方场景标签，衡量检索上限，生产模式用预测场景） | `python -m app.eval.run_rag` |
| 回复质量（LLM-as-Judge） | 共情/准确/可操作/自然 | **5.00 / 4.77 / 4.60 / 4.77（总均分 4.78，n=30）** | `python -m app.eval.run_reply --n 30` |
| 评测集划分 | dev 93 / holdout 45 | 分层抽样固定种子，官方标签不进 prompt（无泄漏） | `python -m app.eval.split` |
| RAG A/B（回复质量） | 配对总均分 | 4.213（有 RAG）vs 4.275（无 RAG），Δ 在裁判噪声内 → **不宣称 RAG 提升回复质量** | `python -m app.eval.run_reply_ab` |
| RAG A/B（SOP 覆盖） | 覆盖度 / 正确性 Δ | **+0.416 / +0.083**（n=12 配对）→ RAG 的价值在让处置步骤贴合本店 SOP | `python -m app.eval.run_sop_ab` |
| 候选模板挖掘（P0） | 对数 / 去重 / 簇 | 432 对 → 268 条 → **111 簇**（cos≥0.75）+ **21 条人工精修模板**；Top-1 原句精确 16.2%、Top-3 41.7%、场景一致 97% | `python scripts/mine_templates.py` |
| 本地候选 + 路由回放（P0） | 覆盖率 / 时延 | n=487：可动作 325 条（收尾确认 162 条直接 handled）；本地 48.3% / 云端 46.5% / 澄清 5.2%；有素材 100%、可直发 97.2%；Top-1 场景 98.2%、阶段 91.1%；**P50 ≈7.9ms / P95 ≈11.6ms** | `python scripts/replay_routing.py` |
| 报告汇总 | — | `reports/P1_量化评估报告.md` · P0 见 `reports/P0_replay_metrics.json` | `python -m app.eval.report` |

> 评测脚本内置**熔断保护**：LLM 不可用（降级）时中止并保留既有结果，不产出无意义数据。

---

## 五、Token 成本设计（官方考察方向④）

- **0-token 层**：逐句情绪曲线、规则场景、风险信号、轨迹压缩、RAG 检索、工单预填/升级路径、合规分级、回复护栏
- **本地优先路由**：回放中可动作消息 **46.2%** 本地直出（0 token）；仅高风险/情绪激烈/反讽/缺槽转云端，
  收尾确认（“好的/谢谢/到了”）直接标 handled 不硬推素材；简单会话不调用 `/analyze`
- **分级路由**：轻任务 qwen-flash（场景/裁判）→ 主任务 qwen-plus（会话综合单次 JSON）→ qwen-max 仅预留仲裁
- **上下文压缩**：全轨迹压至 ~200 token 结构化摘要；情绪曲线不进 LLM 输出
- **成本对照**：四档对比（基线/分级路由/轨迹压缩/缓存）与业界参照系见 `reports/P2_成本对比与评测补全.md`

---

## 六、合规与安全设计（官方考察方向⑤）

- **人工在环**：所有写操作（提交工单/升级/状态流转）均由客服点击确认后执行，系统不自动外发
- **回复护栏**：生成后机械校验医疗宣称/绝对化承诺/虚构单号，命中即改写并标注（`guardrail.py`）
- **接地检查**：抽取回复中的时效/金额/折扣断言（如"24小时""¥799"），与知识库片段+轨迹比对，
  无依据即标注"待核实"（`guardrail.check_grounding`）；检索命中不足时提示 LLM"知识库未覆盖"，
  禁止编造具体政策数字
- **法规对齐**：不良反应按《化妆品不良反应监测管理办法》第二十三条分级计时（30/15/3 日）、
  第二十一条平台 7 日转交经营者、第二十四条字段清单采集，可一键复制报告草稿；
  输出标注"参考依据，供人工复核，不替代法务/监管认定"
- **多模态取证**：皮肤类图片经 qwen3-vl 解析后自动映射建议法定分级（15/30 日通道），
  图片仅作辅助证据，最终以工单记录与人工复核为准
- **数据边界**：仅使用赛事官方 MOCK 数据；API Key 存于 `.env` 且已 gitignore，不入库；
  不调用真实千牛/物流/支付系统
- **无敏感功能**：不做客服人员监控类功能；不对消费者做人格化标签，风险表述仅引用工单/消息事实

---

## 七、目录结构

```
backend/
  app/etl.py           官方 8 表 → SQLite（schema 校验/列名别名/脏值容错/旧库备份/自动商品目录）
  app/trajectory.py    全轨迹还原 + 规则风险信号
  app/sentiment.py     情绪 0-token 层（领域词典 + SnowNLP）
  app/scene.py         41 小类场景识别（官方体系 +1 扩展类；规则/qwen-flash）
  app/memory.py        案例记忆（已验证处置经验 → 检索注入 → 复盘合并）
  app/workbench.py     接待雷达（平台映射 / SLA / 队列排序 / 发送落库 / 状态回填）
  app/suggestions.py   本地候选（模板加载 / 槽位填充 / 特征排序 / 本地-云端-澄清路由）
  app/phrases.py       快捷话术库（30 条，0 token 检索）
  app/rag.py           知识检索（86 块，embedding 缓存）
  app/compliance.py    不良反应法规合规（分级/倒计时/字段清单/上报包）
  app/guardrail.py     回复合规护栏
  app/actions.py       工单预填/升级路径/动作落库/状态流转
  app/agent/pipeline.py 两段式分析管线（fast / full）
  app/eval/            量化评估（场景/风险/检索/回复/报告）
  app/main.py          FastAPI 端点
  scripts/             模板挖掘（432 对→111 簇）/ 路由回放指标
  data/knowledge/      12 份知识文档（SOP/产品手册/成分/色号/正品/政策/FAQ）
  data/reply_templates.json    111 条历史回复模板（从真实语料挖掘）
  data/curated_templates.json  12 条人工精修槽位模板（物流/色号/退款/价保等）
  tests/               215 个测试（合规分级/护栏/接地/降级/行动闭环/API 契约/RAG 数值安全/ETL 防呆/话术库/案例记忆/承诺台账/接待队列/候选路由/收尾识别/发送闭环）
frontend/src/
  App.jsx              三栏工作台 + 看板切换（请求代际号防竞态）
  components/          SessionList / ChatWindow / PluginPanel / Dashboard
  components/panel/    情绪曲线 / 情绪工作台 / 右侧抽屉 / 更多 / 话术库 / 前置客服入口
reports/               量化评估报告 / 成本对比 / 评测速览
docs/                  深度调研与差异化战略 / 程序升级方案 / 五维度自查表
```

---

## 八、已知限制（如实说明）

1. **多模态**：已支持**上传图片 → qwen3-vl 解析**（类型/描述/风险提示/疑似修图标注，含皮肤类强制就医转介）；
   官方数据集未提供 29 条图片消息的文件本体，故会话内图片仍以"证据卡"呈现
2. **回复质量**：自然度均分 4.77/5（知识库扩充后由 3.27 提升，n=30），仍有模板腔，改进方向为 prompt 去模板化与事实接地强化
3. **响应时延**：完整分析依赖 LLM，约 8~20s；本地层 8ms 已先行渲染（渐进增强），非阻塞
4. **风险识别**：仅凭文本的漏报均来自"运营侧信号"（工单加急等文本不可见因素），已由规则层跨表补齐
5. **数据规模**：官方 138 会话用于评测；生产化需接入实时流与更大知识库
6. **平台与 SLA（P0 演示口径）**：官方数据无平台字段，按 `session_id` 确定性映射淘宝/京东/抖音并标注
   "演示映射"；SLA 倒计时以服务启动为锚点（演示时钟），回放评测用消息时间，二者不混用；生产接入时替换为真实平台事件
7. **本地候选边界**：P0 仅覆盖文本场景（物流/退款/色号/价保/不良反应等高频类），
   疑似反讽、缺关键槽位、高风险会路由云端或澄清；模板来自本店真实回复，仍需客服编辑后发送
8. **数据现状（截至 11/15 数据集）**：138 会话中 135 条最后一句是买家确认（好的/谢谢/到了），
   实时待回仅 3 条高风险；候选能力通过**会话回放**逐句查看，右栏随之同步，避免用收尾套话充数
