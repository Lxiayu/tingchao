"""承诺追踪测试：客服话术时限承诺抽取与台账状态。"""
from datetime import datetime

from app.promises import build_promise_ledger, extract_promises


def _msgs():
    return [
        {"seq": 1, "role": "买家", "text": "必须给我个说法！", "sent_at": "2026-05-05 16:33:00"},
        {"seq": 2, "role": "客服", "text": "打款1-3个工作日内到账，请您放心。", "sent_at": "2026-05-05 16:41:00"},
        {"seq": 3, "role": "客服", "text": "专员明天上午会致电回访，请留意接听。", "sent_at": "2026-05-05 16:41:30"},
        {"seq": 4, "role": "买家", "text": "好，等钱到账就行！", "sent_at": "2026-05-05 16:42:00"},
    ]


def test_extract_finds_workday_promise():
    ps = extract_promises(_msgs())
    kinds = [p["kind"] for p in ps]
    assert "工作日" in kinds


def test_extract_finds_next_day_promise():
    ps = extract_promises(_msgs())
    kinds = [p["kind"] for p in ps]
    assert "次日" in kinds


def test_extract_ignores_buyer_messages():
    ps = extract_promises(_msgs())
    assert all(p["seq"] != 1 and p["seq"] != 4 for p in ps)


def test_ledger_marks_pending_within_horizon():
    ledger = build_promise_ledger(_msgs(), as_of=datetime(2026, 5, 5, 16, 42, 0)) or {}
    assert ledger.get("total", 0) >= 2
    assert ledger.get("overdue", 0) == 0
    assert all(i.get("status") for i in ledger.get("items", []))


def test_ledger_marks_expired_beyond_horizon():
    # 5 天后回看：1-3 个工作日与"明天上午"均已到期
    ledger = build_promise_ledger(_msgs(), as_of=datetime(2026, 5, 12, 10, 0, 0)) or {}
    assert ledger.get("overdue", 0) >= 2


def test_ledger_carries_self_check_note():
    """台账是自查工具，不得作为处罚性结论（合规/伦理边界）。"""
    ledger = build_promise_ledger(_msgs(), as_of=datetime(2026, 5, 12, 10, 0, 0)) or {}
    assert "核查" in str(ledger.get("note", ""))
