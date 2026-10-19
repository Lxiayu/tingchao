"""回复彩排室测试：买家 persona 构建与多候选预演汇总（不触真实 API）。"""
from app.rehearsal import build_persona, summarize_rehearsal


def _msgs():
    return [
        {"seq": 1, "role": "买家", "text": "用了你们面膜脸过敏，我人现在在医院！", "sent_at": "2026-05-05 16:33:00"},
        {"seq": 2, "role": "客服", "text": "非常抱歉，请先遵医嘱治疗。", "sent_at": "2026-05-05 16:36:00"},
        {"seq": 3, "role": "买家", "text": "资料给你，咋赔偿说个方案，不行我就走12315", "sent_at": "2026-05-05 16:37:00"},
    ]


def test_persona_contains_emotion_scene_and_history():
    p = build_persona(_msgs(), scene="不良反应/过敏就医", emotion="焦虑",
                      score=0.32, risk_signals=[{"name": "舆情威胁信号"}])
    assert "焦虑" in p
    assert "过敏就医" in p
    assert "12315" in p or "医院" in p          # 历史关键事实进入 persona
    assert "舆情威胁信号" in p


def test_persona_declares_simulation_boundary():
    """必须声明这是模拟、只做相对比较（对齐 RealUserSim 偏差研究）。"""
    p = build_persona(_msgs(), scene="不良反应/过敏就医", emotion="焦虑", score=0.32)
    assert "模拟" in p or "扮演" in p


def _sample(emotion_after, score, esc_prob):
    return {"emotion_after": emotion_after, "emotion_score": score,
            "escalation_prob": esc_prob, "concern": "怕没人负责", "would_escalate": esc_prob > 0.5}


def test_summarize_aggregates_and_ranks_candidates():
    candidates = ["共情安抚版", "方案直达版", "简洁版"]
    raw = {
        0: [_sample("满意", 0.72, 0.1), _sample("满意", 0.7, 0.12)],
        1: [_sample("不满", 0.4, 0.55), _sample("不满", 0.42, 0.5)],
        2: [_sample("焦虑", 0.35, 0.7), _sample("焦虑", 0.33, 0.72)],
    }
    out = summarize_rehearsal(candidates, raw)
    assert out["recommended_index"] == 0          # 升级概率最低、情绪分最高
    items = out["items"]
    assert items[0]["escalation_prob"] < items[1]["escalation_prob"]
    assert all(i["emotion_after"] for i in items)
    assert out["recommendation_reason"]


def test_summarize_handles_missing_samples():
    out = summarize_rehearsal(["A", "B"], {0: [], 1: [_sample("满意", 0.7, 0.1)]})
    items = {i["index"]: i for i in out["items"]}
    assert items[0]["samples"] == 0
    assert items[0]["escalation_prob"] is None    # 无样本不猜测
    assert out["recommended_index"] == 1
