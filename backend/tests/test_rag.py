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


# ─── 混合检索（mock 模式：关键词检索为主，离线可用） ───────────

def test_mock_mode_lexical_retrieval_returns_relevant_docs(monkeypatch):
    from app import config, rag
    monkeypatch.setattr(config, "LLM_MOCK", True)
    results = rag.retrieve("退货 运费 谁承担", top_k=3)
    assert results, "mock 模式关键词检索应能返回结果"
    joined = " ".join(r["source"] for r in results)
    assert any(k in joined for k in ("退货", "运费")) or results[0]["score"] > 0


def test_lexical_scores_prefer_overlapping_doc():
    from app.rag import _jaccard_scores, _overlap_scores
    query = "过敏 就医"
    docs = [{"text": "过敏后建议就医并停用产品", "source": "a"},
            {"text": "快递停滞请联系物流", "source": "b"}]
    s = _jaccard_scores(query, docs)
    o = _overlap_scores(query, docs)
    assert s[0] > s[1] and o[0] > o[1]


# ─── mock 向量维度一致性 / 缓存写失败降级（演练发现的 bug 回归） ───

def test_mock_embeddings_always_homogeneous(monkeypatch):
    """兜底向量必须与正常向量同维，否则 np.array 抛 inhomogeneous（曾使 mock 检索整体失效）。"""
    import hashlib as _hashlib
    from app import config, rag

    monkeypatch.setattr(config, "LLM_MOCK", True)
    real_md5 = _hashlib.md5
    state = {"n": 0}

    class _FakeHash:
        def __init__(self, data):
            self._data = data

        def digest(self):
            state["n"] += 1
            if state["n"] == 2:      # 第二次返回全零 → 触发兜底分支
                return b"\x00" * 16
            return real_md5(self._data).digest()

    monkeypatch.setattr(rag.hashlib, "md5", lambda data: _FakeHash(data))
    vecs = rag._embed_texts(["第一段文本内容", "第二段文本内容"])
    assert vecs.ndim == 2 and vecs.shape[0] == 2 and vecs.shape[1] > 0


def test_build_survives_cache_write_failure(monkeypatch, tmp_path):
    """缓存目录不可写时，内存索引仍应可用（只读文件系统场景）。"""
    from app import config, rag
    monkeypatch.setattr(config, "LLM_MOCK", True)
    monkeypatch.setattr(rag, "CACHE_DIR", tmp_path / "cache")

    def _boom(*a, **k):
        raise OSError("read-only fs")

    monkeypatch.setattr(rag.np, "savez_compressed", _boom)
    idx = rag.RAGIndex()
    idx.build()
    assert idx.embeddings is not None
    assert idx.search("过敏 就医 停用", top_k=2)
