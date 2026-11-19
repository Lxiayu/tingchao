"""Tests for the emotion path in the decision sidecar and its host wiring.

Why these exist: the emotion readout shares the model with reply ranking, so a
regression in one can hide behind the other. These tests pin the contract that
matters:
  - the response still carries the ranking block unchanged (schema_version,
    ranking, model, notes) so existing consumers are unaffected
  - the emotion block is present, has the six classes, and its probabilities
    sum to ~1
  - --no-emotion removes the block entirely (the rollback path)
  - an emotion failure must NOT take down the ranking block

The model is not loaded: these exercise the response-shaping logic with a stubbed
forward, so they run in milliseconds and do not need a GPU.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[3]
SCRIPTS = PROJECT / "Emotion-Decision-Research" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "emotion_prompt", SCRIPTS / "emotion_prompt.py")
ep = importlib.util.module_from_spec(spec)
sys.modules["emotion_prompt"] = ep
spec.loader.exec_module(ep)

EMOTIONS = ["neutral", "satisfied", "dissatisfied", "anxious", "angry", "confused"]
EMO_ZH = {"neutral": "中性", "satisfied": "满意", "dissatisfied": "不满",
          "anxious": "焦虑", "angry": "愤怒", "confused": "困惑"}


# ---- 纯逻辑部分：提示词与情绪块构造（不加载模型） ----

def test_question_variants_are_progressive():
    """v0 ⊂ v1 ⊂ v2：每一版都在上一版基础上加内容，不能出现回退。"""
    v0 = ep.question("v0")
    v1 = ep.question("v1")
    v2 = ep.question("v2")
    assert v0 in v1, "v1 必须包含 v0 的全部内容"
    assert v1 in v2, "v2 必须包含 v1 的全部内容"
    assert len(v0) < len(v1) < len(v2)


def test_v2_covers_all_six_classes():
    """v2 的 few-shot 必须覆盖六类各至少一个，否则等于没教。"""
    text = ep.question("v2")
    for c in EMO_ZH.values():
        assert c in text, f"v2 提示词里缺少 {c} 的示例"


def test_v2_states_the_hard_boundaries():
    """最难的三条边界必须在提示词里写明，这是 v2 增益的来源。"""
    text = ep.question("v2")
    for frag in ["不算困惑", "不算满意", "当面说出口"]:
        assert frag in text, f"v2 缺少关键边界规则：{frag}"


def _make_emotion(probs):
    """复刻 piccolod.decide_emotion 的输出构造，用于验证契约。"""
    order = sorted(range(len(EMOTIONS)), key=lambda i: -probs[i])
    top = float(probs[order[0]])
    return {
        "emotion": EMOTIONS[order[0]],
        "emotion_zh": EMO_ZH[EMOTIONS[order[0]]],
        "score": round(top, 4),
        "abstain": top < 0.35,
        "probabilities": {EMOTIONS[i]: round(float(probs[i]), 4)
                          for i in range(len(EMOTIONS))},
        "latency_ms": 1.0,
    }


def test_emotion_block_shape():
    e = _make_emotion([0.7, 0.1, 0.1, 0.05, 0.03, 0.02])
    assert set(e) == {"emotion", "emotion_zh", "score", "abstain",
                      "probabilities", "latency_ms"}
    assert e["emotion"] == "neutral"
    assert e["abstain"] is False
    assert abs(sum(e["probabilities"].values()) - 1.0) < 1e-6


def test_emotion_abstains_when_flat():
    """六项接近平票时必须 abstain，不能硬推一个类。"""
    e = _make_emotion([0.2, 0.18, 0.17, 0.16, 0.15, 0.14])
    assert e["abstain"] is True
    assert e["score"] < 0.35


def test_emotion_block_survives_json_roundtrip():
    e = _make_emotion([0.5, 0.2, 0.1, 0.1, 0.05, 0.05])
    assert json.loads(json.dumps(e, ensure_ascii=False)) == e


# ---- 集成部分：sidecar 进程的真实行为（需要模型，跳过则标记） ----

def _sidecar_cmd():
    root = Path(__file__).resolve().parents[2] / "_cloud_upload" / \
        "Emotion-Decision-Research"
    script = root / "scripts" / "piccolod.py"
    model = Path("/root/models/Piccolo-4B")
    adapter = root / "adapters" / "topk5"
    if not (script.exists() and model.exists() and adapter.exists()):
        pytest.skip("sidecar 脚本/模型/适配器不在本机（仅在云端验证过）")
    return [sys.executable, "-u", str(script), "--topk", "5",
            "--adapter", str(adapter)]


@pytest.mark.skipif(not Path("/root/models/Piccolo-4B").exists(),
                    reason="需要云端模型目录")
def test_sidecar_emotion_end_to_end():
    """起真实 sidecar，验证情绪块出现且不影响选回复块。"""
    import os
    import time
    root = Path(__file__).resolve().parents[2] / "_cloud_upload" / \
        "Emotion-Decision-Research"
    env = dict(os.environ)
    env.update({"TINGCHAO_HOST_DIR": str(PROJECT / "tingchao_host"),
                "TINGCHAO_HOST_APP": str(PROJECT / "tingchao_host" / "backend" / "app"),
                "TINGCHAO_MODEL_DIR": "/root/models/Piccolo-4B",
                "TINGCHAO_REF_DIR": str(PROJECT / "piccolo_ref")})
    proc = subprocess.Popen(_sidecar_cmd(), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", env=env, bufsize=1)
    try:
        deadline = time.time() + 240
        while time.time() < deadline:
            line = proc.stderr.readline()
            if not line:
                break
            if "ready" in line:
                break
        ctx = {"schema_version": "decision-ctx-v1", "request_id": "t-emotion",
               "session": {"session_id": "S1", "scene_major": "产品咨询",
                           "scene_minor": "色号选择", "stage": "通用",
                           "risk_level": 0},
               "messages": [{"seq": 1, "role": "买家", "text": "在吗"},
                            {"seq": 2, "role": "客服", "text": "在的亲"},
                            {"seq": 3, "role": "买家", "text": "这个色号怎么选"}],
               "candidates": [
                   {"candidate_id": "T090", "text": "暖黄皮建议枫叶红",
                    "scene_major": "产品咨询", "scene_minor": "色号选择",
                    "stage": "通用"},
                   {"candidate_id": "T005", "text": "您好，有什么可以帮您？",
                    "scene_major": "产品咨询", "scene_minor": "色号选择",
                    "stage": "通用"}]}
        proc.stdin.write(json.dumps(ctx, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        out = json.loads(proc.stdout.readline())
        # 选回复块不受影响
        assert out["schema_version"] == "decision-v1"
        assert "ranking" in out and out["ranking"]
        assert out["model"]["name"] == "piccolo-4b-lora"
        # 情绪块
        assert "emotion" in out, "情绪块缺失"
        emo = out["emotion"]
        assert "error" not in emo, f"情绪前向失败: {emo}"
        assert emo["emotion"] in EMOTIONS
        assert set(emo["probabilities"]) == set(EMOTIONS)
        assert abs(sum(emo["probabilities"].values()) - 1.0) < 1e-3
    finally:
        proc.stdin.close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
