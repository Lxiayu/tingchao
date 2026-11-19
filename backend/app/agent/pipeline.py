"""Agent 分析管线：本地层（0-token）→ LLM 精修层，两段式渐进增强。

工作流（对应技术方案 §三，分级路由见 §六）：
  ① 本地层 analyze_fast（0 LLM token，毫秒级）
     轨迹还原 → 逐句情绪打分(词典+SnowNLP) → 规则场景识别 → 规则风险 → 行动辅助/合规卡
  ② LLM 精修层 analyze_session（在本地层之上追加）
     场景轻档复判(qwen-turbo) → RAG 知识检索 → 会话级综合(qwen-plus 单次 JSON)
     → 回复合规护栏(0 token 改写) → 合并规则风险 → 输出插件所需全部数据

前端用法：先取 /analyze/fast 立即渲染（情绪/场景/风险/工单预填/合规卡），
再取 /analyze 异步补上共情回复与摘要——"本地层秒出，LLM 精修"。

Token 优化：情绪曲线不进 LLM 输出；轨迹压缩 ~200 token；场景走 turbo；RAG 检索 0 LLM token。
"""
import os
from datetime import datetime

from .. import (actions, compliance, config, db, emotion_forecast, guardrail,
                learning, memory, promises, rag, scene, sentiment, trajectory)
from ..llm import chat_json, usage_stats, use_mock
from . import prompts

RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}
RISK_NAMES = ["low", "medium", "high", "critical"]


def _known_ids(traj: dict) -> set:
    """轨迹中真实存在的单号集合（护栏校验"不得虚构单号"用）。"""
    ids = set()
    ov = traj.get("buyer_overview", {})
    for o in traj.get("current_orders", []) + ov.get("orders", []):
        for k in ("order_id", "tracking_no"):
            if o.get(k):
                ids.add(str(o[k]))
    for t in traj.get("current_tickets", []) + ov.get("tickets", []):
        if t.get("ticket_id"):
            ids.add(str(t["ticket_id"]))
    return ids


def _batch_count(batch_no) -> int:
    """同批次号不良反应工单数（聚集信号）；占位/未知批号不参与聚集。"""
    batch_no = str(batch_no or "").strip()
    if batch_no in ("", "0", "00", "-", "无"):
        return 1
    n = 0
    for r in db.query("SELECT detail FROM tickets WHERE ticket_type='不良反应'"):
        if str((db.parse_ticket(r)["detail"].get("产品批次号") or "")).strip() == batch_no:
            n += 1
    return max(n, 1)


def _compliance_for(traj: dict, messages) -> dict | None:
    """不良反应工单 → 法规合规卡片（分级/倒计时/第24条字段清单）。"""
    tickets = traj.get("current_tickets", []) + traj.get("buyer_overview", {}).get("tickets", [])
    adverse = next((t for t in tickets if t.get("ticket_type") == "不良反应"), None)
    if not adverse:
        return None
    as_of = None  # 以服务时点（最后一条已分析消息时间）计法定倒计时
    if messages:
        try:
            as_of = datetime.fromisoformat(str(messages[-1]["sent_at"]))
        except (ValueError, TypeError):
            as_of = None
    batch_no = (adverse.get("detail") or {}).get("产品批次号")
    return compliance.build_compliance_card(
        adverse, batch_count=_batch_count(batch_no), as_of=as_of)


def format_dialogue(messages, upto_seq=None) -> str:
    lines = []
    for m in messages:
        if upto_seq is not None and m["seq"] > upto_seq:
            break
        tag = "买家" if m["role"] == "买家" else "客服"
        text = m["text"] or ""
        if m["content_type"] == "图片":
            text = f"[图片] {m['image_path'] or ''}"
        lines.append(f"{m['seq']}. [{tag}] {text}")
    return "\n".join(lines)


def _visible_messages(session_id: str, upto_seq: int | None):
    messages = trajectory.get_messages(session_id)
    if upto_seq is not None:
        messages = [m for m in messages if m["seq"] <= upto_seq]
    return messages


