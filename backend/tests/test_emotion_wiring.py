"""Tests for wiring the decision model's emotion verdict into the host agent.

The point of these is not "the function returns something" -- it is the three
guarantees that make the wiring safe to ship:

  1. When the decision model is DISABLED (the default), the host emotion is
     exactly what the rule layer said. No behaviour change unless opted in.
  2. When the model DOES answer, its verdict replaces the rule verdict and the
     source is labelled, so an A/B can tell them apart and nobody mistakes a
     rule answer for a model answer.
  3. When the model fails or abstains, the host keeps the rule verdict and says
     nothing false. A degraded model must never masquerade as a working one.
"""
import importlib.util
import sys
import types
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))


def _install_fake_decision(monkeypatch, emotion=None, abstain=False, raises=False):
    """Put a fake decision module in place and return what the pipeline saw."""
    from app.agent import pipeline
    from app import decision as real_decision

    calls = {'n': 0}

    def fake_emotion_only(session_id, upto_seq=None):
        calls['n'] += 1
        if raises:
            raise RuntimeError('sidecar down')
        if emotion is None:
            return None
        return {'emotion': emotion, 'emotion_zh': emotion,
                'score': 0.9, 'abstain': abstain,
                'probabilities': {emotion: 0.9}}

    monkeypatch.setattr(real_decision, 'emotion_only', fake_emotion_only)
    return calls


def test_emotion_untouched_when_decision_disabled(monkeypatch):
    """默认（未启用决策模型）时，宿主情绪必须与本地规则层完全一致。"""
    monkeypatch.setenv('DECISION_PROVIDER', 'rule')
    from app.agent import pipeline
    from app import decision

    monkeypatch.setattr(decision, 'emotion_only',
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError('未启用时不该调用决策模型')))
    base = {'emotion': '不满'}
    out = pipeline._apply_decision_emotion('S1', None, base,
                                        local_emotion='中性')
    assert out['emotion'] == '不满'
    assert 'emotion_source' not in out


def test_emotion_replaced_when_model_answers(monkeypatch):
    """模型给出结论时，覆盖本地规则判断并标注来源。"""
    monkeypatch.setenv('DECISION_PROVIDER', 'sidecar')
    from app.agent import pipeline
    from app import decision

    monkeypatch.setattr(decision, 'emotion_only',
                        lambda *a, **k: {'emotion': 'anxious',
                                         'emotion_zh': '焦虑',
                                         'score': 0.82, 'abstain': False})
    base = {'emotion': '中性'}
    out = pipeline._apply_decision_emotion('S1', None, base,
                                        local_emotion='中性')
    # 会话级 emotion 绝不被决策模型改写——它只看当前轮，会把一路愤怒的
    # 客诉判成中性（实测 S00015/S00364 都是这么错的）
    assert out['emotion'] == '中性'
    assert out['emotion_current'] == '焦虑'
    assert out['emotion_current_source'] == 'decision-model'
    assert out['emotion_current_confidence'] == 0.82
    # 本地结论留底，便于 A/B 对比
    assert out['emotion_local'] == '中性'
    # 旧字段名不应再出现
    assert 'emotion_source' not in out


def test_emotion_kept_when_model_abstains(monkeypatch):
    """模型弃权时保持本地结论，并如实标注来源，不冒充模型判断。"""
    monkeypatch.setenv('DECISION_PROVIDER', 'sidecar')
    from app.agent import pipeline
    from app import decision

    monkeypatch.setattr(decision, 'emotion_only',
                        lambda *a, **k: {'emotion': 'anxious',
                                         'emotion_zh': '焦虑',
                                         'score': 0.2, 'abstain': True})
    base = {'emotion': '不满'}
    out = pipeline._apply_decision_emotion('S1', None, base,
                                        local_emotion='中性')
    assert out['emotion'] == '不满'
    assert out['emotion_current_source'] == 'decision-model-abstain'
    assert 'emotion_current' not in out


def test_emotion_kept_when_model_raises(monkeypatch):
    """模型抛异常时必须静默保持本地结论，绝不向上抛。"""
    monkeypatch.setenv('DECISION_PROVIDER', 'sidecar')
    from app.agent import pipeline
    from app import decision

    def boom(*a, **k):
        raise RuntimeError('sidecar down')

    monkeypatch.setattr(decision, 'emotion_only', boom)
    base = {'emotion': '满意'}
    out = pipeline._apply_decision_emotion('S1', None, base,
                                        local_emotion='中性')
    assert out['emotion'] == '满意'
    assert 'emotion_source' not in out


def test_emotion_kept_when_model_returns_none(monkeypatch):
    """模型不可用（返回 None）时保持本地结论。"""
    monkeypatch.setenv('DECISION_PROVIDER', 'sidecar')
    from app.agent import pipeline
    from app import decision

    monkeypatch.setattr(decision, 'emotion_only', lambda *a, **k: None)
    base = {'emotion': '愤怒'}
    out = pipeline._apply_decision_emotion('S1', None, base,
                                        local_emotion='中性')
    assert out['emotion'] == '愤怒'
    assert 'emotion_source' not in out
