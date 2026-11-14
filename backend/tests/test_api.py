"""API 级测试：FastAPI 端点契约（供代码审核与回归）。

- 只读端点使用真实数据（138 会话），LLM 统一走 mock（不触真实 API）；
- 写端点（action_logs/risk_status）重定向到临时数据库，不污染演示数据。
"""
import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _mock_llm(monkeypatch):
    monkeypatch.setattr(config, "LLM_MOCK", True)
    yield


@pytest.fixture
def tmp_actions_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "actions.db")
    db.init_action_tables()
    yield


# ─── 只读端点 ────────────────────────────────────────────────

def test_health_reports_llm_state():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "llm_mock" in body and "degraded" in body


def test_sessions_list_has_risk_annotation():
    r = client.get("/api/sessions")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 138
    assert all("risk_level" in s and "risk_names" in s for s in data)
    assert all("platform" in s and "reply_status" in s for s in data)
    assert all("remaining_sec" in s and "last_message_at" in s for s in data)


def test_messages_404_for_unknown_session():
    assert client.get("/api/sessions/S99999/messages").status_code == 404


def test_trajectory_404_for_unknown_session():
    assert client.get("/api/sessions/S99999/trajectory").status_code == 404


def test_analyze_fast_returns_local_layer_without_llm():
    r = client.get("/api/sessions/S00015/analyze/fast")
    assert r.status_code == 200
    d = r.json()
    assert d["pending_llm"] is True
    assert d["local_layer"]["tokens"] == 0
    assert d["analysis"]["emotion"] and d["analysis"]["scene"]["minor"]
    assert d["analysis"]["emotion_curve"]
    assert "action_assist" in d and "risk" in d


def test_analyze_fast_404_for_unknown_session():
    assert client.get("/api/sessions/S99999/analyze/fast").status_code == 404


def test_analyze_full_mock_returns_replies_and_same_shape():
    r = client.get("/api/sessions/S00015/analyze")
    assert r.status_code == 200
    d = r.json()
    assert d["pending_llm"] is False
    assert d["analysis"].get("replies")
    # fast 与 full 的关键结构对齐（前端渐进渲染依赖）
    for key in ("analysis", "risk", "action_assist", "local_layer", "trajectory_compact"):
        assert key in d


def test_analyze_fast_and_full_agree_on_rule_facts():
    fast = client.get("/api/sessions/S00015/analyze/fast").json()
    full = client.get("/api/sessions/S00015/analyze").json()
    # 规则事实（合规卡/工单预填）两段式下必须一致
    assert (fast["action_assist"]["compliance"]["legal"]["level"]
            == full["action_assist"]["compliance"]["legal"]["level"])
    assert fast["action_assist"]["ticket_prefill"]["ticket_type"] == "不良反应"


def test_analyze_fast_supports_replay_upto_seq():
    r = client.get("/api/sessions/S00015/analyze/fast", params={"upto_seq": 2})
    assert r.status_code == 200
    d = r.json()
    assert len(d["analysis"]["emotion_curve"]) <= 1


def test_dashboard_detail_includes_compliance_overview():
    r = client.get("/api/dashboard/detail")
    assert r.status_code == 200
    d = r.json()
    co = d["compliance_overview"]
    assert co["adverse_total"] == 10
    assert set(co["levels"]) == {"一般", "严重", "较大社会影响"}
    assert all("status" in ev for ev in d["risk_events"])


# ─── 写端点（临时库） ────────────────────────────────────────

def test_ticket_submit_requires_session_id(tmp_actions_db):
    assert client.post("/api/actions/ticket-submit", json={}).status_code == 400


def test_ticket_submit_rejects_non_dict_prefill(tmp_actions_db):
    r = client.post("/api/actions/ticket-submit",
                    json={"session_id": "S00015", "prefill": "oops"})
    assert r.status_code == 400


def test_ticket_submit_creates_record(tmp_actions_db):
    r = client.post("/api/actions/ticket-submit",
                    json={"session_id": "S00015",
                          "prefill": {"ticket_type": "不良反应", "reason": "不良反应-过敏就医"}})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["ticket_id"].startswith("BLFY")
    logs = db.query("SELECT * FROM action_logs WHERE action_type='ticket_submit'")
    assert len(logs) == 1


def test_risk_status_rejects_invalid_status(tmp_actions_db):
    r = client.post("/api/actions/risk-status",
                    json={"session_id": "S00015", "status": "随便写"})
    assert r.status_code == 400


def test_risk_status_flow_and_override(tmp_actions_db):
    assert client.post("/api/actions/risk-status",
                       json={"session_id": "S00015", "status": "处理中"}).status_code == 200
    assert client.post("/api/actions/risk-status",
                       json={"session_id": "S00015", "status": "已解决"}).status_code == 200
    rows = db.query("SELECT status FROM risk_status_override WHERE session_id='S00015'")
    assert rows[0]["status"] == "已解决"


def test_escalate_requires_session_id(tmp_actions_db):
    assert client.post("/api/actions/escalate", json={}).status_code == 400


def test_escalate_records_action(tmp_actions_db):
    r = client.post("/api/actions/escalate",
                    json={"session_id": "S00015", "level": "critical", "target": "客诉主管"})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_suggestions_handled_for_closing_ack():
    r = client.get("/api/sessions/S00033/suggestions")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "handled"
    assert body["items"] == []


def test_suggestions_replay_targets_buyer_message():
    r = client.get("/api/sessions/S00033/suggestions?upto_seq=4")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "replay"
    assert body["target"]["seq"] == 4
    assert body["items"] and body["items"][0]["why"]


def test_send_reply_validates_input():
    assert client.post("/api/actions/send-reply",
                       json={"session_id": "S00033", "text": ""}).status_code == 400
    assert client.post("/api/actions/send-reply",
                       json={"session_id": "S99999", "text": "hi"}).status_code == 404
