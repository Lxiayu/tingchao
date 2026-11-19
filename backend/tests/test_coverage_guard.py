"""覆盖率感知路由测试：场景在语料无覆盖时必须走澄清/云端。

背景（实测，不是推测）：用 20 条全新买家消息测决策模型，库外 8 条里有 6 条以
0.72-0.96 的高置信选中同一句通用模板"好的亲，马上为您查询"，abstain 阈值 0.35
完全失效。决赛换新数据集必然出现训练时没见过的场景，所以场景零覆盖时不能把
高置信当依据。
"""
import json

import pytest

from app import suggestions


@pytest.fixture()
def _ctx(monkeypatch, tmp_path):
    from app import sentiment, trajectory

    traj = {
        "session": {"session_id": "S1", "scene_major": "物流异常",
                    "scene_minor": "显示签收未收到", "platform": "taobao",
                    "reply_status": "pending"},
        "buyer_nick": "甲",
        "current_orders": [{"order_id": "O123", "tracking_no": "YT999",
                            "courier": "圆通", "product_name": "测试面霜50ml",
                            "paid_amount": 199.0,
                            "shipped_at": "2026-05-01 09:00:00"}],
        "current_tickets": [], "buyer_overview": {"orders": []}, "risk_level": 0,
    }
    messages = [
        {"seq": 1, "role": "买家", "text": "快递显示签收但我没收到",
         "sent_at": "2026-05-01 10:00:00"},
        {"seq": 2, "role": "客服", "text": "我帮您查一下",
         "sent_at": "2026-05-01 10:01:00"},
        {"seq": 3, "role": "买家", "text": "查到没，快点哈",
         "sent_at": "2026-05-01 10:02:00"},
    ]
    monkeypatch.setattr(trajectory, "build_trajectory", lambda sid: traj)
    monkeypatch.setattr(trajectory, "get_messages", lambda sid: messages)
    monkeypatch.setattr(trajectory, "grounding_facts",
                        lambda t, m=None: "圆通 YT999 199.0 测试面霜50ml")
    monkeypatch.setattr(sentiment, "analyze_messages",
                        lambda msgs, upto_seq=None: {
                            "emotion": "中性", "score": 0.6, "curve": [],
                            "points": [], "trend": "平稳"})
    return traj, messages


def _write_pool(monkeypatch, tmp_path, scene_minor):
    """只放一个模板，且它的 scene_minor 可控 —— 用来造出"有/无覆盖"两种情形。"""
    tpl = {"id": "T1",
           "text": "已查到{快递公司}单号{物流单号}，您的{商品}显示签收，马上核实",
           "scene_major": "物流异常", "scene_minor": scene_minor,
           "intent": "物流", "stage": "核实",
           "required_slots": [], "optional_slots": [],
           "source": "curated", "adoption": 0}
    p = tmp_path / "reply_templates.json"
    p.write_text(json.dumps([tpl], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(suggestions, "HISTORY_FILE", p)
    monkeypatch.setattr(suggestions, "CURATED_FILE", tmp_path / "none.json")
    suggestions.reload_templates()


def test_covered_scene_stays_local(_ctx, monkeypatch, tmp_path):
    """场景有覆盖 → 行为不变，仍可能走 local。"""
    monkeypatch.delenv("SUGGEST_NO_COVERAGE_GUARD", raising=False)
    _write_pool(monkeypatch, tmp_path, "显示签收未收到")
    out = suggestions.suggest("S1")
    assert out["scene_coverage"] == 1
    assert out["route"] == "local"


def test_uncovered_scene_forces_clarify(_ctx, monkeypatch, tmp_path):
    """场景零覆盖 → 必须走 clarify，且理由说明是覆盖问题。"""
    monkeypatch.delenv("SUGGEST_NO_COVERAGE_GUARD", raising=False)
    _write_pool(monkeypatch, tmp_path, "完全不相干的场景")
    out = suggestions.suggest("S1")
    assert out["scene_coverage"] == 0
    assert out["route"] == "clarify"
    assert "无覆盖" in out["reason"]


def test_guard_can_be_disabled(_ctx, monkeypatch, tmp_path):
    """A/B 开关：置 1 后恢复原行为（用于对比覆盖率守卫的代价）。"""
    monkeypatch.setenv("SUGGEST_NO_COVERAGE_GUARD", "1")
    _write_pool(monkeypatch, tmp_path, "完全不相干的场景")
    out = suggestions.suggest("S1")
    assert out["scene_coverage"] == 0
    assert out["route"] != "clarify"


def test_uncovered_high_risk_still_cloud(_ctx, monkeypatch, tmp_path):
    """零覆盖 + 高风险 → 仍是 cloud（覆盖守卫不能把高风险降级）。"""
    monkeypatch.delenv("SUGGEST_NO_COVERAGE_GUARD", raising=False)
    from app import trajectory
    traj, _ = _ctx
    traj["risk_level"] = 3
    _write_pool(monkeypatch, tmp_path, "完全不相干的场景")
    out = suggestions.suggest("S1")
    assert out["route"] == "cloud"


def test_coverage_reported_for_dashboard(_ctx, monkeypatch, tmp_path):
    """覆盖率要进返回值，看板才能统计"新场景占比"。"""
    _write_pool(monkeypatch, tmp_path, "显示签收未收到")
    out = suggestions.suggest("S1")
    assert isinstance(out["scene_coverage"], int)
