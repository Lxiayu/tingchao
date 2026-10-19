"""可视化处置流程引擎测试：默认流程求值、校验与存取。"""
import pytest

from app import config, db, workflow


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


def test_validate_catches_missing_trigger():
    errors = workflow.validate_flow({"nodes": [{"id": "x", "type": "action", "action": "nope"}],
                                     "edges": []})
    assert any("触发" in e for e in errors)


def test_validate_allows_custom_action_and_field():
    """自定义动作/自定义字段合法（求值时按未识别处理）。"""
    flow = {"nodes": [
        {"id": "t", "type": "trigger", "label": "进线"},
        {"id": "c", "type": "condition", "label": "会员等级", "field": "member_level",
         "op": "==", "value": "VIP"},
        {"id": "a", "type": "action", "label": "发送专属优惠券", "action": "send_coupon"}],
        "edges": [{"id": "e1", "source": "t", "target": "c"},
                  {"id": "e2", "source": "c", "target": "a", "label": "是"},
                  {"id": "e3", "source": "c", "target": "a", "label": "否"}]}
    assert workflow.validate_flow(flow) == []


def test_custom_field_condition_evaluates_false_with_note():
    flow = {"nodes": [
        {"id": "t", "type": "trigger", "label": "进线"},
        {"id": "c", "type": "condition", "label": "会员等级", "field": "member_level",
         "op": "==", "value": "VIP"},
        {"id": "a", "type": "action", "label": "发券", "action": "send_coupon"}],
        "edges": [{"id": "e1", "source": "t", "target": "c"},
                  {"id": "e2", "source": "c", "target": "a", "label": "是"},
                  {"id": "e3", "source": "c", "target": "a", "label": "否"}]}
    out = workflow.evaluate(flow, FACTS_CRITICAL)
    note = next((tr.get("note") for tr in out["trace"] if tr.get("note")), "")
    assert "member_level" in note or "自定义字段" in note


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


# ─── 多流程与 AI 生成 ────────────────────────────────────────

def test_multi_flow_save_select_list_delete(tmp_db):
    f1 = {"name": "流程A", "nodes": [{"id": "t", "type": "trigger", "label": "进线"}], "edges": []}
    f2 = {"name": "流程B", "nodes": [{"id": "t", "type": "trigger", "label": "进线"},
                                     {"id": "a", "type": "action", "action": "reply", "label": "回复"}],
          "edges": [{"id": "e", "source": "t", "target": "a"}]}
    r1 = workflow.save_flow(f1)
    r2 = workflow.save_flow(f2)
    assert r2.get("created") is True
    flows = workflow.list_flows()
    assert len(flows) == 2 and flows[0]["selected"] is True   # 新保存的被选中
    workflow.select_flow(r1["id"])
    assert workflow.get_flow()["name"] == "流程A"
    assert workflow.get_flow(r2["id"])["name"] == "流程B"
    workflow.delete_flow(r1["id"])
    assert len(workflow.list_flows()) == 1


def test_ai_generate_mock_fallback_by_keywords(monkeypatch):
    monkeypatch.setattr(config, "LLM_MOCK", True)
    out = workflow.ai_generate("买家过敏就医了，要升级主管并登记法规")
    assert out["ok"] is True and out.get("mock") is True
    acts = [n.get("action") for n in out["flow"]["nodes"]]
    assert "law" in acts and "escalate" in acts


def test_ai_generate_rejects_invalid_llm_output(monkeypatch):
    monkeypatch.setattr(config, "LLM_MOCK", False)
    monkeypatch.setattr(workflow, "chat_json", lambda *a, **k: {"foo": "bar"})
    out = workflow.ai_generate("随便描述")
    assert out["ok"] is False
