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
