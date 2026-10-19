"""可视化处置流程引擎测试：默认流程求值、校验与存取。"""
import pytest

from app import db, workflow


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    workflow.init_workflow_table()
    yield


FACTS_CRITICAL = {
    "emotion_score": 0.217, "scene_minor": "过敏就医",
    "risk_score": 68, "risk_level": "中", "risk_signals": ["舆情威胁信号", "不良反应-已就医"],
}
FACTS_BENIGN = {
    "emotion_score": 0.72, "scene_minor": "使用方法",
    "risk_score": 12, "risk_level": "低", "risk_signals": [],
}


def test_default_flow_triggers_full_chain_on_critical_session():
    out = workflow.evaluate(workflow.DEFAULT_FLOW, FACTS_CRITICAL)
    acts = out["actions"]
    assert "reply" in acts and "escalate" in acts and "human" in acts
    assert "law" in acts and "ticket" in acts          # 不良反应 → 法规登记 + 工单
    assert "qa" in acts


def test_default_flow_minimal_path_on_benign_session():
    out = workflow.evaluate(workflow.DEFAULT_FLOW, FACTS_BENIGN)
    assert set(out["actions"]) == {"reply", "qa"}
    assert not out["actions"].get("escalate")


def test_evaluate_has_no_infinite_loop_on_cyclic_flow():
    flow = {"nodes": [
        {"id": "t", "type": "trigger", "label": "进线"},
        {"id": "c", "type": "condition", "field": "emotion_score", "op": "<", "value": 0.9},
        {"id": "a", "type": "action", "action": "reply", "label": "回复"}],
        "edges": [
            {"id": "e1", "source": "t", "target": "c"},
            {"id": "e2", "source": "c", "target": "c", "label": "是"},
            {"id": "e3", "source": "c", "target": "a", "label": "是"}]}
    out = workflow.evaluate(flow, FACTS_BENIGN)
    assert "reply" in out["actions"]
    assert len(out["path"]) <= 20                      # 有步数保护


def test_validate_catches_missing_trigger_and_unknown_action():
    errors = workflow.validate_flow({"nodes": [{"id": "x", "type": "action", "action": "nope"}],
                                     "edges": []})
    assert any("触发" in e for e in errors)
    assert any("动作" in e for e in errors)


def test_validate_accepts_default_flow():
    assert workflow.validate_flow(workflow.DEFAULT_FLOW) == []


def test_save_and_get_roundtrip(tmp_db):
    flow = {"nodes": [{"id": "t", "type": "trigger", "label": "进线"},
                      {"id": "a", "type": "action", "action": "reply", "label": "回复"}],
            "edges": [{"id": "e1", "source": "t", "target": "a"}]}
    workflow.save_flow(flow)
    assert workflow.get_flow()["nodes"][0]["id"] == "t"


def test_get_flow_returns_default_when_empty(tmp_db):
    assert workflow.get_flow()["nodes"] == workflow.DEFAULT_FLOW["nodes"]
