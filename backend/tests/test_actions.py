"""M4 行动闭环测试：工单提交 / 升级 / 风险状态流转落库。"""
import json

import pytest

from app import actions, db


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_action_tables()
    yield


def test_submit_ticket_creals_log_and_sets_status():
    out = actions.submit_ticket("S00015", {"ticket_type": "不良反应", "reason": "不良反应-过敏就医"}) or {}
    assert out.get("ok") is True
    assert str(out.get("ticket_id", "")).startswith("BLFY")
    logs = db.query(
        "SELECT * FROM action_logs WHERE session_id='S00015' AND action_type='ticket_submit'")
    assert len(logs) == 1
    assert json.loads(logs[0]["payload"])["ticket_type"] == "不良反应"
    assert actions.get_risk_status("S00015") == "处理中"


def test_escalate_records_action():
    out = actions.escalate("S00001", "critical", "客诉主管 + 品控部门") or {}
    assert out.get("ok") is True
    logs = db.query("SELECT * FROM action_logs WHERE action_type='escalate'")
    assert len(logs) == 1


def test_risk_status_flow_records_history():
    actions.set_risk_status("S00002", "处理中")
    actions.set_risk_status("S00002", "已解决")
    assert actions.get_risk_status("S00002") == "已解决"
    # 状态变更留痕（每次 set 一条 action_logs）
    logs = db.query("SELECT * FROM action_logs WHERE action_type='risk_status'")
    assert len(logs) == 2


def test_get_risk_status_returns_none_when_unset():
    assert actions.get_risk_status("S99999") is None
