"""承诺追踪：从客服话术中抽取时限承诺，形成可核查的服务承诺台账。

合规与伦理边界：
- 只追踪品牌/客服对买家作出的承诺（不评价买家），用途是服务自查
- 无法自动核实时一律标注"建议核查"，不产出处罚性或对外结论

抽取口径（时限类承诺）：
- "X小时内"、"X个工作日内"（含 1-3 这类区间取上界，工作日按 ×1.4 折算自然日）
- "X天内"、"今天/当日"、"明早/明天/次日"
"""
import re
from datetime import datetime, timedelta

PATTERNS = [
    ("小时", re.compile(r"(\d+)\s*个?小时内"), lambda m: int(m.group(1)) / 24),
    ("工作日", re.compile(r"(\d+)\s*[-~至到]\s*(\d+)\s*个?工作日内"), lambda m: int(m.group(2)) * 1.4),
    ("工作日", re.compile(r"(\d+)\s*个?工作日内"), lambda m: int(m.group(1)) * 1.4),
    ("自然日", re.compile(r"(\d+)\s*[-~至到]\s*(\d+)\s*天内"), lambda m: float(m.group(2))),
    ("自然日", re.compile(r"(\d+)\s*天内"), lambda m: float(m.group(1))),
    ("次日", re.compile(r"明早|明天上午|明天|次日"), lambda m: 1.0),
    ("当天", re.compile(r"今天|当日|今日"), lambda m: 1.0),
]

LEDGER_NOTE = "本台账为服务承诺自查工具：仅提示核查兑现情况，不作为处罚或对外结论依据"


def _parse_time(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v))
    except (ValueError, TypeError):
        return None


def extract_promises(messages) -> list[dict]:
    """从客服消息中抽取时限承诺（买家消息不参与）。"""
    out = []
    for m in messages:
        if m.get("role") != "客服" or not m.get("text"):
            continue
        text = m["text"]
        for kind, pat, horizon in PATTERNS:
            for match in pat.finditer(text):
                out.append({
                    "seq": m.get("seq"),
                    "sent_at": m.get("sent_at"),
                    "kind": kind,
                    "promise": match.group(0),
                    "horizon_days": horizon(match),
                    "snippet": text[max(0, match.start() - 14): match.end() + 14],
                })
    return out


def build_promise_ledger(messages, tickets=None, as_of: datetime | None = None) -> dict:
    """承诺台账：抽取 + 时效判断（以服务时点为基准，避免历史数据全量"超期"）。"""
    if as_of is None:
        as_of = _parse_time(messages[-1].get("sent_at")) if messages else None
        as_of = as_of or datetime.now()

    items = []
    for p in extract_promises(messages):
        sent = _parse_time(p["sent_at"]) or as_of
        deadline = sent + timedelta(days=p["horizon_days"])
        expired = deadline <= as_of
        items.append({
            "seq": p["seq"],
            "kind": p["kind"],
            "promise": p["promise"],
            "snippet": p["snippet"],
            "sent_at": p["sent_at"],
            "deadline_at": deadline.strftime("%Y-%m-%d %H:%M"),
            "status": "已到期（建议核查兑现情况）" if expired else "待兑现",
        })

    return {
        "items": items,
        "total": len(items),
        "overdue": sum(1 for i in items if i["status"].startswith("已到期")),
        "note": LEDGER_NOTE,
    }
