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


# ─── 工单预填：场景映射一致性（防"键名脱节 → 静默失效"回归） ───

def test_scene_ticket_map_keys_are_valid_taxonomy_minors():
    """不变式：映射键必须全部存在于场景分类体系（曾因 10 个简写键对不上，
    导致 31/138 会话工单预填静默返回 None）。"""
    from app.scene import MINOR_TO_MAJOR
    invalid = set(actions.SCENE_TICKET_MAP) - set(MINOR_TO_MAJOR)
    assert not invalid, f"工单映射键不在场景体系中: {sorted(invalid)}"


@pytest.mark.parametrize("minor", [
    "七天无理由退货", "使用不适退货", "色号不合适退货", "质疑正品退货",
    "物流停滞疑似丢件", "包裹少件", "退货运费报销", "大促价保补差",
    "退款金额少退补打", "会员权益加赠补发",
])
def test_previously_broken_scene_mappings_now_work(minor):
    """曾经对不上的 10 个场景，现在必须能生成预填。"""
    traj = {"current_orders": [], "current_tickets": [], "buyer_overview": {}}
    prefill = actions.build_ticket_prefill("S1", minor, traj)
    assert prefill is not None
    assert prefill["ticket_type"] in (
        "补发换货", "售后退货", "不良反应", "物流工单", "线下打款")


def test_all_mapped_scenes_produce_valid_ticket_type():
    traj = {"current_orders": [], "current_tickets": [], "buyer_overview": {}}
    for minor in actions.SCENE_TICKET_MAP:
        p = actions.build_ticket_prefill("S1", minor, traj)
        assert p is not None and p["detail"], f"{minor} 预填为空"
