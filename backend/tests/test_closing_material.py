"""Tests for the closing-material path (结束语).

Covers the contract change (收尾确认不再返回空 items) and the new endpoint:
  - /api/closings returns only stage=收尾 templates
  - suggest() on a closing-ack session returns status=closing, route=local,
    skip_decision=True, and non-empty 收尾-only items
  - the decision model is NOT invoked on the closing path (no wasted forward)
"""
import importlib.util
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402

client = TestClient(main.app)


def test_closings_endpoint_returns_only_closing_stage():
    r = client.get("/api/closings")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] >= 1
    assert body["total"] == len(body["items"])
    for it in body["items"]:
        assert it["template_id"]
        assert it["text"]
        assert it["source"] in ("本店话术库", "本店历史回复")


def test_closings_are_the_same_templates_suggest_pushes():
    """面板里的列表和建议里推的必须是同一批，否则客服看到的两处不一致。"""
    from app import suggestions
    closing_ids = {t["id"] for t in suggestions.templates()
                   if t.get("stage") == "收尾"}
    api_ids = {it["template_id"] for it in client.get("/api/closings").json()["items"]}
    assert api_ids == closing_ids


def test_closing_ack_session_returns_closing_material():
    """S00033 最后一条买家消息是收尾确认：必须推结束语，不能一句都不给。"""
    r = client.get("/api/sessions/S00033/suggestions")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "closing"
    assert body["route"] == "local"
    assert body["skip_decision"] is True
    assert body["items"], "平台要求以客服末句结束，收尾阶段不能返回空"
    assert all(it["stage"] == "收尾" for it in body["items"])
    assert "结束语" in body["reason"]
    # 收尾路径不调决策模型，所以不该出现 decision 明细
    assert "decision" not in body


def test_closing_path_skips_decision_forward(monkeypatch=None):
    """收尾阶段不调决策模型：省一次前向，也不给没有信息量的排序。

    用 monkeypatch 让 decision.decide 抛异常来证明它根本没被调用——
    如果被调用，即使内部吞掉异常，这里也能从副作用观察到。
    """
    from app import suggestions
    calls = {"n": 0}
    real = suggestions.decision.decide if hasattr(suggestions, "decision") else None

    def spy(*a, **kw):
        calls["n"] += 1
        raise AssertionError("收尾阶段不应调用决策模型")

    # decision 是延迟导入的，打补丁到模块属性上
    import app.decision as decision_mod
    orig = decision_mod.decide
    decision_mod.decide = spy
    try:
        out = suggestions.suggest("S00033")
        assert out["status"] == "closing"
        assert calls["n"] == 0, f"收尾阶段调用了决策模型 {calls['n']} 次"
    finally:
        decision_mod.decide = orig
    del real
