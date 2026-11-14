"""回复合规护栏：AI 生成回复的发送前校验（0 token，纯规则）。

依据《化妆品监督管理条例》第四十三条（广告/宣称不得明示暗示医疗作用、
不得虚假或引人误解）与行业罚单实践（违规多发生在话术层），拦截三类内容：
1. 医疗宣称词（治疗/抗敏/药妆/皮炎 等）→ 改写 + 附就医转介句
2. 绝对化承诺（保证/100%/根治 等）→ 改写为留有余地的表述
3. 疑似虚构单号（回复中出现轨迹中不存在的订单/工单/物流单号）→ 替换为指引话术

定位：发送前的最后一道机械校验，可解释、可评测；不替代人工审核。
"""
import re

# 医疗宣称红线词（化妆品不得明示/暗示医疗作用）
MEDICAL_CLAIMS = (
    "治疗", "治愈", "疗效", "药用", "抗敏", "消炎", "杀菌", "药妆",
    "医学护肤", "皮炎", "湿疹", "癣", "处方", "临床", "根治", "特效",
)
# 绝对化承诺词
ABSOLUTE_PROMISES = (
    "保证", "100%", "百分之百", "彻底根治", "永久", "一定治好", "肯定不过敏", "绝对",
)

# 单号类 token：工单/订单/物流单号形态（14-20 位纯数字，或 字母前缀+数字）
NUMBER_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:BH|BLFY|KOC|TK|YT|JD|SF|ZT|YD)\d{6,}(?![A-Za-z0-9])"
    r"|(?<!\d)\d{14,20}(?!\d)"
)

REFERRAL = "如症状持续或加重，建议咨询皮肤科医生。"

# 违禁词 → 合规替换（短替换，配合去叠词清理，避免破坏句意）
REPLACEMENTS = {
    "彻底根治": "改善", "根治": "改善", "治愈": "缓解", "治疗": "帮助改善",
    "抗敏": "舒缓", "消炎": "舒缓", "杀菌": "清洁",
    "保证": "会尽力", "一定治好": "尽力改善", "肯定不过敏": "更温和",
    "百分之百": "", "100%": "", "永久": "", "绝对": "",
    "药用": "", "药妆": "", "医学护肤": "", "处方": "", "临床": "", "特效": "",
    "皮炎": "皮肤不适", "湿疹": "皮肤不适", "癣": "皮肤不适", "疗效": "效果",
}


def check_reply(text: str, known_ids: set | None = None) -> dict:
    """校验单条回复，返回 {"passed": bool, "hits": [{"type", "token"}]}。"""
    known = set(known_ids or ())
    text = text or ""
    hits = []
    for w in MEDICAL_CLAIMS:
        if w in text:
            hits.append({"type": "医疗宣称", "token": w})
    for w in ABSOLUTE_PROMISES:
        if w in text:
            hits.append({"type": "绝对化承诺", "token": w})
    for m in NUMBER_PATTERN.findall(text):
        if m not in known:
            hits.append({"type": "疑似虚构单号", "token": m})
    return {"passed": not hits, "hits": hits}


def rewrite(text: str, hits: list) -> str:
    """按命中项做合规改写；医疗宣称改写后附就医转介句。

    改写稿供人工编辑后发送（前端标注"已合规改写"），因此以
    "去除合规风险 + 不破坏句意"为目标，不追求机器改写成文。
    """
    out = text or ""
    has_medical = False
    for h in hits or []:
        token = h.get("token") or ""
        if not token:
            continue
        if h.get("type") == "疑似虚构单号":
            out = out.replace(token, "（单号请以订单页为准）")
            continue
        if h.get("type") == "医疗宣称":
            has_medical = True
        out = out.replace(token, REPLACEMENTS.get(token, ""))
    # 清理替换产生的叠词与多余空白
    out = out.replace("我们我们", "我们")
    out = out.replace("会尽力会尽力", "会尽力")
    out = re.sub(r"\s{2,}", " ", out).strip()
    if has_medical:
        out = out.rstrip() + " " + REFERRAL
    return out


# ─── 接地检查（grounding）：数字/时效/日期断言是否有来源依据 ───
# 回复中的日期、时间、金额、时效断言，必须能在知识库片段、轨迹摘要、对话原文
# 或轨迹事实语料中找到依据；否则标注"待核实"，交由客服人工确认。
CLAIM_UNITS = r"(?:个工作日|工作日|小时|分钟|天|日|元|块|折|%|倍|h|H)"
CLAIM_PATTERN = re.compile(
    r"[¥￥]\s*\d+(?:\.\d+)?"                                   # ¥799.0
    r"|\d+(?:\.\d+)?\s*" + CLAIM_UNITS + r"(?![A-Za-z])"       # 24小时 / 3个工作日 / 24h
)

# 日期/时间形态：先于时长断言抽取，避免"5月18日"里的"18日"被当成时长误判。
# 独立"N日"排除"N日内"这类时效表述（如"30日内报告"）。
DATE_PATTERNS = [
    ("ymd", re.compile(r"\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}\s*日?")),
    ("md", re.compile(r"(?<!\d)\d{1,2}\s*月\s*\d{1,2}\s*日")),
    ("d", re.compile(r"(?<![\d月/\-])\d{1,2}\s*日(?!\s*[内前])")),
    ("time", re.compile(r"(?<!\d)\d{1,2}\s*[:：]\s*\d{2}(?!\d)")),
]


