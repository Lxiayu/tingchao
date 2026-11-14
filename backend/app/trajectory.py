"""全轨迹还原模块（本方案核心差异化）。

打击"信息孤岛"痛点：接入任一会话，跨表聚合该买家的
订单 / 工单 / 历史会话 / 风险信号，生成结构化"全轨迹卡片"。
输出同时服务于：右侧插件展示、Agent 上下文（压缩后 ~200 token）。
"""
from . import db

# 高风险工单场景
CRITICAL_TICKET_HINTS = ("过敏就医", "仅退款", "空包裹", "风控")
# 威胁类风险模式（sentiment.RISK_PATTERNS 中的舆情相关子集，带否定处理与数字子串防误报）
THREAT_PATTERN_NAMES = ("维权升级", "投诉意向", "欺诈质疑")


def get_session(session_id: str):
    s = db.query("SELECT * FROM sessions WHERE session_id=?", (session_id,))
    return s[0] if s else None


def get_messages(session_id: str):
    return db.query(
        "SELECT * FROM chat_messages WHERE session_id=? ORDER BY seq", (session_id,)
    )


def build_trajectory(session_id: str) -> dict:
    """构建买家全轨迹卡片。"""
    session = get_session(session_id)
    if not session:
        return {"error": f"session {session_id} not found"}
    buyer = session["buyer_nick"]
    messages = get_messages(session_id)

    # 当前会话关联订单（会话ID 或 关联订单号 两条路径）
    orders = db.query(
        """SELECT DISTINCT o.* FROM orders o
           LEFT JOIN chat_messages c ON c.order_id = o.order_id
           WHERE o.session_id=? OR c.session_id=?""",
        (session_id, session_id),
    )
    # 当前会话关联工单
    tickets = [db.parse_ticket(t) for t in db.query(
        """SELECT DISTINCT t.* FROM tickets t
           LEFT JOIN chat_messages c ON c.ticket_id = t.ticket_id
           WHERE t.session_id=? OR c.session_id=?""",
        (session_id, session_id),
    )]

    # 买家维度：历史会话 / 历史订单 / 历史工单（跨表聚合，官方明示的考察点）
    buyer_sessions = db.query(
        "SELECT * FROM sessions WHERE buyer_nick=? ORDER BY start_time", (buyer,)
    )
    buyer_orders = db.query(
        "SELECT * FROM orders WHERE buyer_nick=? ORDER BY created_at", (buyer,)
    )
    buyer_tickets = [db.parse_ticket(t) for t in db.query(
        "SELECT * FROM tickets WHERE buyer_nick=? ORDER BY created_at", (buyer,)
    )]

    risk_signals = detect_risk_signals(session, messages, buyer_sessions, buyer_tickets)
    timeline = build_timeline(messages, orders, tickets)

    return {
        "session": session,
        "buyer_nick": buyer,
        "current_orders": orders,
        "current_tickets": tickets,
        "buyer_overview": {
            "session_count": len(buyer_sessions),
            "order_count": len(buyer_orders),
            "total_paid": round(sum(o["paid_amount"] or 0 for o in buyer_orders), 2),
            "ticket_count": len(buyer_tickets),
            "open_tickets": sum(1 for t in buyer_tickets if t["status"] not in ("已完结",)),
            "sessions": buyer_sessions,
            "orders": buyer_orders,
            "tickets": buyer_tickets,
        },
        "risk_signals": risk_signals,
        "risk_level": max((r["level_rank"] for r in risk_signals), default=0),
        "timeline": timeline,
    }