def _local_bundle(traj: dict, messages: list) -> dict:
    """0-token 本地层：情绪曲线 + 规则场景 + 行动辅助 + 合规卡（fast 与 full 共用）。"""
    local = sentiment.analyze_messages(messages)
    scene_pred = scene.classify_rule(scene.buyer_text_of(messages))
    risk_name = RISK_NAMES[traj["risk_level"]]
    return {
        "local": local,
        "scene": scene_pred,
        "risk_name": risk_name,
        "ticket_prefill": actions.build_ticket_prefill(
            traj["session"]["session_id"], scene_pred["minor"], traj),
        "escalation": actions.build_escalation(risk_name, traj["risk_signals"]),
        "compliance": _compliance_for(traj, messages),
        "promises": promises.build_promise_ledger(
            messages,
            session_id=traj["session"]["session_id"],
            buyer_nick=traj.get("buyer_nick") or ""),
        "forecast": emotion_forecast.build_forecast(
            local["curve"],
            risk_signals=traj["risk_signals"],
            scene_minor=scene_pred["minor"],
            has_adverse_ticket=any(
                t.get("ticket_type") == "不良反应"
                for t in (traj.get("current_tickets", [])
                          + traj.get("buyer_overview", {}).get("tickets", [])))),
    }


def analyze_fast(session_id: str, upto_seq: int | None = None) -> dict:
    """本地层快速分析（0 LLM token，毫秒级）：供前端"先出结果"渲染。

    返回结构与 analyze_session 对齐，pending_llm=True 表示共情回复等
    LLM 产出尚未就绪（前端随后用 /analyze 补齐）。
    """
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        return traj
    messages = _visible_messages(session_id, upto_seq)
    b = _local_bundle(traj, messages)
    local = b["local"]
    return {
        "session_id": session_id,
        "pending_llm": True,
        "analysis": {
            "emotion": local["emotion"],
            "score": local["score"],
            "trend": local["trend"],
            "emotion_curve": local["curve"],
            "scene": {"major": b["scene"]["major"], "minor": b["scene"]["minor"],
                      "method": b["scene"].get("method", "rule"),
                      "confidence": b["scene"].get("confidence")},
        },
        "risk": {
            "final": b["risk_name"],
            "rule_signals": traj["risk_signals"],
            "llm_reasons": [],
        },
        "action_assist": {
            "ticket_prefill": b["ticket_prefill"],
            "escalation": b["escalation"],
            "compliance": b["compliance"],
            "promises": b["promises"],
        },
        "local_layer": {
            "scored_messages": len(local["points"]),
            "latency_ms": local["latency_ms"],
            "tokens": 0,
            "scene_method": "rule(0-token)",
            "rag_sources": [],
        },
        "forecast": b["forecast"],
        "trajectory_compact": trajectory.compact_context(traj, messages),
        "usage": dict(usage_stats),
    }


