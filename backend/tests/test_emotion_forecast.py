"""情绪时光机测试：轨迹指标 / 升级风险分解 / 外推与反事实（纯计算，不触 API）。"""
from app.emotion_forecast import (build_forecast, escalation_risk, forecast_curve,
                                  trajectory_metrics)


def test_metrics_detect_declining_trend():
    m = trajectory_metrics([0.8, 0.7, 0.5, 0.3, 0.2])
    assert m["slope"] < 0
    assert m["volatility"] > 0
    assert m["baseline"] > m["centroid"]        # 基线高于质心 → 情绪在走低
    assert m["trend"] == "下降"


def test_metrics_detect_recovering_trend():
    m = trajectory_metrics([0.2, 0.35, 0.5, 0.7])
    assert m["slope"] > 0
    assert m["trend"] == "上升"


def test_risk_high_for_deep_negative_with_signals():
    r = escalation_risk([0.6, 0.4, 0.25, 0.15], risk_signals=[{"name": "舆情威胁信号"}],
                        scene_minor="过敏就医")
    assert r["score"] >= 45
    assert r["level"] in ("中", "高")
    names = [f["name"] for f in r["factors"]]
    assert any("情绪" in n for n in names)
    assert any("风险信号" in n for n in names)


def test_risk_low_for_stable_positive():
    r = escalation_risk([0.6, 0.62, 0.65, 0.7], risk_signals=[], scene_minor="物流查询")
    assert r["score"] < 45
    assert r["level"] == "低"


def test_risk_score_bounded():
    r = escalation_risk([0.02, 0.02, 0.02], risk_signals=[{"name": "a"}, {"name": "b"}, {"name": "c"}],
                        scene_minor="过敏就医", has_adverse_ticket=True)
    assert 0 <= r["score"] <= 100


def test_forecast_damps_and_stays_in_range():
    fc = forecast_curve([0.6, 0.4, 0.2], k=3)
    assert len(fc) == 3
    assert all(0.02 <= v <= 0.98 for v in fc)
    # 阻尼：预测步幅递减（下降趋势下后一个预测不低于前一个）
    assert fc[1] >= fc[0] >= fc[-1]


def test_build_forecast_outputs_counterfactual_and_boundary():
    out = build_forecast([0.7, 0.5, 0.3, 0.15], risk_signals=[{"name": "舆情威胁信号"}],
                         scene_minor="过敏就医")
    assert out["risk"]["score"] >= 45
    assert len(out["forecast"]) >= 2
    assert "估算" in out["counterfactual"]["note"]      # 反事实必须标注为估算
    assert out["note"]                                  # 边界声明
