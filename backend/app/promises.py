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

from . import db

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


def build_promise_ledger(messages, tickets=None, as_of: datetime | None = None,
                         session_id: str = "", buyer_nick: str = "") -> dict:
    """承诺台账：抽取 + 时效判断（以服务时点为基准，避免历史数据全量"超期"）。

    传入 session_id 时同步写入跨会话台账（commitments 表），同一承诺不重复入账；
    返回的 items 带台账 id 与全局状态（含人工关闭状态）。
    """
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

    if session_id:
        items = sync_session_commitments(session_id, buyer_nick, items)

    return {
        "items": items,
        "total": len(items),
        "overdue": sum(1 for i in items if str(i.get("status", "")).startswith("已到期")),
        "note": LEDGER_NOTE,
    }


# ─── 跨会话台账（更高效的"记事本"：全局可查、办结即关） ──────

def init_commitment_table():
    db.execute("""CREATE TABLE IF NOT EXISTS commitments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT, buyer_nick TEXT, promise TEXT, kind TEXT,
        snippet TEXT, sent_at TEXT, deadline_at TEXT,
        status TEXT DEFAULT '待兑现', created_at TEXT, closed_at TEXT)""")


def sync_session_commitments(session_id: str, buyer_nick: str,
                             items: list[dict]) -> list[dict]:
    """把本会话承诺同步进跨会话台账（按 会话+承诺+时间 去重）。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out = []
    for it in items:
        row = db.query(
            "SELECT id, status FROM commitments WHERE session_id=?"
            " AND promise=? AND IFNULL(sent_at,'')=IFNULL(?,'') LIMIT 1",
            (session_id, it["promise"], it["sent_at"]))
        if row:
            out.append({**it, "id": row[0]["id"], "status": row[0]["status"]})
            continue
        cid = db.execute(
            "INSERT INTO commitments(session_id, buyer_nick, promise, kind, snippet,"
            " sent_at, deadline_at, status, created_at, closed_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (session_id, buyer_nick, it["promise"], it["kind"], it["snippet"],
             it["sent_at"], it["deadline_at"], it["status"], now, None))
        out.append({**it, "id": cid})
    return out


def list_commitments(status: str = "open", limit: int = 50) -> dict:
    """跨会话台账：open=未关闭（含已到期），closed=已关闭，all=全部。

    状态以"当前时间"判定是否到期（历史数据在台账里如实显示为已到期，待人工关闭）。
    """
    where = {"open": "WHERE c.status != '已关闭'",
             "closed": "WHERE c.status = '已关闭'"}.get(status, "")
    rows = db.query(
        f"SELECT c.*, s.scene_minor FROM commitments c"
        f" LEFT JOIN sessions s ON s.session_id = c.session_id {where}"
        f" ORDER BY c.id DESC LIMIT ?", (limit,))
    now = datetime.now()
    for r in rows:
        if r["status"] != "已关闭":
            dl = _parse_time(r["deadline_at"])
            r["status"] = ("已到期（建议核查兑现情况）"
                           if dl and dl < now else "待兑现")
    rows.sort(key=lambda r: (0 if str(r["status"]).startswith("已到期") else 1,
                             -(r["id"] or 0)))
    total_open = db.query(
        "SELECT COUNT(*) n FROM commitments WHERE status != '已关闭'")[0]["n"]
    return {"items": rows, "total_open": total_open}


def close_commitment(cid: int) -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE commitments SET status='已关闭', closed_at=? WHERE id=?",
               (now, cid))
    return {"ok": True, "id": cid, "status": "已关闭"}


def reopen_commitment(cid: int) -> dict:
    db.execute("UPDATE commitments SET status='待兑现', closed_at=NULL WHERE id=?",
               (cid,))
    return {"ok": True, "id": cid, "status": "待兑现"}
