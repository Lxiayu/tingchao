# 数据共情者 — 消费者的 AI 管家

> 欧莱雅第二届美妆科技黑客松 · 赛题1 参赛项目
> 情感感知型智能客服 Agent + 风险预警看板 + **不良反应法规合规助手**（v0.3 · 早鸟版）

## 系统组成

```
backend/   FastAPI + SQLite + Qwen(百炼)
  app/etl.py          官方业务数据 xlsx(8表) → SQLite
  app/trajectory.py   全轨迹还原：跨表聚合买家 订单/工单/历史会话/风险信号
  app/llm.py          Qwen 客户端（分级路由 + token 统计 + 故障自动降级 mock）
  app/sentiment.py    情绪三层管线的 0-token 层：领域词典 + SnowNLP 逐句打分
  app/scene.py        场景识别：41 小类规则基线(0 token) + qwen-turbo 分类器
  app/compliance.py   法规合规助手：不良反应法定分级(30/15/3日) + 第24条字段清单 + 上报字段包
  app/guardrail.py    回复合规护栏：医疗宣称/绝对化承诺/虚构单号拦截改写（0 token）
  app/rag.py          美妆 SOP 知识库检索（Qwen embedding + numpy，检索 0 LLM token）
  app/actions.py      行动闭环：工单预填/升级路径/动作落库/风险状态流转
  app/agent/          分析管线：轨迹→情绪→场景→RAG→护栏→共情回复（单次 JSON）
  app/eval/           量化评估：分层评测集 / 场景与风险评测 / 报告生成
  app/main.py         API：sessions / trajectory / analyze / actions / dashboard
  tests/              pytest 单测（合规分级/护栏/降级/行动闭环，21 用例）
frontend/  React + Vite 三栏工作台（还原千牛布局）
  左：接待列表（风险排序）  中：会话回放（情绪色块/急降标注/证据卡）
  右：AI 共情插件区（合规助手卡/回复护栏角标/工单预填/升级）  + 风险预警看板
```

## 快速启动

### 1. 后端

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # 填入 DASHSCOPE_API_KEY
python -m app.etl             # 官方数据入库（首次运行一次）
uvicorn app.main:app --reload --port 8000
```

不配置 API Key 也能跑：自动进入 Mock 模式（规则回退），全链路可演示、0 token 消耗。

### 2. 前端

```bash
cd frontend
npm install
npm run dev                   # http://localhost:5173
```

## 核心 API

| 接口 | 说明 |
|------|------|
| `GET /api/sessions` | 接待列表（138 会话 + 规则层风险等级排序） |
| `GET /api/sessions/{id}/messages` | 会话消息 |
| `GET /api/sessions/{id}/trajectory` | 买家全轨迹卡片（多源融合） |
| `GET /api/sessions/{id}/analyze?upto_seq=N` | Agent 综合分析（回放模式支持逐步分析） |
| `GET /api/dashboard/overview` | 预警看板基础数据 |

## 量化评估（考察方向②）

```bash
cd backend
python -m app.eval.split                         # 138 会话分层抽样 → dev 93 / holdout 45
python -m app.eval.run_scene --backend rule      # 场景识别 0-token 基线
python -m app.eval.run_scene --backend llm       # qwen-turbo（需 API Key）
python -m app.eval.run_risk                      # 高危会话文本层识别（GT=工单反推）
python -m app.eval.report                        # 汇总 → reports/P1_量化评估报告.md
```

当前 holdout 指标（0-token 基线，无 API Key 即可复现）：
场景大类 Acc 0.911 / Macro-F1 0.922，小类 Acc 0.844 / Macro-F1 0.792；
高危识别 P 0.833 / R 0.625（漏报均为文本不可见的运营侧信号 → 全轨迹融合补齐）。

## 对赛题考察方向的映射

1. **功能完整性/贴合工作台**：三栏布局还原千牛工作台，插件在官方指定的右侧区域
2. **智能分析准确度**：官方 scene 标签构建分层评测集，holdout 报告 Acc/Macro-F1（见上节）
3. **技术创新**：多源融合全轨迹还原（0 token 规则层）+ 情绪自适应回复（LLM 层）
4. **Token 成本优化**：分级模型路由 / 轨迹压缩为 ~200 token 摘要 / 单次 JSON 调用 / usage 统计内置

## 路线图（对应 docs/02 技术方案 v2 §九 + docs/08 程序升级方案）

- [x] P0 数据层 + Agent 骨架 + 工作台
- [x] P1 情绪三层管线 + 41 小类场景评测
- [x] P2 美妆知识库 RAG + 情绪自适应回复
- [x] P2.5 行动辅助（工单预填 / 升级路径 / SOP 步骤）
- [x] P4 风险预警看板（KPI/风险事件/场景热力/闭环状态流转）
- [x] 早鸟强化包（2026-10-06）：LLM 故障降级 / **法规合规助手**（不良反应 30/15/3 日法定倒计时 + 第 24 条字段清单 + 上报字段包导出）/ **回复合规护栏**（医疗宣称/绝对化承诺/虚构单号拦截）/ 行动闭环落库 / 证据卡 + 情绪急降标注 + 看板合规概览
- [ ] P3 残留：多模态图片解析（qwen3-vl）
- [ ] P5 量化评估补全（30 条回复评测 / 成本对比 / 消融）
- [ ] P6 PPT + 演示视频（早鸟版提交）
