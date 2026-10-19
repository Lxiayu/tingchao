"""情绪时光机：情绪轨迹外推 + 升级风险分解 + 反事实介入估算。

学术对标（简化落地版）：
- Detecting Emotional Dynamic Trajectories（arXiv 2511.09003）：BEL 基线情绪水平 / ETV 轨迹波动率 / ECP 情绪质心
- EmoTwiCS "An Emotional Journey"（2023）：客服对话情绪轨迹可建模，增益"small but measurable"
- LLM-MC-Affect（arXiv 2601.03645）：情绪连续分布与不确定性

诚实边界（写进输出）：轨迹建模的预测增益有限，本模块用于**相对比较与提前提示**，
风险分是规则加权估算（非训练模型输出），不作为对外结论。
"""
from . import config  # noqa: F401  (保持与其它模块一致的导入风格)

NOTE = ("风险分为规则加权估算（情绪低位/走低/波动/风险信号/场景权重），"
        "用于提前提示与相对比较，不作为对外结论；预测增益有限，请结合人工判断")

# 高风险场景（与合规/风控口径一致）
HIGH_RISK_SCENES = ("过敏就医", "泛红刺痒", "闷痘爆痘", "仅退款疑似异常", "质疑正品退货")


def _mean(vals):
    vals = [float(v) for v in vals]
    return sum(vals) / len(vals) if vals else 0.0


def trajectory_metrics(curve: list) -> dict:
    """轨迹指标：斜率（每轮变化）/ 波动率 / 基线 BEL / 质心 ECP / 趋势标签。"""
    c = [float(v) for v in (curve or [])]
    if not c:
        return {"slope": 0.0, "volatility": 0.0, "baseline": 0.5,
                "centroid": 0.5, "trend": "平稳"}

    window = c[-4:] if len(c) >= 4 else c
    if len(window) >= 2:
        xs = list(range(len(window)))
        mx, my = _mean(xs), _mean(window)
        denom = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, window)) / denom if denom else 0.0
    else:
        slope = 0.0

    volatility = _mean([abs(c[i] - c[i - 1]) for i in range(1, len(c))]) if len(c) >= 2 else 0.0
    half = max(1, len(c) // 2)
    baseline = _mean(c[:half])
    centroid = _mean(c)
    trend = "上升" if slope > 0.05 else "下降" if slope < -0.05 else "平稳"
    return {"slope": round(slope, 4), "volatility": round(volatility, 4),
            "baseline": round(baseline, 3), "centroid": round(centroid, 3), "trend": trend}


def escalation_risk(curve: list, risk_signals=None, scene_minor: str = "",
                    has_adverse_ticket: bool = False) -> dict:
    """升级风险分（0-100，可解释分解）：情绪低位 35 + 走低 20 + 波动 15 + 信号 20 + 场景/工单 20。"""
    c = [float(v) for v in (curve or [])]
    m = trajectory_metrics(c)
    last = c[-1] if c else 0.5
    factors = []

    s_emotion = (1 - last) * 35
    if s_emotion > 5:
        factors.append({"name": "情绪低位", "weight": round(s_emotion, 1),
                        "evidence": f"最新情绪分 {last}"})

    drop = abs(min(m["slope"], 0.0))
    s_trend = min(drop, 1.0) * 20
    if s_trend > 3:
        factors.append({"name": "情绪走低", "weight": round(s_trend, 1),
                        "evidence": f"每轮约下降 {drop:.2f}"})

    s_vol = min(m["volatility"] * 2, 1.0) * 15
    if s_vol > 3:
        factors.append({"name": "情绪波动大", "weight": round(s_vol, 1),
                        "evidence": f"波动率 {m['volatility']}"})

    signals = [s.get("name") for s in (risk_signals or []) if isinstance(s, dict)]
    s_sig = min(len(signals), 3) / 3 * 20
    if s_sig > 0:
        factors.append({"name": "风险信号", "weight": round(s_sig, 1),
                        "evidence": "、".join(signals[:3])})

    s_scene = 10 if scene_minor in HIGH_RISK_SCENES else 0
    if s_scene:
        factors.append({"name": "高风险场景", "weight": s_scene, "evidence": scene_minor})

    s_ticket = 10 if has_adverse_ticket else 0
    if s_ticket:
        factors.append({"name": "不良反应工单", "weight": s_ticket, "evidence": "该买家存在不良反应工单"})

    score = round(min(100.0, s_emotion + s_trend + s_vol + s_sig + s_scene + s_ticket))
    level = "高" if score >= 70 else "中" if score >= 45 else "低"
    return {"score": score, "level": level,
            "factors": sorted(factors, key=lambda f: -f["weight"]), "metrics": m}


def forecast_curve(curve: list, k: int = 2) -> list:
    """线性外推 + 阻尼（步幅每轮 ×0.6），结果截断在 [0.02, 0.98]。"""
    c = [float(v) for v in (curve or [])]
    if not c:
        return []
    step = trajectory_metrics(c)["slope"]
    last = c[-1]
    out = []
    for _ in range(max(0, k)):
        last = max(0.02, min(0.98, last + step))
        out.append(round(last, 3))
        step *= 0.6
    return out


def counterfactual(curve: list, risk: dict) -> dict:
    """反事实介入估算：若在情绪拐点提前介入，风险分可降至多少（规则估算）。"""
    c = [float(v) for v in (curve or [])]
    drop_idx = next((i for i in range(1, len(c)) if c[i] - c[i - 1] < -0.15), None)
    if drop_idx is None or risk.get("score", 0) < 45:
        return {"applicable": False,
                "note": "轨迹未出现明显拐点或风险分不高，无需介入估算（估算口径）"}
    est = max(5, int(risk["score"]) - 20)
    return {
        "applicable": True,
        "drop_turn": drop_idx + 1,
        "estimated_score_if_early": est,
        "note": (f"若在第 {drop_idx + 1} 条消息（情绪急降处）后提前介入，"
                 f"按规则估算风险分可由 {risk['score']} 降至约 {est}（估算，非实测）"),
    }


def build_forecast(curve: list, risk_signals=None, scene_minor: str = "",
                   has_adverse_ticket: bool = False) -> dict:
    """汇总输出：指标 + 风险分解 + 外推曲线 + 反事实估算 + 边界声明。"""
    c = [float(v) for v in (curve or [])]
    risk = escalation_risk(c, risk_signals=risk_signals, scene_minor=scene_minor,
                           has_adverse_ticket=has_adverse_ticket)
    return {
        "metrics": risk["metrics"],
        "risk": {"score": risk["score"], "level": risk["level"], "factors": risk["factors"]},
        "forecast": forecast_curve(c, k=2),
        "counterfactual": counterfactual(c, risk),
        "note": NOTE,
    }
