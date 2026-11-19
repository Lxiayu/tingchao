"""工作台元数据：平台映射、SLA 队列、发送记录。

P0 范围：
- sessions 增 platform / sla_policy / last_buyer_at / last_agent_at / reply_status / conversation_version
- sent_messages 表（客服发送记录，不真实外发）
- 队列：按 SLA 剩余时间 + 风险排序
- 演示时钟：历史数据没有实时 SLA，用服务启动锚点模拟倒计时（UI 标注"演示时钟"）
"""
import hashlib
import json
import time
from datetime import datetime

from . import db

PLATFORMS = ("taobao", "jd", "douyin")
SLA_POLICIES = {
    "taobao_3min": {"platform": "taobao", "first": 180, "round": 180,
                    "label": "淘宝/天猫 3 分钟"},
    "jd_30s": {"platform": "jd", "first": 30, "round": 180,
               "label": "京东首响 30s / 每轮 3min"},
    "douyin_90s": {"platform": "douyin", "first": 90, "round": 600,
                   "label": "抖音 90s"},
}
PLATFORM_SLA = {"taobao": "taobao_3min", "jd": "jd_30s", "douyin": "douyin_90s"}

APP_START = time.time()
_risk_cache = {"ts": 0.0, "items": {}}

_SENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS sent_messages(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT, text TEXT, source TEXT, template_id TEXT,
    match_score REAL, slots_json TEXT, latency_ms REAL,
    ai_text TEXT, edited INTEGER, created_at TEXT
)
"""
_SENT_INDEX = "CREATE INDEX IF NOT EXISTS idx_sent_session ON sent_messages(session_id)"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def platform_of(session_id: str) -> str:
    """固定演示映射：数据没有平台字段，按 session_id 哈希确定性分配。"""
    h = int(hashlib.md5(session_id.encode()).hexdigest(), 16)
    return PLATFORMS[h % len(PLATFORMS)]


def sla_policy_of(platform: str) -> str:
    return PLATFORM_SLA.get(platform, "taobao_3min")


def sla_seconds(platform: str, is_first_response: bool) -> int:
    policy = SLA_POLICIES[sla_policy_of(platform)]
    return policy["first"] if is_first_response else policy["round"]


def init_workbench_tables():
    db.execute(_SENT_SCHEMA)
    db.execute(_SENT_INDEX)
    cols = {r["name"] for r in db.query("PRAGMA table_info(sessions)")}
    # SQLite 不能对标识符做参数绑定，DDL 只能写完整字面量。逐条显式写而不是
    # f-string 拼接：每条 SQL 都是编译期常量，结构不受任何变量影响。
    # （安全扫描规则会匹配 f-string 拼 SQL，尽管这里 name/ddl 全是硬编码值、
    #   无外部输入；写成字面量让"无可注入"成为代码事实。）
    if "platform" not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN platform TEXT")
    if "sla_policy" not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN sla_policy TEXT")
    if "last_buyer_at" not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN last_buyer_at TEXT")
    if "last_agent_at" not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN last_agent_at TEXT")
    if "reply_status" not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN reply_status TEXT")
    if "conversation_version" not in cols:
        db.execute("ALTER TABLE sessions ADD COLUMN "
                   "conversation_version INTEGER DEFAULT 1")
    backfill_sessions()


def backfill_sessions():
    """回填所有会话的平台/SLA/最后买家与客服时间/回复状态。"""
    from .suggestions import _is_closing_ack

    for row in db.query("SELECT session_id FROM sessions"):
        sid = row["session_id"]
        last_buyer = db.query(
            "SELECT MAX(sent_at) t FROM chat_messages WHERE session_id=? AND role='买家'",
            (sid,))[0]["t"]
        last_buyer_msg = db.query(
            "SELECT text FROM chat_messages WHERE session_id=? AND role='买家'"
            " ORDER BY seq DESC LIMIT 1", (sid,))
        last_agent = db.query(
            "SELECT MAX(sent_at) t FROM chat_messages WHERE session_id=? AND role='客服'",
            (sid,))[0]["t"]
        sent = db.query(
            "SELECT MAX(created_at) t FROM sent_messages WHERE session_id=?",
            (sid,))[0]["t"]
        if sent and (not last_agent or sent > last_agent):
            last_agent = sent
        platform = platform_of(sid)
        needs_reply = bool(last_buyer and (not last_agent or last_buyer > last_agent))
        # 买家最后一句只是“好的/谢谢/收到”：视为已收尾，不再进待回队列
        if needs_reply and last_buyer_msg and _is_closing_ack(last_buyer_msg[0]["text"]):
            needs_reply = False
        status = "pending" if needs_reply else "responded"
        db.execute(
            "UPDATE sessions SET platform=?, sla_policy=?, last_buyer_at=?,"
            " last_agent_at=?, reply_status=?, conversation_version=COALESCE(conversation_version,1)"
            " WHERE session_id=?",
            (platform, sla_policy_of(platform), last_buyer, last_agent, status, sid))


def refresh_session_status(session_id: str):
    """发送后刷新状态（responded + 版本号 +1）。"""
    db.execute(
        "UPDATE sessions SET reply_status='responded', last_agent_at=?,"
        " conversation_version=COALESCE(conversation_version,1)+1 WHERE session_id=?",
        (_now(), session_id))


def record_sent(session_id: str, text: str, source: str = "", template_id: str = "",
                match_score: float = 0.0, latency_ms: float = 0.0,
                slots: dict | None = None, ai_text: str = "",
                edited: bool = False) -> dict:
    now = _now()
    mid = db.execute(
        "INSERT INTO sent_messages(session_id, text, source, template_id, match_score,"
        " slots_json, latency_ms, ai_text, edited, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (session_id, text, source, template_id, match_score,
         json.dumps(slots or {}, ensure_ascii=False), latency_ms,
         ai_text, 1 if edited else 0, now))
    refresh_session_status(session_id)
    version = db.query("SELECT conversation_version FROM sessions WHERE session_id=?",
                       (session_id,))
    return {"id": mid, "session_id": session_id, "text": text, "source": source,
            "template_id": template_id, "match_score": match_score,
            "latency_ms": latency_ms, "slots": slots or {},
            "created_at": now, "reply_status": "responded",
            "conversation_version": version[0]["conversation_version"] if version else 1}


def list_sent(session_id: str) -> list[dict]:
    return db.query(
        "SELECT * FROM sent_messages WHERE session_id=? ORDER BY id", (session_id,))


def _demo_remaining(session_id: str, seconds: int) -> int:
    """演示时钟：以服务启动为锚点，按会话哈希分布 -50%~+150% 的剩余时间。"""
    h = int(hashlib.md5(session_id.encode()).hexdigest(), 16)
    offset = (h % max(seconds * 2, 1)) - seconds // 2
    deadline = APP_START + offset
    return int(deadline - time.time())


def remaining_seconds(session_id: str, platform: str, is_first_response: bool) -> int:
    """当前会话按平台 SLA 计算的演示剩余秒数（负数=已超时）。"""
    return _demo_remaining(session_id, sla_seconds(platform, is_first_response))


def queue(filter: str = "all", limit: int = 50) -> dict:
    """SLA 队列：未回复优先，剩余时间升序，风险降序。

    风险等级按 5 秒缓存，避免每次刷新都重算 138 条轨迹。
    """
    from . import trajectory
    now = time.time()
    cache = _risk_cache
    if now - cache["ts"] > 5 or not cache["items"]:
        cache["items"] = {
            r["session_id"]: trajectory.build_trajectory(r["session_id"]).get("risk_level", 0)
            for r in db.query("SELECT session_id FROM sessions")
        }
        cache["ts"] = now

    items = []
    for s in db.query("SELECT * FROM sessions"):
        sid = s["session_id"]
        pending = s.get("reply_status") != "responded"
        risk = cache["items"].get(sid, 0)
        remaining = None
        if pending:
            is_first = not s.get("last_agent_at")
            remaining = remaining_seconds(sid, s.get("platform") or platform_of(sid), is_first)
        item = {
            "session_id": sid,
            "buyer_nick": s.get("buyer_nick"),
            "scene_major": s.get("scene_major"),
            "scene_minor": s.get("scene_minor"),
            "platform": s.get("platform") or platform_of(sid),
            "sla_policy": s.get("sla_policy") or sla_policy_of(platform_of(sid)),
            "risk_level": risk,
            "reply_status": "pending" if pending else "responded",
            "last_buyer_at": s.get("last_buyer_at"),
            "remaining_sec": remaining,
        }
        if filter == "unanswered" and not pending:
            continue
        if filter == "due_soon" and (not pending or remaining is None or remaining > 60):
            continue
        if filter == "high_risk" and risk < 2:
            continue
        items.append(item)
    items.sort(key=lambda x: (
        0 if x["reply_status"] == "pending" else 1,
        x["remaining_sec"] if x["remaining_sec"] is not None else 10**9,
        -x["risk_level"],
    ))
    pending_items = [i for i in items if i["reply_status"] == "pending"]
    stats = {
        "pending": len(pending_items),
        "overdue": sum(1 for i in pending_items
                       if i["remaining_sec"] is not None and i["remaining_sec"] < 0),
        "due_soon": sum(1 for i in pending_items
                        if i["remaining_sec"] is not None and 0 <= i["remaining_sec"] <= 60),
    }
    total = len(items)
    return {"items": items[:limit], "total": total, "stats": stats}
