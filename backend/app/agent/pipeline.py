"""Agent 分析管线：轨迹还原 → 三层情绪检测 + 场景识别 → RAG知识检索 → 情绪自适应回复。

工作流（对应技术方案 §三，分级路由见 §六）：
  接入会话 → 轨迹还原(0 token,规则)
          → 逐句情绪打分(0 token, sentiment.py 词典+轻量模型)
          → 场景分类(qwen-turbo 轻调用 / mock 时规则基线)
          → RAG 知识检索(0 LLM token, embedding 检索)
          → 会话级综合(qwen-plus 单次 JSON：情绪终判/风险/回复建议/SOP步骤)
          → 合并规则风险信号 → 输出插件所需全部数据
Token 优化：情绪曲线不进 LLM 输出；轨迹压缩 ~200 token；场景走 turbo；RAG 0 token。
"""
from datetime import datetime

from .. import actions, compliance, config, db, guardrail, rag, scene, sentiment, trajectory
from ..llm import chat_json, usage_stats, use_mock
from . import prompts

RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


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


def analyze_session(session_id: str, upto_seq: int | None = None) -> dict:
    """完整分析一个会话（可指定只看前 upto_seq 条，用于回放模式逐步分析）。"""
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        return traj
    messages = trajectory.get_messages(session_id)
    if upto_seq is not None:
        messages = [m for m in messages if m["seq"] <= upto_seq]

    # 0-token 本地层：逐句情绪曲线 + 场景（mock 时规则 / 有 Key 时 qwen-turbo）
    local = sentiment.analyze_messages(messages)
    scene_pred = scene.classify(messages)

    compact = trajectory.compact_context(traj, messages)
    dialogue = format_dialogue(messages)
    local_summary = (f"逐句情绪分={local['curve']}，初判情绪={local['emotion']}"
                     f"（{local['score']}，趋势{local['trend']}）")
    scene_hint = f"{scene_pred['major']}/{scene_pred['minor']}（{scene_pred['method']}）"

    # RAG 知识检索（0 LLM token，embedding 检索）
    buyer_texts = [m["text"] for m in messages if m["role"] == "买家" and m["text"]]
    rag_query = f"{scene_pred['major']} {scene_pred['minor']} {' '.join(buyer_texts[-3:])}"
    rag_results = rag.retrieve(rag_query, top_k=3, scene_hint=scene_pred["minor"])
    rag_context = rag.format_context(rag_results, max_chars=1200)

    llm_out = chat_json(
        prompts.ANALYZE_SYSTEM,
        prompts.build_analyze_user(compact, dialogue, local_summary, scene_hint, rag_context),
        tier="main",
    )
    if not isinstance(llm_out, dict):
        llm_out = {}

    # mock/降级模式：情绪结论直接用本地层（比 llm.py 里的关键词 mock 可信）
    if use_mock():
        llm_out["emotion"] = local["emotion"]
        llm_out["score"] = local["score"]
        llm_out["trend"] = local["trend"]

    # 本地层结果并入输出：曲线来自 0-token 层（LLM 不再输出曲线）
    llm_out["emotion_curve"] = local["curve"]
    llm_out["scene"] = {"major": scene_pred["major"], "minor": scene_pred["minor"]}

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

    emotion = llm_out.get("emotion", "中性")
    llm_out.setdefault("strategy", prompts.EMOTION_STRATEGIES.get(emotion, ""))

    # 合并规则层与 LLM 层风险：取更高者
    rule_rank = traj["risk_level"]  # 0-3
    llm_rank = RISK_ORDER.get(llm_out.get("risk", "low"), 0)
    final_rank = max(rule_rank, llm_rank)
    final_risk = ["low", "medium", "high", "critical"][final_rank]

    # 行动辅助层（0 token，纯规则）：工单预填 + 升级路径
    ticket_prefill = actions.build_ticket_prefill(
        session_id, scene_pred["minor"], traj)
    escalation = actions.build_escalation(final_risk, traj["risk_signals"])

    return {
        "session_id": session_id,
        "analysis": llm_out,
        "risk": {
            "final": final_risk,
            "rule_signals": traj["risk_signals"],
            "llm_reasons": llm_out.get("reasons", []),
        },
        "action_assist": {
            "ticket_prefill": ticket_prefill,
            "escalation": escalation,
            "compliance": _compliance_for(traj, messages),
        },
        "local_layer": {  # 0-token 层统计（成本优化叙事，前端可展示）
            "scored_messages": len(local["points"]),
            "latency_ms": local["latency_ms"],
            "tokens": 0,
            "scene_method": scene_pred["method"],
            "rag_sources": [{"source": r["source"], "score": round(r["score"], 3)} for r in rag_results],
        },
        "trajectory_compact": compact,
        "usage": dict(usage_stats),
    }