def detect_risk_signals(session, messages, buyer_sessions, buyer_tickets):
    """规则层风险信号（0 token 成本，LLM 层在 agent 中叠加）。"""
    signals = []
    rank = {"medium": 1, "high": 2, "critical": 3}

    def add(name, level, evidence):
        signals.append({"name": name, "level": level,
                        "level_rank": rank[level], "evidence": evidence})

    # 1. 威胁模式（舆情升级风险）
    from . import sentiment
    for m in messages:
        if m["role"] == "买家" and m["text"]:
            hits = [h for h in sentiment.risk_hits(m["text"]) if h in THREAT_PATTERN_NAMES]
            if hits:
                add("舆情威胁信号", "critical",
                    f"第{m['seq']}条消息命中[{'/'.join(hits)}]：“{m['text'][:40]}”")
                break
    # 2. 高危工单
    for t in buyer_tickets:
        det = str(t.get("detail", {}))
        if t["ticket_type"] == "不良反应":
            if t["detail"].get("是否就医") == "是":
                add("不良反应-已就医", "critical", f"工单 {t['ticket_id']}：{t['detail'].get('症状描述','')}")
            else:
                add("不良反应工单", "high", f"工单 {t['ticket_id']}：{t['detail'].get('症状描述','')[:40]}")
        if t["abnormal"] or any(h in det for h in CRITICAL_TICKET_HINTS[1:]):
            add("售后风控异常", "high", f"工单 {t['ticket_id']}（{t['detail'].get('退货原因', t['ticket_type'])}）标记异常")
        if t["urgent"]:
            add("客诉加急", "high", f"工单 {t['ticket_id']} 标记客诉加急")
    # 3. 重复进线
    if len(buyer_sessions) >= 2:
        majors = {s["scene_major"] for s in buyer_sessions}
        add("重复进线", "high" if len(majors) == 1 else "medium",
            f"该买家共 {len(buyer_sessions)} 次进线（场景：{'、'.join(sorted(majors))}）")
    # 4. 工单超时未完结
    for t in buyer_tickets:
        if t["status"] not in ("已完结",) and t["finished_at"] is None:
            add("工单未完结", "medium", f"工单 {t['ticket_id']}（{t['ticket_type']}）状态：{t['status']}")

    # 去重（按 name 保留最高级）
    best = {}
    for s in signals:
        if s["name"] not in best or s["level_rank"] > best[s["name"]]["level_rank"]:
            best[s["name"]] = s
    return sorted(best.values(), key=lambda x: -x["level_rank"])


def build_timeline(messages, orders, tickets):
    """服务全轨迹时间线：下单→付款→发货→进线→工单→完结。"""
    events = []
    for o in orders:
        if o["created_at"]:
            events.append({"time": o["created_at"], "type": "order",
                           "label": f"下单 {o['product_name']}（¥{o['paid_amount']}）"})
        if o["paid_at"]:
            events.append({"time": o["paid_at"], "type": "order", "label": "付款"})
        if o["shipped_at"]:
            events.append({"time": o["shipped_at"], "type": "order",
                           "label": f"发货（{o['courier'] or ''}）"})
    if messages:
        events.append({"time": messages[0]["sent_at"], "type": "chat",
                       "label": f"买家进线咨询（{messages[0]['scene_minor']}）"})
    for t in tickets:
        if t["created_at"]:
            events.append({"time": t["created_at"], "type": "ticket",
                           "label": f"创建{t['ticket_type']}工单 {t['ticket_id']}"})
        if t["finished_at"]:
            events.append({"time": t["finished_at"], "type": "ticket",
                           "label": f"工单 {t['ticket_id']} 完结"})
    return sorted(events, key=lambda e: e["time"] or "")


def compact_context(traj: dict, messages) -> str:
    """轨迹卡片 → 压缩为 ~200 token 的结构化摘要，供 LLM 使用（成本优化）。"""
    # 注意：不放官方 scene 标签（那是评测 ground truth，生产中不存在，放入即泄漏）
    lines = [f"买家：{traj['buyer_nick']}"]
    ov = traj["buyer_overview"]
    lines.append(f"买家画像：进线{ov['session_count']}次，订单{ov['order_count']}笔（累计¥{ov['total_paid']}），工单{ov['ticket_count']}张（未完结{ov['open_tickets']}）")
    for o in traj["current_orders"][:2]:
        lines.append(f"订单：{o['product_name']} ¥{o['paid_amount']} 状态[{o['status']}] 物流[{o['courier'] or '-'}]")
    for t in traj["current_tickets"][:3]:
        lines.append(f"工单：{t['ticket_type']} {t['ticket_id']} 状态[{t['status']}]")
    for r in traj["risk_signals"][:4]:
        lines.append(f"风险：[{r['level']}] {r['name']}—{r['evidence'][:50]}")
    return "\n".join(lines)


def grounding_facts(traj: dict, messages=None) -> str:
    """接地核验的事实语料：订单/工单/消息中的日期、金额、单号、商品等。

    回复里的日期、时间、金额只要能在这里找到来源，就不应被判定为"待核实"。
    """
    parts = []

    def add(v):
        if v is not None and v != "":
            parts.append(str(v))

    ov = traj.get("buyer_overview", {})
    for o in (traj.get("current_orders", []) + ov.get("orders", [])):
        for k in ("order_id", "tracking_no", "product_name", "courier", "gift",
                  "created_at", "paid_at", "shipped_at", "unit_price",
                  "paid_amount", "qty", "status", "buyer_note"):
            add(o.get(k))
    for t in (traj.get("current_tickets", []) + ov.get("tickets", [])):
        for k in ("ticket_id", "ticket_type", "status", "handler",
                  "created_at", "finished_at"):
            add(t.get(k))
        for v in (t.get("detail") or {}).values():
            add(v)
    for m in (messages or []):
        add(m.get("sent_at"))
        add(m.get("message_id"))
    return " ".join(parts)
