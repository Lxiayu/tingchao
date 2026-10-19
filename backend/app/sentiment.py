"""情绪检测三层管线的 0-token 本地层（技术方案 §三 模块1）。

层1 词典规则层：美妆售后领域词典，可解释、可控（就医/维权等强负面直接封顶）
层2 轻量模型层：SnowNLP（电商评论语料朴素贝叶斯），逐句概率打分，<1ms/句
层3 LLM 层：见 agent/pipeline.py（会话级综合：讽刺、隐性不满、结合轨迹）

分工（Token 成本优化，考察方向④）：
  逐句情绪曲线 = 层1+层2 融合，全程 0 token、毫秒级，回放逐条步进不产生 LLM 调用；
  LLM 只在会话级做一次综合判断，并接收本地层结论作为参考信号。
"""
import re
import time

try:
    from snownlp import SnowNLP
    HAS_SNOWNLP = True
except ImportError:  # 无该依赖时词典层独立工作
    HAS_SNOWNLP = False

# ---------------- 层1：领域词典 ----------------
# (词, 权重)：负向为负值；命中即累加到情绪分偏移
STRONG_NEG = {  # 安全/维权级信号：封顶处理（"12315"用正则防数字子串误匹配，见下）
    "过敏": -0.30, "就医": -0.35, "医院": -0.30, "烂脸": -0.35, "毁容": -0.40,
    "投诉": -0.30, "维权": -0.32, "工商": -0.32, "消协": -0.32,
    "曝光": -0.30, "律师": -0.32, "假货": -0.30, "骗": -0.28, "欺诈": -0.32,
}
# 高危会话的领域风险模式（run_risk 评测与规则层共用）；否定前缀（"就不投诉了"）不算
RISK_PATTERNS = [
    ("维权升级", r"(?<!\d)12315(?!\d)|3·15|工商|消协|维权|曝光|律师|欺诈"),
    ("投诉意向", r"(?<!不)投诉"),
    ("不良反应", r"过敏|泛红|刺痒|刺痛|红肿|疹子|闷痘|爆痘|长痘|痘痘|烂脸|就医|医院|皮肤科"),
    ("欺诈质疑", r"假货|(?<!不)骗"),
    ("仅退款风控", r"仅退款"),
]


def risk_hits(text: str) -> list[str]:
    """返回命中的风险模式名（0 token，可解释）。"""
    return [name for name, pat in RISK_PATTERNS if re.search(pat, text or "")]
NEG_WORDS = {
    "破损": -0.18, "碎": -0.15, "漏发": -0.18, "少发": -0.18, "错发": -0.15,
    "退款": -0.10, "退货": -0.08, "差评": -0.22, "失望": -0.20, "生气": -0.22,
    "无语": -0.18, "离谱": -0.20, "敷衍": -0.20, "泛红": -0.18, "刺痒": -0.18,
    "刺痛": -0.18, "闷痘": -0.16, "爆痘": -0.18, "疹子": -0.18, "红肿": -0.20,
    "不满": -0.15, "拖": -0.12, "慢": -0.08, "还没": -0.10, "一直没": -0.14,
    "怎么回事": -0.15, "什么服务": -0.20, "搞什么": -0.18, "不想要了": -0.12,
    "取消": -0.08, "着急": -0.12, "急": -0.08, "尽快": -0.06, "催": -0.10,
}
POS_WORDS = {
    "谢谢": 0.18, "感谢": 0.18, "辛苦": 0.15, "满意": 0.20, "太好了": 0.22,
    "好的": 0.08, "喜欢": 0.15, "好用": 0.18, "不错": 0.15, "点赞": 0.20,
    "贴心": 0.20, "麻烦你": 0.08, "没事": 0.10, "理解": 0.10,
}
INTENSIFIERS = ("非常", "特别", "太", "真的", "超级", "十分")

# 情绪类别启发式线索（与 LLM 层共用的 6 类体系）
ANGER_CUES = ("投诉", "维权", "曝光", "差评", "什么服务", "搞什么", "离谱", "无语",
              "骗", "欺诈", "生气", "太过分", "忍不了")
ANXIETY_CUES = ("急", "尽快", "赶紧", "还没", "一直没", "什么时候", "多久", "来不及",
                "等了", "催", "快点", "到底")
