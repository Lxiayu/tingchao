"""ETL：官方业务数据 xlsx（8 sheets）→ SQLite。

官方表结构（见"数据说明"sheet）：
- 聊天记录（998 条 / 138 会话）
- 订单（113）
- 5 类工单：补发换货 / 线下打款 / 物流 / 不良反应 / 售后退货
关联键：会话ID、订单号、工单号、买家昵称
"""
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import openpyxl

from .config import DB_PATH, XLSX_PATH, DATA_DIR

TICKET_SHEETS = {
    "补发换货工单": "补发换货",
    "线下打款工单": "线下打款",
    "物流工单": "物流",
    "不良反应工单": "不良反应",
    "售后退货工单": "售后退货",
}

# 换数据集防呆：缺表或缺关键列时直接失败并打印实际表头，
# 避免"列名对不上 → 全表 NULL → 前端只剩 1 个会话"的无声白屏。
REQUIRED_SHEETS = ["聊天记录", "订单", *TICKET_SHEETS]
REQUIRED_COLUMNS = {
    "聊天记录": ["会话ID", "消息序号", "角色", "message_text"],
    "订单": ["订单号"],
    **{sheet: ["工单号"] for sheet in TICKET_SHEETS},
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
    order_id TEXT, ticket_id TEXT, has_image INTEGER,
    platform TEXT, sla_policy TEXT, last_buyer_at TEXT, last_agent_at TEXT,
    reply_status TEXT, conversation_version INTEGER DEFAULT 1
);
CREATE INDEX idx_chat_session ON chat_messages(session_id);
CREATE INDEX idx_chat_buyer ON chat_messages(buyer_nick);
CREATE INDEX idx_orders_session ON orders(session_id);
CREATE INDEX idx_orders_buyer ON orders(buyer_nick);
CREATE INDEX idx_tickets_session ON tickets(session_id);
CREATE INDEX idx_tickets_order ON tickets(order_id);
CREATE INDEX idx_tickets_buyer ON tickets(buyer_nick);
"""


# 常见列名别名（换数据集时官方可能微调命名）：读取时归一化为标准列名
COLUMN_ALIASES = {
    "会话ID": ["会话编号", "会话id", "session_id", "sessionid"],
    "消息序号": ["消息编号", "序号", "seq"],
    "角色": ["发送角色", "role"],
    "message_text": ["消息内容", "消息文本", "content", "text"],
    "发送时间": ["消息时间", "时间", "sent_at"],
    "买家昵称": ["买家", "昵称", "buyer_nick"],
    "订单号": ["订单编号", "order_id"],
    "工单号": ["工单编号", "ticket_id"],
    "商品名称": ["商品名", "product_name"],
    "商品货号": ["货号", "sku"],
    "数量": ["数量(件)", "购买数量", "qty"],
    "单价(元)": ["单价", "价格", "unit_price"],
    "实付金额(元)": ["实付金额", "实付", "paid_amount"],
    "工单状态": ["状态", "ticket_status"],
    "处理人": ["处理人员", "handler"],
    "创建时间": ["工单创建时间", "created_at"],
    "完成时间": ["工单完成时间", "finished_at"],
}
_ALIAS_TO_CANON = {alias: canon for canon, aliases in COLUMN_ALIASES.items()
                   for alias in aliases}


def _canon(h: str) -> str:
    """列名归一化：别名 → 标准列名（未知列原样返回）。"""
    h = (h or "").strip()
    return _ALIAS_TO_CANON.get(h) or _ALIAS_TO_CANON.get(h.lower(), h)


def _rows(ws):
    it = ws.iter_rows(values_only=True)
    try:
        header_row = next(it)
    except StopIteration:  # 空 sheet
        return
    header = [_canon(str(c).strip() if c is not None else "") for c in header_row]
    for row in it:
        if all(c is None for c in row):
            continue
        yield dict(zip(header, row))


def _header_of(ws) -> list[str]:
    it = ws.iter_rows(values_only=True, max_row=1)
    try:
        row = next(it)
    except StopIteration:
        return []
    return [_canon(str(c).strip() if c is not None else "") for c in row]


def validate_schema(wb) -> list[str]:
    """校验表名与关键列；返回错误描述列表（空列表=通过）。"""
    errors = []
    for sheet in REQUIRED_SHEETS:
        if sheet not in wb.sheetnames:
            errors.append(f"缺少工作表「{sheet}」（现有：{'、'.join(wb.sheetnames)}）")
            continue
        header = _header_of(wb[sheet])
        missing = [c for c in REQUIRED_COLUMNS.get(sheet, []) if c not in header]
        if missing:
            errors.append(
                f"「{sheet}」缺少关键列 {missing}；实际表头：{header}")
    return errors


def _int(v, default=0):
    """容错整数：兼容 '2'、'2.0'、'两件'（取默认值）。"""
    try:
        if v is None or str(v).strip() == "":
            return default
        return int(float(str(v).strip().replace(",", "")))
    except (ValueError, TypeError):
        return default


def _float(v, default=0.0):
    """容错浮点：兼容 '129.00'、'1,299'、'¥129'（去符号后解析）。"""
    try:
        if v is None or str(v).strip() == "":
            return default
        s = str(v).strip().replace(",", "").replace("¥", "").replace("￥", "")
        return float(s)
    except (ValueError, TypeError):
        return default


def _s(v):
    return str(v).strip() if v is not None else None


def export_product_catalog(con, out_dir=None) -> Path | None:
    """从当前数据集生成商品目录知识文档。

    换数据集后重新运行 ETL 即自动更新——避免知识库残留旧商品名，
    被 RAG 检索后套用到新买家的订单上。
    """
    out_dir = Path(out_dir) if out_dir else (DATA_DIR / "knowledge")
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = con.execute(
        "SELECT product_name, sku, MIN(unit_price), MAX(unit_price),"
        " COUNT(*), SUM(qty) FROM orders WHERE product_name IS NOT NULL"
        " GROUP BY product_name, sku ORDER BY COUNT(*) DESC").fetchall()
    if not rows:
        return None
    gifts = [r[0] for r in con.execute(
        "SELECT DISTINCT gift FROM orders WHERE gift IS NOT NULL AND gift != ''")
        .fetchall()]
    lines = [
        "# 商品目录（当前数据集自动生成）",
        "",
        "> 本文件由 ETL 从当前数据集自动生成；换数据集后重新运行 "
        "`python -m app.etl` 即更新。",
        "> 商品名称/价格以订单事实为准；如与手写产品资料冲突，以本目录为准。",
        "",
        "## 在售商品",
        "",
        "| 商品名称 | 货号 | 订单数 | 件数 | 单价区间(元) |",
        "|---|---|---|---|---|",
    ]
    for name, sku, mn, mx, n, qty in rows:
        lines.append(f"| {name} | {sku or '-'} | {n} | {qty or 0} | "
                     f"{float(mn or 0):.2f}~{float(mx or 0):.2f} |")
    if gifts:
        lines += ["", "## 赠品", "", "、".join(sorted(gifts))]
    p = out_dir / "13_商品目录_自动生成.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def run_etl(xlsx_path=XLSX_PATH, db_path=DB_PATH):
    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    errors = validate_schema(wb)
    if errors:
        raise SystemExit("数据校验失败，未改动数据库（旧库保留）：\n- " + "\n- ".join(errors))
    # DROP 之前先备份：脏数据/中断不至于把可用的旧库毁掉
    if Path(db_path).exists() and Path(db_path).stat().st_size > 0:
        shutil.copy2(db_path, str(db_path) + ".bak")
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)

    # ---- 聊天记录 ----
    for r in _rows(wb["聊天记录"]):
        con.execute(
            "INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _s(r.get("会话ID")), _int(r.get("消息序号")), _s(r.get("message_id")),
                _s(r.get("发送时间")), _s(r.get("角色")), _s(r.get("买家昵称")),
                _s(r.get("发送方")), _s(r.get("店铺")), _s(r.get("scene_major")),
                _s(r.get("scene_minor")), _int(r.get("is_target_buyer_message")),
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
                _s(r.get("商品货号")), _s(r.get("商品名称")), _int(r.get("数量")),
                _float(r.get("单价(元)")), _float(r.get("实付金额(元)")),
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
    # 换数据集自动更新商品目录知识文档（避免旧商品名残留）
    export_product_catalog(con)
    # 表名是本函数内的硬编码白名单，不是外部输入。写成字面量而不是 f-string，
    # 让"这里没有拼接 SQL"成为代码本身的事实，而不是靠阅读者推断。
    stats = {
        "chat_messages": con.execute(
            "SELECT COUNT(*) FROM chat_messages").fetchone()[0],
        "orders": con.execute(
            "SELECT COUNT(*) FROM orders").fetchone()[0],
        "tickets": con.execute(
            "SELECT COUNT(*) FROM tickets").fetchone()[0],
        "sessions": con.execute(
            "SELECT COUNT(*) FROM sessions").fetchone()[0],
    }
    con.close()
    # 回填工作台字段（平台/SLA/最后消息/回复状态）；仅对默认库执行
    if Path(db_path).resolve() == Path(DB_PATH).resolve():
        from . import workbench
        workbench.backfill_sessions()
    return stats


if __name__ == "__main__":
    if "--check" in sys.argv:
        wb = openpyxl.load_workbook(XLSX_PATH, read_only=True)
        errs = validate_schema(wb)
        if errs:
            print("❌ 数据校验失败：\n- " + "\n- ".join(errs))
            sys.exit(1)
        print(f"✅ 数据校验通过（{len(REQUIRED_SHEETS)} 张工作表 / 关键列齐全）")
    else:
        print(run_etl())