# 流水号/交易号类单号：回复里出现但事实语料中没有 → 视为疑似虚构
SERIAL_PATTERN = re.compile(
    r"(?:流水号|交易号|凭证号|回执号)[:：\s]*([A-Za-z0-9]{8,})")


def _normalize_claim_text(text: str) -> str:
    """归一化数字断言文本：去空白、"个工作日/个小时"与"工作日/小时"等价。"""
    text = re.sub(r"\s+", "", text or "")
    return (text.replace("个工作日", "工作日")
                .replace("个小时", "小时"))


def extract_claims(text: str) -> list[str]:
    """抽取数字+单位断言（去重保序）。日期由 _extract_dates 单独处理。"""
    seen, out = set(), []
    for m in CLAIM_PATTERN.finditer(text or ""):
        token = _normalize_claim_text(m.group(0))
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out


def _extract_dates(text: str) -> list[dict]:
    """抽取日期/时间片段（长模式优先，去除重叠）。"""
    matches = []
    for kind, pat in DATE_PATTERNS:
        for m in pat.finditer(text or ""):
            matches.append({"kind": kind, "raw": m.group(0),
                            "start": m.start(), "end": m.end()})
    matches.sort(key=lambda x: (x["start"], -(x["end"] - x["start"])))
    kept, last_end = [], -1
    for m in matches:
        if m["start"] >= last_end:
            kept.append(m)
            last_end = m["end"]
    return kept


def _has_md(month: int, day: int, corpus: str) -> bool:
    """语料中是否存在 月/日 组合（05-18 / 5月18日 / 5/18 等）。"""
    return bool(re.search(
        rf"(?:^|[^\d])0?{month}\s*[-/月.]\s*0?{day}(?!\d)", corpus))


def _date_grounded(kind: str, raw: str, corpus: str) -> bool:
    nums = [int(x) for x in re.findall(r"\d+", raw)]
    if not nums:
        return False
    if kind == "time":
        hh, mm = nums[0], nums[1] if len(nums) > 1 else 0
        return bool(re.search(rf"(?<!\d)0?{hh}\s*[:：]\s*{mm:02d}(?!\d)", corpus))
    if kind == "ymd" and len(nums) >= 3:
        return _has_md(nums[1], nums[2], corpus)
    if kind == "md" and len(nums) >= 2:
        return _has_md(nums[0], nums[1], corpus)
    day = nums[0]  # 独立"N日"：语料里任何一天是 N 号即视为有依据
    return bool(re.search(rf"(?:[-/月]\s*0?{day}(?!\d))|(?<!\d)0?{day}\s*日", corpus))


def _number_grounded(num: str, corpus: str) -> bool:
    """金额数字匹配：15 ↔ 15.0 ↔ 15.00。"""
    base = num.rstrip("0").rstrip(".") if "." in num else num
    if not base:
        return False
    return bool(re.search(rf"(?<![\d.]){re.escape(base)}(?:\.0+)?(?![\d])", corpus))


def _claim_grounded(token: str, corpus: str, corpus_compact: str) -> bool:
    m = re.match(r"^[¥￥]?(\d+(?:\.\d+)?)(.*)$", token)
    if not m:
        return token in corpus_compact
    num, unit = m.group(1), m.group(2)
    if unit in ("元", "块", ""):      # 金额：数值匹配（兼容 15 ↔ 15.0）
        return _number_grounded(num, corpus)
    return token in corpus_compact    # 时效/折扣：归一化 token 匹配


def check_grounding(text: str, sources: list[str]) -> dict:
    """检查回复断言的来源依据（0 token）。

    Args:
        text: 待检查的回复文本
        sources: 依据文本列表（知识库片段 / 轨迹摘要 / 对话原文 / 轨迹事实语料）
    Returns:
        {"passed": bool, "claims": [...], "ungrounded": [...]}
    """
    text = text or ""
    corpus = re.sub(r"\s+", " ", " ".join(s for s in (sources or []) if s)).strip()
    corpus_compact = _normalize_claim_text(corpus)
    dates = _extract_dates(text)
    residual = text
    for d in sorted(dates, key=lambda x: x["start"], reverse=True):
        residual = residual[:d["start"]] + " " + residual[d["end"]:]
    claims = extract_claims(residual)
    ungrounded = []
    for d in dates:
        if not _date_grounded(d["kind"], d["raw"], corpus):
            ungrounded.append(d["raw"].strip())
    for c in claims:
        if not _claim_grounded(c, corpus, corpus_compact):
            ungrounded.append(c)
    for m in SERIAL_PATTERN.finditer(text):
        serial = m.group(1)
        if serial not in corpus_compact:
            ungrounded.append(f"流水号 {serial}")
    if not dates and not claims and not SERIAL_PATTERN.search(text):
        return {"passed": True, "claims": [], "ungrounded": []}
    return {"passed": not ungrounded,
            "claims": [d["raw"].strip() for d in dates] + claims,
            "ungrounded": ungrounded}
