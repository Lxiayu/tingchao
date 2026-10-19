"""越改越懂你测试：编辑记录、规则蒸馏、规则检索与统计（mock LLM + 临时库）。"""
import pytest

from app import db, learning


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    learning.init_learning_tables()
    monkeypatch.setattr("app.learning.chat_json", lambda *a, **k: {})
    yield


def test_record_edit_logs_and_creates_rule_when_edited():
    out = learning.record_edit(
        session_id="S00015", scene_minor="过敏就医", emotion="焦虑",
        ai_text="非常抱歉给您带来不好的体验！我马上为您核实处理，请您稍等，一定给您一个满意的解决方案。",
        sent_text="非常抱歉给您带来不好的体验！我们已优先处理，请您稍等。",
        style="共情安抚型")
    assert out["edited"] is True
    assert out["rule"]                        # mock 模式也有启发式规则兜底
    rows = db.query("SELECT * FROM edit_logs")
    assert len(rows) == 1 and rows[0]["edited"] == 1


def test_record_edit_no_rule_when_unchanged():
    out = learning.record_edit("S00015", "过敏就医", "焦虑", "原文", "原文", "共情安抚型")
    assert out["edited"] is False
    assert out["rule"] is None
    assert db.query("SELECT COUNT(*) n FROM pref_rules")[0]["n"] == 0


def test_get_rules_prefers_scene_match():
    learning.record_edit("S1", "色号选择", "困惑", "AI原文甲", "改后甲", "a")
    learning.record_edit("S2", "过敏就医", "焦虑", "AI原文乙", "改后乙", "b")
    rules = learning.get_rules(scene_minor="过敏就医", emotion="焦虑")
    assert rules and rules[0]["scene_minor"] == "过敏就医"


def test_build_learning_context_empty_without_rules():
    assert learning.build_learning_context("过敏就医", "焦虑") == ""


def test_build_learning_context_lists_rules():
    learning.record_edit("S1", "过敏就医", "焦虑", "AI原文甲", "改后甲", "a")
    ctx = learning.build_learning_context("过敏就医", "焦虑")
    assert "本店偏好规则" in ctx


def test_learning_stats_counts():
    learning.record_edit("S1", "过敏就医", "焦虑", "A原文", "A改", "a")
    learning.record_edit("S2", "过敏就医", "焦虑", "B原文", "B原文", "b")
    st = learning.learning_stats()
    assert st["edit_total"] == 2 and st["edited_total"] == 1 and st["rule_count"] >= 1


def test_pipeline_injects_learning_context_into_prompt(monkeypatch, tmp_path):
    """集成：客服编辑产生的规则必须真实进入 LLM prompt（不是只存库）。"""
    import shutil

    from app import config
    from app.agent import pipeline
    # 复制真实库到临时文件：trajectory 需要真实会话数据，写入则隔离
    # 注意：autouse fixture 已把 db.DB_PATH 指向空库，须从 config 的原始路径复制
    copy = tmp_path / "copy.db"
    shutil.copy(config.DB_PATH, copy)
    monkeypatch.setattr(db, "DB_PATH", copy)
    learning.init_learning_tables()
    learning.record_edit("S1", "过敏就医", "焦虑", "AI原文", "改后", "a")

    captured = {}

    def fake_chat_json(system, user, **kw):
        captured["user"] = user
        return {"emotion": "焦虑", "score": 0.3, "trend": "下降", "risk": "low",
                "reasons": [], "core_issue": "x", "summary": "y",
                "replies": [{"style": "a", "text": "t"}], "actions": [], "sop_steps": []}

    monkeypatch.setattr("app.agent.pipeline.chat_json", fake_chat_json)
    monkeypatch.setattr(config, "LLM_MOCK", True)
    pipeline.analyze_session("S00015")
    assert "本店偏好规则" in captured.get("user", "")
