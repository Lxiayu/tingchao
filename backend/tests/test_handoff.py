"""智能客服交接测试：转人工判定与交接简报生成（mock LLM + 真实库副本）。"""
import shutil

import pytest

from app import config, db, handoff


@pytest.fixture
def real_db(tmp_path, monkeypatch):
    copy = tmp_path / "copy.db"
    shutil.copy(config.DB_PATH, copy)
    monkeypatch.setattr(db, "DB_PATH", copy)
    yield


def _bot_history():
    return [
        {"role": "买家", "text": "你们面膜用了脸过敏，红肿刺痛，我人现在在医院！"},
        {"role": "机器人", "text": "非常抱歉给您带来困扰，建议您先遵医嘱治疗。"},
        {"role": "买家", "text": "资料给你，咋赔偿说个方案，不行我就走12315"},
        {"role": "机器人", "text": "理解您的心情，我们非常重视，会尽快为您处理。"},
    ]


def test_detect_handoff_on_complaint_keyword():
    r = handoff.detect_handoff("不行我就走12315投诉你们")
    assert r["should"] is True
    assert r["reason"]


def test_detect_handoff_on_adverse_reaction():
    r = handoff.detect_handoff("用你们面膜过敏了，我准备去医院")
    assert r["should"] is True


def test_detect_handoff_no_trigger_for_normal_query():
    r = handoff.detect_handoff("请问什么时候发货")
    assert r["should"] is False


def test_build_handoff_brief_contains_core_sections(real_db):
    brief = handoff.build_handoff(_bot_history()) or {}
    for key in ("emotion", "emotion_curve", "scene", "risk", "promises",
                "suggested_opening", "compliance_hint", "handoff_reason"):
        assert key in brief, key
    assert brief["scene"]["minor"]
    assert brief["risk"]["score"] >= 0
    assert brief["suggested_opening"]


def test_build_handoff_flags_adverse_reaction_compliance(real_db):
    brief = handoff.build_handoff(_bot_history())
    assert "就医" in brief["compliance_hint"] or "法规" in brief["compliance_hint"]


def test_bot_reply_mock_returns_text(monkeypatch):
    monkeypatch.setattr(config, "LLM_MOCK", True)
    out = handoff.bot_reply(_bot_history())
    assert isinstance(out, str) and out
