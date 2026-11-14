"""SQLite 访问层。"""
import json
import sqlite3

from .config import DB_PATH


def get_con():
    # timeout + WAL：FastAPI 线程池并发写（提交工单/状态流转）时避免 database is locked
    con = sqlite3.connect(DB_PATH, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass
    return con


def rows_to_dicts(rows):
    return [dict(r) for r in rows]


def query(sql, params=()):
    con = get_con()
    try:
        return rows_to_dicts(con.execute(sql, params).fetchall())
    finally:
        con.close()


def execute(sql, params=()):
    con = get_con()
    try:
        cur = con.execute(sql, params)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def init_action_tables():
    """行动闭环记录表（动作日志 + 风险事件人工状态覆盖）。"""
    execute("""CREATE TABLE IF NOT EXISTS action_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT, action_type TEXT, payload TEXT,
        status TEXT, created_at TEXT)""")
    execute("""CREATE TABLE IF NOT EXISTS risk_status_override(
        session_id TEXT PRIMARY KEY, status TEXT,
        updated_at TEXT, operator TEXT)""")


def parse_ticket(t: dict) -> dict:
    """tickets.detail JSON 展开。"""
    t = dict(t)
    t["detail"] = json.loads(t.get("detail") or "{}")
    return t