def _apply_decision_emotion(session_id, upto_seq, llm_out,
                            local_emotion="", mock=False):
    """把决策模型的"当前轮情绪"写进 llm_out，不覆盖会话级 emotion。

    边界划分（这是本函数存在的全部理由，改前先读）：
      emotion          会话级，来自 qwen 主档——它看全会话，判"焦虑/不满"合理
      emotion_current  当前轮，来自决策模型——Piccolo 单 token 读出，实测 78%
      emotion_curve    逐句曲线，0-token 本地层——给趋势，不给结论

    为什么不让决策模型覆盖 emotion：它只看最后一条买家消息。官方语料里多数
    会话最后一句已缓和（"好的""等钱到账就行"），于是它会把一路愤怒的客诉判成
    中性——实测 S00015/S00364 都是这么错的。那不是模型不准，是输入选错了：
    "当前轮"和"会话级"本来就是两个问题。

    三条保证：
      1. DECISION_PROVIDER 未启用时完全不调用模型，行为与接入前一致
      2. 模型给出结论时只写 emotion_current 及来源，绝不碰 emotion
      3. 模型弃权/失败/不可用时静默不加字段，绝不冒充模型判断
    """
    if os.getenv("DECISION_PROVIDER", "rule").strip().lower() == "rule":
        return llm_out
    try:
        # 必须是 .. （app.decision），不是 . ——pipeline 在 app.agent 下，
        # 单点会解析成 app.agent.decision 并抛 ImportError，然后被下面的
        # except 静默吞掉，接入永远不生效且看不出原因。
        from .. import decision as _decision
        dec = _decision.emotion_only(session_id, upto_seq=upto_seq)
    except Exception:
        return llm_out
    if not dec:
        return llm_out
    zh = dec.get("emotion_zh")
    if not zh:
        return llm_out
    if dec.get("abstain"):
        llm_out["emotion_current_source"] = "decision-model-abstain"
        return llm_out
    # 只写当前轮，不动会话级 emotion
    llm_out["emotion_current"] = zh
    llm_out["emotion_current_source"] = "decision-model"
    llm_out["emotion_current_confidence"] = dec.get("score")
    if not mock:
        llm_out["emotion_local"] = local_emotion   # 留底，便于 A/B
    return llm_out


