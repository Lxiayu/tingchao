"""回复彩排室：候选回复发出前的买家反应预演（反事实模拟）。

学术对标：EGS（arXiv 2311.00687 生成-模拟-选择）、HumanLM（ICML 2026 状态对齐优于表层模仿）、
ConvApparel（EACL 2026 反事实验证）、MultiESC（前瞻式策略规划）。

边界声明（保留在 persona 与输出中）：LLM 用户模拟器存在系统性偏差
（RealUserSim arXiv 2605.20204：模拟买家"从不离开"、过度奖励推销类话术），
因此本模块只用于**候选回复之间的相对比较**，不作为绝对预测或对外结论。

用途：客服在"共情安抚型/方案直达型/简洁高效型"三档之间选择时，
先看各档在模拟买家身上预演出的情绪走向与升级概率，再决定发送哪一档。
"""
import json

from .llm import chat_json, use_mock

REHEARSAL_SYSTEM = """你是一位正在与美妆电商客服沟通的买家。你将看到【买家画像】和客服的一条【候选回复】。
请完全按画像设定（性格、当前情绪、历史遭遇、在意点）做出真实反应，只输出 JSON：
{"reply": "你作为买家会说的下一句话（40 字内，符合你的性格与情绪）",
 "emotion_after": "愤怒|焦虑|不满|困惑|满意|中性",
 "emotion_score": 0 到 1（读完这条回复后的情绪分，越低越负面）,
 "escalation_prob": 0 到 1（你会升级投诉/给差评/走平台维权的概率）,
 "concern": "你最在意/最不放心的一点（15 字内）",
 "would_escalate": true/false}

要求：按画像自然反应，不刻意配合客服，也不刻意刁难；情绪变化要有依据。"""

EMOTIONS = ("愤怒", "焦虑", "不满", "困惑", "满意", "中性")

BOUNDARY = "（以上为模拟设定，仅用于候选回复之间的相对比较，不代表真实买家必然反应）"


def build_persona(messages, scene: str = "", emotion: str = "", score: float = 0.5,
                  risk_signals=None) -> str:
    """从会话轨迹与当前状态生成买家画像卡。"""
    buyer_msgs = [m["text"] for m in messages
                  if m.get("role") == "买家" and m.get("text")][-3:]
    lines = [
        "【买家画像】",
        f"当前情绪：{emotion or '未知'}（情绪分 {score}）",
        f"咨询场景：{scene or '未识别'}",
    ]
    if buyer_msgs:
        lines.append("近期原话：" + " / ".join(t[:30] for t in buyer_msgs))
    signals = [s.get("name") for s in (risk_signals or []) if isinstance(s, dict)]
    if signals:
        lines.append("已触发风险信号：" + "、".join(signals))
    lines.append("性格设定：在意被认真对待，讨厌被敷衍和踢皮球；如果问题被一次性解决会愿意配合。")
    lines.append(BOUNDARY)
    return "\n".join(lines)


def rehearse(candidates: list, persona: str, n_samples: int = 2) -> dict:
    """对每条候选回复采样 n_samples 次买家反应；返回 {index: [sample, ...]}。"""
    raw: dict[int, list] = {}
    if use_mock():
        return {i: [] for i in range(len(candidates))}
    for i, text in enumerate(candidates):
        samples = []
        for _ in range(n_samples):
            out = chat_json(
                REHEARSAL_SYSTEM,
                f"{persona}\n\n【候选回复】\n{text}",
                tier="light", temperature=0.7, max_tokens=220,
            )
            if not isinstance(out, dict) or out.get("_parse_error"):
                continue
            emo = out.get("emotion_after")
            samples.append({
                "reply": str(out.get("reply") or ""),
                "emotion_after": emo if emo in EMOTIONS else "中性",
                "emotion_score": _clamp(out.get("emotion_score")),
                "escalation_prob": _clamp(out.get("escalation_prob")),
                "concern": str(out.get("concern") or ""),
                "would_escalate": bool(out.get("would_escalate")),
            })
        raw[i] = samples
    return raw


def _clamp(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, f))


def _mean(vals):
    vals = [v for v in vals if isinstance(v, (int, float))]
    return round(sum(vals) / len(vals), 3) if vals else None


def _majority(vals):
    vals = [v for v in vals if v]
    if not vals:
        return None
    return max(set(vals), key=vals.count)


def summarize_rehearsal(candidates: list, raw: dict) -> dict:
    """汇总多候选预演结果并给出相对推荐（仅候选间比较，不作绝对预测）。"""
    items = []
    for i, text in enumerate(candidates):
        samples = raw.get(i) or []
        items.append({
            "index": i,
            "text": text,
            "samples": len(samples),
            "emotion_after": _majority([s["emotion_after"] for s in samples]),
            "emotion_score": _mean([s["emotion_score"] for s in samples]),
            "escalation_prob": _mean([s["escalation_prob"] for s in samples]),
            "concern": _majority([s["concern"] for s in samples]),
            "would_escalate_rate": (round(sum(1 for s in samples if s["would_escalate"]) / len(samples), 2)
                                    if samples else None),
            "sample_replies": [s.get("reply") for s in samples if s.get("reply")],
        })

    scored = [i for i in items if i["samples"] > 0 and i["escalation_prob"] is not None]
    recommended_index, reason = None, "无有效预演样本（LLM 不可用或输出异常）"
    if scored:
        ranked = sorted(scored, key=lambda x: (x["escalation_prob"],
                                              -(x["emotion_score"] or 0)))
        best = ranked[0]
        recommended_index = best["index"]
        reason = (f"推荐第 {best['index'] + 1} 版：预演升级概率最低（{best['escalation_prob']:.0%}）"
                  f"、情绪分最高（{best['emotion_score']:.2f}）")
        worst = ranked[-1]
        if worst["index"] != best["index"] and worst["escalation_prob"] is not None:
            reason += (f"；第 {worst['index'] + 1} 版预演升级概率达 {worst['escalation_prob']:.0%}，"
                       "不建议直接发送")

    return {
        "items": items,
        "recommended_index": recommended_index,
        "recommendation_reason": reason,
        "note": "预演为买家 persona 的相对比较（模拟器存在已知偏差），供客服参考，不替代人工判断",
    }
