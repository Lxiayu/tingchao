"""接线测试：决策模型接入 suggest() 后的三道保护与开关语义。

覆盖用户明确要求的点：
  - 默认（不设环境变量）行为与接入前完全一致 —— 现有 215 个测试依赖这一点
  - 硬规则判定的 cloud 不被模型改写
  - 模型抛异常时静默放行，主链路不受影响
  - 启用后 decision 明细出现在返回值里，便于 A/B
"""
import json

import pytest

from app import decision, suggestions


@pytest.fixture()
def _fake_context(monkeypatch):
    from app import sentiment, trajectory

    traj = {
        "session": {"session_id": "S1", "scene_major": "物流异常",
                    "scene_minor": "显示签收未收到", "platform": "taobao",
                    "reply_status": "pending"},
        "buyer_nick": "甲",
        "current_orders": [{
            "order_id": "O123", "tracking_no": "YT999", "courier": "圆通",
            "product_name": "测试面霜50ml", "paid_amount": 199.0,
            "shipped_at": "2026-05-01 09:00:00",
        }],
        "current_tickets": [], "buyer_overview": {"orders": []},
        "risk_level": 0,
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


@pytest.fixture(autouse=True)
def _reset_decision():
    decision.reset_provider()
    yield
    decision.reset_provider()


def _write_pool(monkeypatch, tmp_path):
    from app import suggestions as sug
    tpl = {
        "id": "T1", "text": "已查到{快递公司}单号{物流单号}，您的{商品}显示签收，马上核实",
        "scene_major": "物流异常", "scene_minor": "显示签收未收到",
        "intent": "物流", "stage": "核实",
        "required_slots": ["物流单号", "商品"], "optional_slots": ["快递公司"],
        "source": "curated", "adoption": 0,
    }
    p = tmp_path / "reply_templates.json"
    p.write_text(json.dumps([tpl], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(sug, "HISTORY_FILE", p)
    monkeypatch.setattr(sug, "CURATED_FILE", tmp_path / "none.json")
    sug.reload_templates()


# ------------------------------------------------------- 默认关闭


def test_default_off_identical_behaviour(monkeypatch, _fake_context, tmp_path):
    """不设 DECISION_PROVIDER 时，返回值里不应出现 decision 字段。"""
    monkeypatch.delenv("DECISION_PROVIDER", raising=False)
    _write_pool(monkeypatch, tmp_path)
    out = suggestions.suggest("S1")
    assert "decision" not in out
    assert out["route"] in ("local", "cloud", "clarify")


def test_apply_decision_returns_none_when_off(monkeypatch):
    monkeypatch.delenv("DECISION_PROVIDER", raising=False)
    assert suggestions._apply_decision("S1", {"seq": 1}, [], {}, [], {},
                                      "local", "本地可发") is None


# ------------------------------------------------------- 硬规则不被覆盖


def test_cloud_route_never_overridden(monkeypatch):
    """规则判 cloud（高风险/愤怒）时，模型无权改写 —— 契约红线。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")

    class _Stub:
        def decide(self, ctx):
            raise AssertionError("cloud 时模型不应被调用")

    monkeypatch.setattr(decision, "get_provider", lambda: _Stub())
    assert suggestions._apply_decision("S1", {"seq": 1}, [], {}, [], {},
                                       "cloud", "高风险") is None


# ------------------------------------------------------- 异常静默放行


def test_model_exception_is_silent(monkeypatch):
    """模型抛异常 → 返回 None，主链路保持原路由。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")

    class _Boom:
        def decide(self, ctx):
            raise RuntimeError("模型进程崩了")

    monkeypatch.setattr(decision, "get_provider", lambda: _Boom())
    out = suggestions._apply_decision("S1", {"seq": 1}, [], {}, [], {},
                                      "local", "本地可发")
    assert out is None


def test_model_bad_route_is_ignored(monkeypatch):
    """模型返回越界路由 → 忽略，不改动。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")

    class _Bad:
        def decide(self, ctx):
            return {"route": "cloud", "notes": "x"}

    monkeypatch.setattr(decision, "get_provider", lambda: _Bad())
    assert suggestions._apply_decision("S1", {"seq": 1}, [], {}, [], {},
                                       "local", "本地可发") is None


# ------------------------------------------------------- 启用后生效


def test_model_can_refine_to_clarify(monkeypatch):
    """灰区里模型可把 local 降为 clarify，且 decision 明细被带回。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")

    class _Clarify:
        def decide(self, ctx):
            return {"schema_version": "decision-v1", "request_id": ctx["request_id"],
                    "route": "clarify", "route_reason_codes": ["ABSTAIN"],
                    "abstain": True, "ranking": [],
                    "model": {"name": "piccolo", "version": "topk5",
                              "latency_ms": 420.0},
                    "notes": "头名概率 0.21 过低，不硬推"}

    monkeypatch.setattr(decision, "get_provider", lambda: _Clarify())
    out = suggestions._apply_decision("S1", {"seq": 1}, [], {}, [], {},
                                      "local", "本地可发")
    assert out is not None
    assert out["route"] == "clarify"
    assert "决策模型" in out["reason"]
    assert out["decision"]["model"]["name"] == "piccolo"
    assert out["decision"]["abstain"] is True


def test_suggest_includes_decision_when_enabled(monkeypatch, _fake_context,
                                               tmp_path):
    """端到端：启用后 suggest() 返回值带 decision 字段。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")
    _write_pool(monkeypatch, tmp_path)

    class _Clarify:
        def decide(self, ctx):
            return {"schema_version": "decision-v1", "request_id": ctx["request_id"],
                    "route": "clarify", "route_reason_codes": ["ABSTAIN"],
                    "abstain": True, "ranking": [],
                    "model": {"name": "piccolo-4b-lora", "version": "topk5",
                              "latency_ms": 431.0},
                    "notes": "低置信，建议先澄清"}

    monkeypatch.setattr(decision, "get_provider", lambda: _Clarify())
    out = suggestions.suggest("S1")
    assert "decision" in out
    assert out["route"] == "clarify"
    assert out["decision"]["model"]["latency_ms"] == 431.0
    # 原 reason 仍保留，决策模型的判断追加在后，可追溯
    assert "决策模型" in out["reason"]


def test_route_metric_counts_final_route(monkeypatch, _fake_context, tmp_path):
    """路由计数必须按决策后的最终路由计（否则灰度对比会失真）。"""
    monkeypatch.setenv("DECISION_PROVIDER", "hybrid")
    _write_pool(monkeypatch, tmp_path)
    suggestions._metrics.update({"local": 0, "cloud": 0, "clarify": 0})

    class _Clarify:
        def decide(self, ctx):
            return {"schema_version": "decision-v1", "request_id": "x",
                    "route": "clarify", "abstain": True, "ranking": [],
                    "model": {"name": "p", "version": "1", "latency_ms": 1.0},
                    "notes": "n"}

    monkeypatch.setattr(decision, "get_provider", lambda: _Clarify())
    out = suggestions.suggest("S1")
    assert out["route"] == "clarify"
    assert suggestions._metrics["clarify"] >= 1
    assert suggestions._metrics["local"] == 0
