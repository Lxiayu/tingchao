"""智能客服（机器人前置）→ 人工客服 交接简报。

业务背景：消费者第一触点常是智能客服；转人工的瞬间，人工客服需要立刻知道
"买家是谁、现在什么情绪、之前发生了什么、有什么风险、第一句该说什么"。

实现：把机器人对话直接接入已有的 0-token 本地层（情绪/场景/风险/承诺/合规），
生成结构化交接简报与建议开场白——LLM 不可用时同样可产出（模板开场）。
"""
import re

from . import emotion_forecast, promises, scene, sentiment
from .llm import chat, use_mock

BOT_SYSTEM = """你是美妆电商旗舰店的智能客服（前置接待）。规则：
- 用 1-2 句简短友好的话回复，不超过 60 字
- 只做信息确认与安抚，不承诺具体金额/时效/赔付，不给医疗建议
- 买家表达不满、投诉、身体不适或要求赔偿时，明确告知"马上为您转接人工客服\""""

# 立即转人工触发词（关键词层，0 token）
HANDOFF_KEYWORDS = [
    ("维权升级", r"12315|3·15|工商|消协|律师|起诉|曝光|投诉"),
    ("不良反应", r"过敏|红肿|刺痒|烂脸|就医|医院|皮疹|闷痘"),
    ("风控质疑", r"假货|诈骗|欺诈|骗子|骗钱"),
    ("情绪激烈", r"太过分|忍不了|气死|疯了|废物|什么态度"),
]

MOCK_BOT_REPLY = "非常抱歉给您带来困扰，您的需求我们很重视，马上为您转接人工客服跟进处理。"


def detect_handoff(text: str, risk_score: int = 0) -> dict:
    """关键词 + 风险分判定是否应立即转人工。"""
    hits = [name for name, pat in HANDOFF_KEYWORDS
            if re.search(pat, text or "")]
    should = bool(hits) or risk_score >= 70
    if hits:
        reason = "命中关键词：" + "、".join(hits)
    elif risk_score >= 70:
        reason = "升级风险分达到阈值（≥70）"
    else:
        reason = ""
    return {"should": should, "hits": hits, "reason": reason}


def bot_reply(history: list) -> str:
    """机器人前置回复（轻档模型；mock 模式用安抚模板兜底）。"""
    if use_mock():
        return MOCK_BOT_REPLY
    lines = [f"{'买家' if m.get('role') == '买家' else '机器人'}：{m.get('text') or ''}"
             for m in history[-6:]]
    return chat(BOT_SYSTEM, "\n".join(lines), tier="light", max_tokens=120).strip() \
        or MOCK_BOT_REPLY


def _buyer_hits(history: list) -> list:
    """买家消息命中的风险模式（0 token）。"""
    hits = []
    for m in history:
        if m.get("role") == "买家" and m.get("text"):
            hits.extend(sentiment.risk_hits(m["text"]))
    return sorted(set(hits))


def _opening(emotion: str, scene_pred: dict, hits: list) -> str:
    scene_txt = f"{scene_pred['major']}/{scene_pred['minor']}"
    if "不良反应" in hits:
        return (f"（{scene_txt}·{emotion}）您好，我是人工客服专员，已看到您反馈的皮肤不适情况。"
                "请您先遵医嘱治疗，我们这边已同步登记并优先处理，请问现在方便说一下具体情况吗？")
    if "维权升级" in hits:
        return (f"（{scene_txt}·{emotion}）您好，我是人工客服专员，您反馈的情况我已完整了解，"
                "接下来由我直接负责到底，不会让您再重复描述。我们先确认最关键的一点，您看可以吗？")
    if emotion in ("愤怒", "焦虑", "不满"):
        return (f"（{scene_txt}·{emotion}）您好，我是人工客服专员，前面让您久等了。"
                "您的情况我已看完记录，接下来由我来为您处理。")
    return f"（{scene_txt}·{emotion}）您好，我是人工客服专员，已了解您的问题，我来为您处理。"


def build_handoff(history: list, session_id: str = "") -> dict:
    """生成交接简报：情绪轨迹/场景/风险/承诺/建议开场/合规提示。"""
    buyer_msgs = [m for m in history if m.get("role") == "买家" and m.get("text")]
    local = sentiment.analyze_messages(history)               # 0-token：逐句曲线 + 当前情绪
    scene_pred = scene.classify_rule(scene.buyer_text_of(history))
    hits = _buyer_hits(history)
    signals = [{"name": h} for h in hits]

    adverse = any(h == "不良反应" for h in hits)
    forecast = emotion_forecast.build_forecast(
        local["curve"], risk_signals=signals, scene_minor=scene_pred["minor"],
        has_adverse_ticket=adverse)
    ledger = promises.build_promise_ledger(history)           # 机器人对话里的承诺也要留痕

    last_text = buyer_msgs[-1]["text"] if buyer_msgs else ""
    handoff_reason = detect_handoff(last_text, forecast["risk"]["score"])

    if adverse:
        compliance_hint = ("涉及不良反应：先提醒就医并归档留存；按《化妆品不良反应监测管理办法》"
                           "第二十三条/第二十四条登记字段并开始法定计时")
    elif "维权升级" in hits:
        compliance_hint = "涉及维权升级：建议同步主管，保留对话与工单记录备查"
    elif "风控质疑" in hits:
        compliance_hint = "涉及正品质疑：按正品鉴别流程核验，注意话术合规（不得绝对化承诺）"
    else:
        compliance_hint = ""

    return {
        "session_id": session_id,
        "buyer_turns": len(buyer_msgs),
        "emotion": local["emotion"],
        "emotion_score": local["score"],
        "emotion_curve": local["curve"],
        "trend": local["trend"],
        "scene": {"major": scene_pred["major"], "minor": scene_pred["minor"],
                  "method": "rule"},
        "risk": forecast["risk"],
        "forecast": forecast["forecast"],
        "risk_hits": hits,
        "promises": ledger,
        "suggested_opening": _opening(local["emotion"], scene_pred, hits),
        "compliance_hint": compliance_hint,
        "handoff_reason": handoff_reason,
        "note": "交接简报由 0-token 本地层生成，供人工客服开场参考；具体处置请按店内 SOP 与法规执行",
    }
