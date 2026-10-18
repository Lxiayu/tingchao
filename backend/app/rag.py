"""轻量 RAG 检索：Qwen embedding + numpy 余弦相似度。

设计原则（对应 Token 成本优化考察方向）：
- 不引入 LangChain/LlamaIndex 等重框架，纯 numpy 实现
- embedding 缓存到磁盘（首次构建后不再重复调用 API）
- 检索本身 0 LLM token（embedding API 独立计费，远低于 chat token）
"""
import hashlib
import json
import re
from pathlib import Path

import numpy as np

from . import config

KNOWLEDGE_DIR = config.DATA_DIR / "knowledge"
CACHE_DIR = config.DATA_DIR / ".rag_cache"
EMBED_MODEL = "text-embedding-v3"
CHUNK_SIZE = 512  # 每 chunk 最大字符数
CHUNK_OVERLAP = 64


# ─── 文档加载与分块 ───────────────────────────────────────────

def _load_docs() -> list[dict]:
    """加载 knowledge/ 下所有 .md 文件，按标题分块。"""
    docs = []
    for f in sorted(KNOWLEDGE_DIR.glob("*.md")):
        text = f.read_text(encoding="utf-8")
        source = f.stem
        # 按 ## 标题分块（每个 SOP 段落是一个自然检索单元）
        sections = re.split(r"\n(?=## )", text)
        for sec in sections:
            sec = sec.strip()
            if not sec or len(sec) < 30:
                continue
            # 超长段落再按 CHUNK_SIZE 切
            if len(sec) > CHUNK_SIZE * 2:
                for i in range(0, len(sec), CHUNK_SIZE - CHUNK_OVERLAP):
                    chunk = sec[i:i + CHUNK_SIZE]
                    if len(chunk) > 30:
                        docs.append({"text": chunk, "source": source})
            else:
                docs.append({"text": sec, "source": source})
    return docs


# ─── Embedding ────────────────────────────────────────────────

_embed_client = None


def _get_embed_client():
    global _embed_client
    if _embed_client is None:
        from openai import OpenAI
        _embed_client = OpenAI(
            api_key=config.DASHSCOPE_API_KEY,
            base_url=config.DASHSCOPE_BASE_URL,
        )
    return _embed_client


def _embed_texts(texts: list[str]) -> np.ndarray:
    """调用 embedding API，返回归一化向量矩阵。"""
    if config.LLM_MOCK:
        # mock 模式：用哈希生成伪向量（保证检索逻辑可跑、且数值有限可序列化）
        vecs = []
        for t in texts:
            h = hashlib.md5(t.encode()).digest()
            v = np.frombuffer(h * 8, dtype=np.float32)[:128].astype(np.float64)
            # md5 字节按 float32 解释可能撞上 NaN/Inf 位模式：清洗后再归一化，
            # 否则余弦分数为 NaN 会让 /analyze 的 JSON 序列化直接失败
            v = np.nan_to_num(v, nan=0.0, posinf=0.0, neginf=0.0)
            v = v - v.mean()
            n = float(np.linalg.norm(v))
            v = v / n if n > 1e-9 else np.ones(128) / np.sqrt(128)
            vecs.append(v)
        return np.array(vecs, dtype=np.float32)

    client = _get_embed_client()
    # 分批（工作空间端点限制每次最多 10 条）
    all_vecs = []
    batch_size = 10
    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]
        resp = client.embeddings.create(model=EMBED_MODEL, input=batch)
        for item in resp.data:
            all_vecs.append(item.embedding)
    vecs = np.array(all_vecs, dtype=np.float32)
    # L2 归一化（余弦相似度 = 点积）
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / (norms + 1e-9)


# ─── 索引构建与缓存 ───────────────────────────────────────────

class RAGIndex:
    def __init__(self):
        self.docs: list[dict] = []
        self.embeddings: np.ndarray | None = None
        self._loaded = False

    def build(self):
        """构建索引（有缓存则加载缓存；mock 与真实 embedding 分文件缓存，互不覆盖）。"""
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        mode = "mock" if config.LLM_MOCK else "real"
        cache_file = CACHE_DIR / f"index_{mode}.npz"
        meta_file = CACHE_DIR / f"meta_{mode}.json"

        self.docs = _load_docs()
        if not self.docs:
            self._loaded = True
            return

        # 检查缓存是否有效（文档内容 hash）
        content_hash = hashlib.md5(
            json.dumps([d["text"][:50] for d in self.docs]).encode()
        ).hexdigest()

        if cache_file.exists() and meta_file.exists():
            meta = json.loads(meta_file.read_text())
            if meta.get("hash") == content_hash and meta.get("mock") == config.LLM_MOCK:
                data = np.load(cache_file)
                self.embeddings = data["embeddings"]
                self._loaded = True
                return

        # 构建 embedding
        texts = [d["text"] for d in self.docs]
        self.embeddings = _embed_texts(texts)

        # 缓存
        np.savez_compressed(cache_file, embeddings=self.embeddings)
        meta_file.write_text(json.dumps({"hash": content_hash, "mock": config.LLM_MOCK,
                                         "n_docs": len(self.docs)}))
        self._loaded = True

    def search(self, query: str, top_k: int = 3, scene_hint: str = "") -> list[dict]:
        """检索最相关的知识片段。

        Args:
            query: 检索 query（通常是 core_issue + 场景）
            top_k: 返回条数
            scene_hint: 场景提示（用于 boost 相关文档）
        Returns:
            [{"text": ..., "source": ..., "score": ...}]
        """
        if not self._loaded:
            self.build()
        if self.embeddings is None or len(self.docs) == 0:
            return []

        q_vec = _embed_texts([query])[0]
        scores = self.embeddings @ q_vec  # 余弦相似度（已归一化）
        # 防御：任何非有限分数都视为不相关（避免 NaN 泄漏到 API 响应）
        scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)

        # 场景 boost：如果 scene_hint 匹配文档名，加权
        if scene_hint:
            for i, doc in enumerate(self.docs):
                if scene_hint in doc["source"] or doc["source"] in scene_hint:
                    scores[i] *= 1.3

        top_idx = np.argsort(scores)[::-1][:top_k]
        results = []
        for idx in top_idx:
            if scores[idx] < 0.15:  # 相关性阈值
                break
            results.append({
                "text": self.docs[idx]["text"],
                "source": self.docs[idx]["source"],
                "score": float(scores[idx]),
            })
        return results


# 全局单例
index = RAGIndex()


def retrieve(query: str, top_k: int = 3, scene_hint: str = "") -> list[dict]:
    """便捷接口：检索知识库。"""
    return index.search(query, top_k=top_k, scene_hint=scene_hint)


def format_context(results: list[dict], max_chars: int = 1500) -> str:
    """将检索结果格式化为 prompt 注入文本（控制 token 量）。"""
    if not results:
        return ""
    parts = []
    total = 0
    for r in results:
        text = r["text"]
        if total + len(text) > max_chars:
            text = text[:max_chars - total]
        parts.append(f"[来源: {r['source']}]\n{text}")
        total += len(text)
        if total >= max_chars:
            break
    return "\n\n---\n\n".join(parts)
