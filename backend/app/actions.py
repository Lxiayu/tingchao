"""行动辅助引擎：工单预填 + 风险升级路径（纯规则，0 token）。

设计原则：
- 不消耗 LLM token，完全基于场景分类 + 轨迹数据生成
- 输出结构化 JSON，前端渲染为可编辑表单（客服确认后一键提交）
- 对应赛题考察方向 1"功能完整性与实用性"
"""
import json
from datetime import datetime

from . import db, memory

# 场景 → 工单类型映射
# 键必须与 scene.TAXONOMY 的小类名完全一致（tests/test_actions.py 有不变式测试）。
# 曾经的简写键（"七天无理由"/"少件"等）与分类体系对不上，导致 31/138 会话
# 工单预填静默失效——不要再引入别名。
SCENE_TICKET_MAP = {
    "漏发赠品": {"ticket_type": "补发换货", "reason": "补发-直播承诺赠品"},
    "错发色号": {"ticket_type": "补发换货", "reason": "换货-错发色号"},
    "少发正装": {"ticket_type": "补发换货", "reason": "补发-少发商品"},
    "破损换货": {"ticket_type": "补发换货", "reason": "补发-破损换货"},
    "会员权益加赠补发": {"ticket_type": "补发换货", "reason": "补发-会员权益加赠"},
    "直播承诺赠品": {"ticket_type": "补发换货", "reason": "补发-直播承诺赠品"},
    "七天无理由退货": {"ticket_type": "售后退货", "reason": "退货-七天无理由"},
    "使用不适退货": {"ticket_type": "售后退货", "reason": "退货-使用不适"},
    "色号不合适退货": {"ticket_type": "售后退货", "reason": "退换-色号不合适"},
    "质疑正品退货": {"ticket_type": "售后退货", "reason": "退货-质疑正品"},
    "拆封少件拒收": {"ticket_type": "售后退货", "reason": "退货-拆封少件拒收"},
    "仅退款疑似异常": {"ticket_type": "售后退货", "reason": "风控-仅退款疑似异常"},
    "泛红刺痒": {"ticket_type": "不良反应", "reason": "不良反应-泛红刺痒"},
    "闷痘爆痘": {"ticket_type": "不良反应", "reason": "不良反应-闷痘爆痘"},
    "过敏就医": {"ticket_type": "不良反应", "reason": "不良反应-过敏就医"},
    "物流停滞疑似丢件": {"ticket_type": "物流工单", "reason": "物流-停滞疑似丢件"},
    "包裹破损": {"ticket_type": "物流工单", "reason": "物流-包裹破损"},
    "包裹少件": {"ticket_type": "物流工单", "reason": "物流-少件"},
    "拦截改址": {"ticket_type": "物流工单", "reason": "物流-拦截改址"},
    "显示签收未收到": {"ticket_type": "物流工单", "reason": "物流-签收异常"},
    "退货运费报销": {"ticket_type": "线下打款", "reason": "打款-退运费"},
    "大促价保补差": {"ticket_type": "线下打款", "reason": "打款-价保补差"},
    "退款金额少退补打": {"ticket_type": "线下打款", "reason": "打款-少退补打"},
}

# 风险升级路径
ESCALATION_PATHS = {
    "critical": {
        "level": "紧急",
        "escalate_to": "客诉主管 + 品控部门",
        "immediate_actions": [
            "立即停用产品建议（如适用）",
            "创建紧急工单（标记 urgent + abnormal）",
            "30分钟内主管介入",
            "启动批次核查（同批次是否有其他投诉）",
        ],
        "sla": "30分钟内响应，2小时内给出方案",
    },
    "high": {
        "level": "高优",
        "escalate_to": "客诉主管",
        "immediate_actions": [
            "优先排队处理",
            "创建高优工单",
            "主动补偿方案（小样/优惠券）",
        ],
        "sla": "1小时内响应，4小时内闭环",
    },
    "medium": {
        "level": "关注",
        "escalate_to": "无需升级，标记关注",
        "immediate_actions": [
            "正常流程处理",
            "关注情绪变化",
            "如升级则触发高优流程",
        ],
        "sla": "4小时内响应，24小时内闭环",
    },
}


