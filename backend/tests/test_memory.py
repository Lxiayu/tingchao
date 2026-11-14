"""案例记忆（长期记忆 v1）测试：沉淀 / 去重 / 检索 / 复盘。"""
import pytest

from app import actions, db, memory


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_action_tables()
    memory.init_memory_tables()
    yield


def _case(**kw):
    base = {"scene_minor": "泛红刺痒", "emotion": "愤怒",
            "core_issue": "用了面霜过敏红肿", "resolution": "提交不良反应工单（过敏就医）",
            "source_session": "S1"}
    base.update(kw)
    return base


def test_record_case_and_list():
    out = memory.record_case(_case())
    assert out["created"] is True
    rows = memory.list_cases("泛红刺痒")
    assert rows["total"] == 1
    assert rows["cases"][0]["scene_minor"] == "泛红刺痒"


def test_record_case_dedupes_same_scene_and_resolution():
    memory.record_case(_case())
    out = memory.record_case(_case(source_session="S2"))
    assert out["created"] is False
    rows = db.query("SELECT * FROM case_memories")
    assert len(rows) == 1 and rows[0]["hits"] == 2


def test_memory_context_injects_verified_cases_only():
    memory.record_case(_case())
    db.execute("INSERT INTO case_memories(scene_minor, emotion, core_issue, resolution,"
               " source_session, verified, hits, created_at) VALUES (?,?,?,?,?,?,?,?)",
               ("错发色号", "不满", "发错色号", "换货处理", "S9", 0, 1, "2026-01-01"))
    ctx = memory.build_memory_context("泛红刺痒", "我用了过敏了")
    assert "历史处置经验" in ctx
    assert "泛红刺痒" in ctx
    assert "错发色号" not in ctx          # 未验证案例不注入


def test_memory_context_empty_when_no_match():
    memory.record_case(_case())
    ctx = memory.build_memory_context("积分兑换咨询", "积分怎么用")
    assert ctx == ""


def test_consolidate_merges_duplicates():
    memory.record_case(_case())
    # 直接插一条同场景同处置的重复案例（绕过去重）
    db.execute("INSERT INTO case_memories(scene_minor, emotion, core_issue, resolution,"
               " source_session, verified, hits, created_at) VALUES (?,?,?,?,?,?,?,?)",
               ("泛红刺痒", "不满", "用后泛红", "提交不良反应工单（过敏就医）",
                "S2", 1, 1, "2026-01-01"))
    out = memory.consolidate()
    assert out["merged"] == 1
    assert out["remaining"] == 1


def test_verified_status_auto_records_case(monkeypatch):
    fake = _case()
    monkeypatch.setattr(memory, "extract_case", lambda sid: fake)
    actions.set_risk_status("S1", "已验证")
    rows = db.query("SELECT * FROM case_memories")
    assert len(rows) == 1 and rows[0]["verified"] == 1


def test_non_verified_status_does_not_record(monkeypatch):
    fake = _case()
    monkeypatch.setattr(memory, "extract_case", lambda sid: fake)
    actions.set_risk_status("S1", "处理中")
    assert db.query("SELECT * FROM case_memories") == []
