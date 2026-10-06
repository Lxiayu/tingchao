"""ETL：官方业务数据 xlsx（8 sheets）→ SQLite。

官方表结构（见"数据说明"sheet）：
- 聊天记录（998 条 / 138 会话）
- 订单（113）
- 5 类工单：补发换货 / 线下打款 / 物流 / 不良反应 / 售后退货
关联键：会话ID、订单号、工单号、买家昵称
"""
import json
import sqlite3

import openpyxl

from .config import DB_PATH, XLSX_PATH

TICKET_SHEETS = {
    "补发换货工单": "补发换货",
    "线下打款工单": "线下打款",
    "物流工单": "物流",
    "不良反应工单": "不良反应",
    "售后退货工单": "售后退货",
}

SCHEMA = """
DROP TABLE IF EXISTS chat_messages;
CREATE TABLE chat_messages (
    session_id TEXT, seq INTEGER, message_id TEXT, sent_at TEXT,
    role TEXT, buyer_nick TEXT, sender TEXT, shop TEXT,
    scene_major TEXT, scene_minor TEXT, is_target_buyer INTEGER,
    text TEXT, content_type TEXT, image_path TEXT,
    order_id TEXT, ticket_id TEXT
);
DROP TABLE IF EXISTS orders;
CREATE TABLE orders (
    order_id TEXT PRIMARY KEY, session_id TEXT, buyer_nick TEXT, shop TEXT,
    sku TEXT, product_name TEXT, qty INTEGER, unit_price REAL, paid_amount REAL,
    status TEXT, created_at TEXT, paid_at TEXT, shipped_at TEXT,
    courier TEXT, tracking_no TEXT, province TEXT, city TEXT,
    gift TEXT, buyer_note TEXT
);
DROP TABLE IF EXISTS tickets;
CREATE TABLE tickets (
    ticket_id TEXT PRIMARY KEY, ticket_type TEXT, session_id TEXT,
    order_id TEXT, buyer_nick TEXT, status TEXT, handler TEXT,
    created_at TEXT, finished_at TEXT, urgent INTEGER, abnormal INTEGER,
    detail TEXT  -- 其余字段的 JSON，保留全部原始信息
);
DROP TABLE IF EXISTS sessions;
CREATE TABLE sessions (
    session_id TEXT PRIMARY KEY, buyer_nick TEXT,
    scene_major TEXT, scene_minor TEXT,
    msg_count INTEGER, start_time TEXT, end_time TEXT,
    order_id TEXT, ticket_id TEXT, has_image INTEGER
);
CREATE INDEX idx_chat_session ON chat_messages(session_id);
CREATE INDEX idx_chat_buyer ON chat_messages(buyer_nick);
CREATE INDEX idx_orders_session ON orders(session_id);
CREATE INDEX idx_orders_buyer ON orders(buyer_nick);
CREATE INDEX idx_tickets_session ON tickets(session_id);
CREATE INDEX idx_tickets_order ON tickets(order_id);
CREATE INDEX idx_tickets_buyer ON tickets(buyer_nick);
"""


def _rows(ws):
    it = ws.iter_rows(values_only=True)
    header = [str(c).strip() if c is not None else "" for c in next(it)]
    for row in it:
        if all(c is None for c in row):
            continue
        yield dict(zip(header, row))


def _s(v):
    return str(v).strip() if v is not None else None


def run_etl(xlsx_path=XLSX_PATH, db_path=DB_PATH):
    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)

    # ---- 聊天记录 ----
    for r in _rows(wb["聊天记录"]):
        con.execute(
            "INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _s(r.get("会话ID")), int(r.get("消息序号") or 0), _s(r.get("message_id")),
                _s(r.get("发送时间")), _s(r.get("角色")), _s(r.get("买家昵称")),
                _s(r.get("发送方")), _s(r.get("店铺")), _s(r.get("scene_major")),
                _s(r.get("scene_minor")), int(r.get("is_target_buyer_message") or 0),
                _s(r.get("message_text")), _s(r.get("内容类型")), _s(r.get("image_path")),
                _s(r.get("关联订单号")), _s(r.get("关联工单号")),
            ),
        )

    # ---- 订单 ----
    for r in _rows(wb["订单"]):
        con.execute(
            "INSERT OR REPLACE INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _s(r.get("订单号")), _s(r.get("会话ID")), _s(r.get("买家昵称")), _s(r.get("店铺")),
                _s(r.get("商品货号")), _s(r.get("商品名称")), int(r.get("数量") or 0),
                float(r.get("单价(元)") or 0), float(r.get("实付金额(元)") or 0),
                _s(r.get("订单状态")), _s(r.get("下单时间")), _s(r.get("付款时间")),
                _s(r.get("发货时间")), _s(r.get("快递公司")), _s(r.get("物流单号")),
                _s(r.get("收货省")), _s(r.get("收货市")), _s(r.get("赠品")), _s(r.get("买家留言")),
            ),
        )

    # ---- 5 类工单 → 统一 tickets 表 ----
    core_keys = {"工单号", "会话ID", "关联订单号", "买家昵称", "工单状态", "任务状态",
                 "处理人", "创建时间", "完成时间", "客诉加急", "是否异常"}
    for sheet, ttype in TICKET_SHEETS.items():
        for r in _rows(wb[sheet]):
            status = _s(r.get("工单状态")) or _s(r.get("任务状态"))
            urgent = 1 if _s(r.get("客诉加急")) == "是" else 0
            abnormal = 1 if _s(r.get("是否异常")) == "是" else 0
            detail = {k: _s(v) for k, v in r.items() if k not in core_keys and v is not None}
            con.execute(
                "INSERT OR REPLACE INTO tickets VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _s(r.get("工单号")), ttype, _s(r.get("会话ID")), _s(r.get("关联订单号")),
                    _s(r.get("买家昵称")), status, _s(r.get("处理人")),
                    _s(r.get("创建时间")), _s(r.get("完成时间")), urgent, abnormal,
                    json.dumps(detail, ensure_ascii=False),
                ),
            )

    # ---- 派生：sessions 汇总表 ----
    con.execute("""
        INSERT INTO sessions
        SELECT session_id, MAX(buyer_nick), MAX(scene_major), MAX(scene_minor),
               COUNT(*), MIN(sent_at), MAX(sent_at),
               MAX(order_id), MAX(ticket_id),
               MAX(CASE WHEN image_path IS NOT NULL THEN 1 ELSE 0 END)
        FROM chat_messages GROUP BY session_id
    """)

    con.commit()
    stats = {
        t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("chat_messages", "orders", "tickets", "sessions")
    }
    con.close()
    return stats


if __name__ == "__main__":
    print(run_etl())