def build_ticket_prefill(session_id: str, scene_minor: str, traj: dict) -> dict | None:
    """根据场景和轨迹数据，预填工单字段。返回 None 表示当前场景不需要创建工单。"""
    mapping = SCENE_TICKET_MAP.get(scene_minor)
    if not mapping:
        return None

    # 从轨迹中提取订单信息
    orders = traj.get("current_orders", [])
    order = orders[0] if orders else {}
    tickets = traj.get("current_tickets", [])
    existing_ticket = tickets[0] if tickets else {}

    prefill = {
        "ticket_type": mapping["ticket_type"],
        "reason": mapping["reason"],
        "session_id": session_id,
        "order_id": order.get("order_id", ""),
        "buyer_nick": traj.get("buyer_overview", {}).get("buyer_nick", ""),
        "product_name": order.get("product_name", ""),
        "status": "待提交",
        "urgent": 1 if scene_minor in ("过敏就医", "泛红刺痒", "闷痘爆痘") else 0,
        "abnormal": 1 if scene_minor in ("过敏就医",) else 0,
        # 场景特定字段
        "detail": {},
    }

    # 补发换货：预填商品和数量
    if mapping["ticket_type"] == "补发换货":
        prefill["detail"] = {
            "工单类型": "补发" if "补发" in mapping["reason"] else "换货",
            "售后原因": mapping["reason"],
            "发出商品名称": order.get("product_name", ""),
            "数量": "1",
            "原订单物流单号": order.get("tracking_no", ""),
            "快递公司": order.get("courier", ""),
        }

    # 不良反应：预填症状和安全标记
    elif mapping["ticket_type"] == "不良反应":
        prefill["detail"] = {
            "售后原因": mapping["reason"],
            "商品名称": order.get("product_name", ""),
            "安全建议": "已建议停用，如症状持续请就医",
            "退款方式": "全额退款（无条件）",
        }

    # 售后退货：预填原因与商品（此前缺此分支，售后退货类场景 detail 全为空）
    elif mapping["ticket_type"] == "售后退货":
        prefill["detail"] = {
            "售后原因": mapping["reason"],
            "商品名称": order.get("product_name", ""),
            "关联订单": order.get("order_id", ""),
            "退款方式": "原路退回",
        }

    # 物流工单
    elif mapping["ticket_type"] == "物流工单":
        prefill["detail"] = {
            "售后原因": mapping["reason"],
            "物流单号": order.get("tracking_no", ""),
            "快递公司": order.get("courier", ""),
            "处理方式": "联系快递核实 → 超时按丢件补发",
        }

    # 线下打款
    elif mapping["ticket_type"] == "线下打款":
        prefill["detail"] = {
            "打款原因": mapping["reason"],
            "关联订单": order.get("order_id", ""),
            "打款渠道": "原路退回",
        }

    # 如果已有同类型工单，标记为"跟进"而非"新建"
    if existing_ticket and existing_ticket.get("ticket_type") == mapping["ticket_type"]:
        prefill["mode"] = "follow_up"
        prefill["existing_ticket_id"] = existing_ticket.get("ticket_id", "")
        prefill["existing_status"] = existing_ticket.get("status", "")
    else:
        prefill["mode"] = "new"

    return prefill


def build_escalation(risk_level: str, risk_signals: list) -> dict | None:
    """根据风险等级生成升级路径建议。"""
    if risk_level not in ("high", "critical"):
        if risk_level == "medium":
            return ESCALATION_PATHS["medium"]
        return None

    path = ESCALATION_PATHS[risk_level].copy()
    # 附加具体触发原因
    path["triggered_by"] = [s["name"] for s in risk_signals[:3]]
    return path


# ─── 行动闭环：落库接口 ──────────────────────────────────────

_TICKET_PREFIX = {
    "不良反应": "BLFY", "补发换货": "BH", "售后退货": "TH",
    "物流工单": "WL", "线下打款": "DK",
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def submit_ticket(session_id: str, prefill: dict) -> dict:
    """客服确认工单预填 → 落库记录并推进风险状态。"""
    prefill = prefill or {}
    prefix = _TICKET_PREFIX.get(prefill.get("ticket_type"), "BH")
    ticket_id = f"{prefix}{datetime.now().strftime('%m%d%H%M%S')}"
    db.execute(
        "INSERT INTO action_logs(session_id, action_type, payload, status, created_at)"
        " VALUES (?,?,?,?,?)",
        (session_id, "ticket_submit", json.dumps(prefill, ensure_ascii=False),
         "已创建", _now()))
    set_risk_status(session_id, "处理中")
    return {"ok": True, "ticket_id": ticket_id, "status": "处理中"}


def escalate(session_id: str, level: str, target: str) -> dict:
    """风险升级动作落库。"""
    db.execute(
        "INSERT INTO action_logs(session_id, action_type, payload, status, created_at)"
        " VALUES (?,?,?,?,?)",
        (session_id, "escalate",
         json.dumps({"level": level, "target": target}, ensure_ascii=False),
         "已升级", _now()))
    set_risk_status(session_id, "处理中")
    return {"ok": True, "status": "已升级", "target": target}


def set_risk_status(session_id: str, status: str, operator: str = "客服A05") -> None:
    """风险事件人工状态流转（待处理→处理中→已解决→已验证），每次变更留痕。"""
    now = _now()
    exists = db.query(
        "SELECT 1 FROM risk_status_override WHERE session_id=?", (session_id,))
    if exists:
        db.execute(
            "UPDATE risk_status_override SET status=?, updated_at=?, operator=?"
            " WHERE session_id=?", (status, now, operator, session_id))
    else:
        db.execute(
            "INSERT INTO risk_status_override(session_id, status, updated_at, operator)"
            " VALUES (?,?,?,?)", (session_id, status, now, operator))
    db.execute(
        "INSERT INTO action_logs(session_id, action_type, payload, status, created_at)"
        " VALUES (?,?,?,?,?)",
        (session_id, "risk_status",
         json.dumps({"status": status, "operator": operator}, ensure_ascii=False),
         status, now))
    # 案例记忆：风险事件流转到「已验证」时，把处置路径沉淀为可复用案例
    if status == "已验证":
        case = memory.extract_case(session_id)
        if case:
            memory.record_case(case)


def get_risk_status(session_id: str) -> str | None:
    """读取人工流转状态（未设置时返回 None，由调用方回退到推断状态）。"""
    rows = db.query(
        "SELECT status FROM risk_status_override WHERE session_id=?", (session_id,))
    return rows[0]["status"] if rows else None