CONFUSION_CUES = ("怎么用", "什么意思", "区别", "怎么选", "适合", "能不能一起",
                  "什么顺序", "先用", "孕妇", "敏感肌能")


def _lexicon_delta(text: str) -> tuple[float, list[str], bool]:
    """返回 (分数偏移, 命中词, 是否强负面)。"""
    delta, hits, strong = 0.0, [], False
    boost = 1.3 if any(w in text for w in INTENSIFIERS) else 1.0
    for vocab in (STRONG_NEG, NEG_WORDS, POS_WORDS):
        for w, v in vocab.items():
            if w in text and f"不{w}" not in text:  # 否定前缀跳过："就不投诉了"
                delta += v * boost
                hits.append(w)
                if vocab is STRONG_NEG:
                    strong = True
    if re.search(r"(?<!\d)12315(?!\d)|3·15", text):
        delta -= 0.32
        hits.append("12315")
        strong = True
    # 连续问号/感叹号视为情绪升级信号
    if re.search(r"[？?！!]{2,}", text):
        delta -= 0.10
        hits.append("?!连用")
    return delta, hits, strong


def score_text(text: str) -> dict:
    """单条消息打分：融合 SnowNLP 概率与词典偏移，输出 0-1 情绪分（越低越负面）。"""
    text = (text or "").strip()
    if not text:
        return {"score": 0.5, "label": "中性", "hits": []}
    model = SnowNLP(text).sentiments if HAS_SNOWNLP else 0.5
    delta, hits, strong = _lexicon_delta(text)
    # 词典为主（领域可控），模型提供泛化：0.55/0.45 加权后叠加偏移
    score = 0.5 * 0.45 + model * 0.55 + delta
    if strong:
        score = min(score, 0.15)  # 安全/维权信号：强制高危区
    score = max(0.02, min(0.98, score))
    return {"score": round(score, 3), "label": _label(text, score), "hits": hits}


def _label(text: str, score: float) -> str:
    if any(w in text for w in ANGER_CUES) and score < 0.35:
        return "愤怒"
    if any(w in text for w in CONFUSION_CUES):
        return "困惑"
    if any(w in text for w in ANXIETY_CUES) and score < 0.55:
        return "焦虑"
    if score < 0.20:
        return "愤怒"
    if score < 0.40:
        return "不满"
    if score > 0.70:
        return "满意"
    return "中性"


def analyze_messages(messages, upto_seq=None) -> dict:
    """会话级本地分析：逐条买家消息打分 → 曲线/总体情绪/趋势。全程 0 token。"""
    t0 = time.time()
    points = []
    for m in messages:
        if upto_seq is not None and m.get("seq", 0) > upto_seq:
            break
        if m["role"] != "买家" or m.get("content_type") == "图片":
            continue
        r = score_text(m.get("text") or "")
        points.append({"seq": m.get("seq"), **r})

    if not points:
        return {"curve": [], "points": [], "emotion": "中性", "score": 0.5,
                "trend": "平稳", "latency_ms": 0, "tokens": 0}

    curve = [p["score"] for p in points]
    # 总体分：后 3 条权重加倍（当前状态比开场更重要）
    weights = [2.0 if i >= len(curve) - 3 else 1.0 for i in range(len(curve))]
    overall = sum(c * w for c, w in zip(curve, weights)) / sum(weights)
    # 趋势：末段均值 vs 前段均值
    trend = "平稳"
    if len(curve) >= 3:
        half = len(curve) // 2
        diff = sum(curve[half:]) / (len(curve) - half) - sum(curve[:half]) / half
        trend = "上升" if diff > 0.08 else "下降" if diff < -0.08 else "平稳"
    # 总体情绪标签：看"当前状态"（最近 2 条中较负面的），历史爆发但已和解则不再标愤怒
    recent_worst = min(points[-2:], key=lambda p: p["score"])
    emotion = recent_worst["label"] if recent_worst["score"] < 0.4 else _label("", overall)
    return {
        "curve": [round(c, 3) for c in curve],
        "points": points,
        "emotion": emotion,
        "score": round(overall, 3),
        "trend": trend,
        "latency_ms": round((time.time() - t0) * 1000, 1),
        "tokens": 0,
    }