def analyze_session(session_id: str, upto_seq: int | None = None) -> dict:
    """完整分析：本地层 + LLM 精修（场景复判/RAG/共情回复/护栏）。"""
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        return traj
    messages = _visible_messages(session_id, upto_seq)
    b = _local_bundle(traj, messages)
    local = b["local"]

    # 场景轻档复判（有 Key 时 qwen-turbo，可推翻规则基线；mock 时即规则结果）
    scene_pred = scene.classify(messages)

    compact = trajectory.compact_context(traj, messages)
    dialogue = format_dialogue(messages)
    local_summary = (f"逐句情绪分={local['curve']}，初判情绪={local['emotion']}"
                     f"（{local['score']}，趋势{local['trend']}）")
    scene_hint = f"{scene_pred['major']}/{scene_pred['minor']}（{scene_pred['method']}）"

    # RAG 知识检索（0 LLM token，混合检索：向量 + 关键词）
    buyer_texts = [m["text"] for m in messages if m["role"] == "买家" and m["text"]]
    rag_query = f"{scene_pred['major']} {scene_pred['minor']} {' '.join(buyer_texts[-3:])}"
    if config.RAG_DISABLED:  # A/B 评测的无 RAG 条件：完全不注入知识库
        rag_results, rag_covered, rag_context = [], False, ""
    else:
        rag_results = rag.retrieve(rag_query, top_k=3, scene_hint=scene_pred["minor"])
        # 阈值降级：检索不到足够相关的知识时，明确告知 LLM"未覆盖"，
        # 防止拿泛化 SOP 硬套、编造具体政策数字。
        # mock 模式用关键词检索（分数量级不同），有结果即视为覆盖。
        covered_threshold = 0.0 if config.LLM_MOCK else 0.30
        rag_covered = bool(rag_results) and rag_results[0]["score"] >= covered_threshold
        if rag_covered:
            rag_context = rag.format_context(rag_results, max_chars=1200)
        else:
            rag_context = ("【知识库未覆盖】本次检索未命中与本场景直接相关的知识条目。"
                           "禁止给出具体时效/金额/政策数字，使用通用表述（如“尽快”“第一时间”）。")

    # 本店偏好规则（来自客服历史编辑，0 token 检索）
    learning_context = learning.build_learning_context(
        scene_pred["minor"], local["emotion"], limit=3)

    # 案例记忆（已验证处置经验，0 token 检索；无案例时返回空）
    memory_context = memory.build_memory_context(
        scene_pred["minor"], buyer_texts[-1] if buyer_texts else "", limit=3)

    llm_out = chat_json(
        prompts.ANALYZE_SYSTEM,
        prompts.build_analyze_user(compact, dialogue, local_summary, scene_hint,
                                   rag_context, learning_context, memory_context),
        tier="main",
    )
    if not isinstance(llm_out, dict):
        llm_out = {}

    # mock/降级模式：情绪结论直接用本地层（比 llm.py 里的关键词 mock 可信）
    if use_mock():
        llm_out["emotion"] = local["emotion"]
        llm_out["score"] = local["score"]
        llm_out["trend"] = local["trend"]

    # 决策模型情绪结论覆盖本地层（见 _apply_decision_emotion 的说明）
    _apply_decision_emotion(session_id, upto_seq, llm_out,
                            local_emotion=local["emotion"],
                            mock=use_mock())

    # 本地层结果并入输出：曲线来自 0-token 层（LLM 不再输出曲线）
    llm_out["emotion_curve"] = local["curve"]
    llm_out["scene"] = {"major": scene_pred["major"], "minor": scene_pred["minor"],
                        "method": scene_pred.get("method", "rule"),
                        "confidence": scene_pred.get("confidence")}

    # 回复合规护栏（0 token）：医疗宣称/绝对化承诺/虚构单号 → 拦截改写
    # 覆盖全部展示给客服的 LLM 文案（回复/摘要/核心诉求/策略）
    known = _known_ids(traj)
    for field in ("summary", "core_issue", "strategy"):
        v = llm_out.get(field)
        if isinstance(v, str) and v:
            check = guardrail.check_reply(v, known)
            if not check["passed"]:
                llm_out[field] = guardrail.rewrite(v, check["hits"])
    replies = [r for r in (llm_out.get("replies") or []) if isinstance(r, dict)]
    llm_out["replies"] = replies
    for r in replies:
        text = r.get("text") or ""
        check = guardrail.check_reply(text, known)
        if not check["passed"]:
            r["text"] = guardrail.rewrite(text, check["hits"])
        r["compliance"] = {"checked": True, "rewritten": not check["passed"],
                           "hits": [h["type"] for h in check["hits"]]}
        # 接地检查（0 token）：依据 = 轨迹摘要 + 对话原文 + 轨迹事实语料（日期/金额/单号）
        # + 完整检索文本（而非截断后的 prompt 上下文），避免误判
        grounding_sources = ([compact, dialogue,
                              trajectory.grounding_facts(traj, messages)]
                             + [x["text"] for x in rag_results])
        r["grounding"] = guardrail.check_grounding(r["text"], grounding_sources)

    emotion = llm_out.get("emotion", "中性")
    llm_out.setdefault("strategy", prompts.EMOTION_STRATEGIES.get(emotion, ""))

    # 合并规则层与 LLM 层风险：取更高者
    rule_rank = traj["risk_level"]  # 0-3
    llm_rank = RISK_ORDER.get(llm_out.get("risk", "low"), 0)
    final_rank = max(rule_rank, llm_rank)
    final_risk = RISK_NAMES[final_rank]

    # 行动辅助层（0 token，纯规则）：工单预填 + 升级路径（随 LLM 风险重算升级档）
    escalation = actions.build_escalation(final_risk, traj["risk_signals"])

    return {
        "session_id": session_id,
        "pending_llm": False,
        "analysis": llm_out,
        "risk": {
            "final": final_risk,
            "rule_signals": traj["risk_signals"],
            "llm_reasons": llm_out.get("reasons", []),
        },
        "action_assist": {
            "ticket_prefill": b["ticket_prefill"],
            "escalation": escalation,
            "compliance": b["compliance"],
            "promises": b["promises"],
        },
        "local_layer": {  # 0-token 层统计（成本优化叙事，前端可展示）
            "scored_messages": len(local["points"]),
            "latency_ms": local["latency_ms"],
            "tokens": 0,
            "scene_method": scene_pred["method"],
            "rag_covered": rag_covered,
            "rag_sources": [{"source": r["source"], "score": round(r["score"], 3)} for r in rag_results],
        },
        "forecast": b["forecast"],
        "trajectory_compact": compact,
        "usage": dict(usage_stats),
    }
