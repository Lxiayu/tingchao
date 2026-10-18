"""RAG 模块测试：mock 伪向量数值安全（NaN 回归）与检索契约。"""
import numpy as np
import pytest

from app import config, rag


@pytest.fixture
def _mock_mode(monkeypatch):
    monkeypatch.setattr(config, "LLM_MOCK", True)
    yield


def test_mock_embeddings_are_finite_and_normalized(_mock_mode):
    """回归：md5 字节按 float32 解释可能撞上 NaN 位模式，
    若不清理会让余弦分数为 NaN，进而 /analyze 的 JSON 序列化 500。"""
    vecs = rag._embed_texts(["过敏 泛红 刺痛", "退款 到账", "色号 选择"])
    assert np.isfinite(vecs).all()
    norms = np.linalg.norm(vecs, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-4)


def test_mock_retrieve_scores_are_finite(_mock_mode):
    results = rag.retrieve("过敏 泛红 就医", top_k=3, scene_hint="过敏就医")
    assert results, "mock 模式也应返回检索结果"
    assert all(np.isfinite(r["score"]) for r in results)
