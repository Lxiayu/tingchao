"""可视化处置流程（n8n 式）引擎：流程定义存储 + 对会话事实求值。

节点类型：
- trigger：触发节点（买家进线），每个流程有且仅有一个
- condition：条件节点（field/op/value），出边用 label "是"/"否" 区分分支
- action：动作节点（action ∈ reply/ticket/law/escalate/human/qa）

evaluate() 从触发节点沿边 DFS：条件只沿满足的分支前进，动作节点收集为启用动作；
带访问集合与步数上限，环路不会死循环。
"""
import json
from datetime import datetime

from . import db
from .llm import chat_json, use_mock

CONDITION_FIELDS = ("emotion_score", "scene_minor", "risk_score", "risk_level", "risk_signals")
ACTIONS = ("reply", "ticket", "law", "escalate", "human", "qa")
ACTION_LABELS = {
    "reply": "情绪自适应回复", "ticket": "工单预填", "law": "法规登记（不良反应）",
    "escalate": "升级主管", "human": "转人工", "qa": "质检记录",
}
# 高风险场景（法规登记/风控口径，与 compliance/scene 一致）
ADVERSE_SCENES = ["过敏就医", "泛红刺痒", "闷痘爆痘", "仅退款疑似异常", "质疑正品退货"]

DEFAULT_FLOW = {
    "name": "默认处置流程",
    "nodes": [
        {"id": "start", "type": "trigger", "label": "买家进线", "x": 60, "y": 240},
        {"id": "c_emo", "type": "condition", "label": "情绪分 < 0.35",
         "field": "emotion_score", "op": "<", "value": 0.35, "x": 300, "y": 120},
        {"id": "c_risk", "type": "condition", "label": "升级风险 ≥ 45",
         "field": "risk_score", "op": ">=", "value": 45, "x": 540, "y": 60},
        {"id": "c_scene", "type": "condition", "label": "场景属不良反应/风控",
         "field": "scene_minor", "op": "in", "value": ADVERSE_SCENES, "x": 300, "y": 380},
        {"id": "a_reply", "type": "action", "action": "reply", "label": "情绪自适应回复", "x": 300, "y": 240},
        {"id": "a_escalate", "type": "action", "action": "escalate", "label": "升级主管", "x": 800, "y": 60},
        {"id": "a_human", "type": "action", "action": "human", "label": "转人工", "x": 1020, "y": 60},
        {"id": "a_law", "type": "action", "action": "law", "label": "法规登记（不良反应）", "x": 540, "y": 380},
        {"id": "a_ticket", "type": "action", "action": "ticket", "label": "工单预填", "x": 800, "y": 380},
        {"id": "a_qa", "type": "action", "action": "qa", "label": "质检记录", "x": 1020, "y": 240},
    ],
    "edges": [
        {"id": "e1", "source": "start", "target": "a_reply"},
        {"id": "e2", "source": "start", "target": "c_emo"},
        {"id": "e3", "source": "start", "target": "c_scene"},
        {"id": "e4", "source": "c_emo", "target": "c_risk", "label": "是"},
        {"id": "e5", "source": "c_emo", "target": "a_reply", "label": "否"},
        {"id": "e6", "source": "c_risk", "target": "a_escalate", "label": "是"},
        {"id": "e7", "source": "c_risk", "target": "a_reply", "label": "否"},
        {"id": "e8", "source": "a_escalate", "target": "a_human"},
        {"id": "e9", "source": "c_scene", "target": "a_law", "label": "是"},
        {"id": "e10", "source": "c_scene", "target": "a_qa", "label": "否"},
        {"id": "e11", "source": "a_law", "target": "a_ticket"},
        {"id": "e12", "source": "a_reply", "target": "a_qa"},
        {"id": "e13", "source": "a_human", "target": "a_qa"},
    ],
}


def init_workflow_table():
    db.execute("""CREATE TABLE IF NOT EXISTS workflow_defs(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, flow TEXT,
        updated_at TEXT, selected INTEGER DEFAULT 0)""")
    # 旧版单流程表（id 固定为 1）迁移：补 selected 列并放开自增主键
    cols = [c["name"] for c in db.query("PRAGMA table_info(workflow_defs)")]
    if cols and "selected" not in cols:
        db.execute("ALTER TABLE workflow_defs ADD COLUMN selected INTEGER DEFAULT 0")
    if cols and "updated_at" not in cols:
        db.execute("ALTER TABLE workflow_defs ADD COLUMN updated_at TEXT")


def list_flows() -> list:
    init_workflow_table()
    rows = db.query("SELECT id, name, flow, updated_at, selected FROM workflow_defs"
                    " ORDER BY updated_at DESC, id DESC")
    out = []
    for r in rows:
        try:
            n = len(json.loads(r["flow"]).get("nodes") or [])
        except Exception:
            n = 0
        out.append({"id": r["id"], "name": r["name"], "node_count": n,
                    "updated_at": r["updated_at"], "selected": bool(r["selected"])})
    return out


def get_flow(flow_id: int | None = None, default: bool = False) -> dict:
    init_workflow_table()
    if default:
        return dict(DEFAULT_FLOW)
    if flow_id:
        rows = db.query("SELECT flow FROM workflow_defs WHERE id=?", (flow_id,))
    else:
        rows = db.query("SELECT flow FROM workflow_defs WHERE selected=1")
        if not rows:
            rows = db.query("SELECT flow FROM workflow_defs ORDER BY id DESC LIMIT 1")
    if not rows:
        return dict(DEFAULT_FLOW)
    try:
        return json.loads(rows[0]["flow"])
    except json.JSONDecodeError:
        return dict(DEFAULT_FLOW)


def save_flow(flow: dict, flow_id: int | None = None) -> dict:
    init_workflow_table()
    errors = validate_flow(flow)
    if errors:
        return {"ok": False, "errors": errors}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    name = str(flow.get("name") or "自定义流程")
    if flow_id:
        db.execute("UPDATE workflow_defs SET name=?, flow=?, updated_at=? WHERE id=?",
                   (name, json.dumps(flow, ensure_ascii=False), now, flow_id))
        return {"ok": True, "id": flow_id, "saved_at": now}
    db.execute("UPDATE workflow_defs SET selected=0")   # 新流程另存为并选中
    cur = db.execute("INSERT INTO workflow_defs(name, flow, updated_at, selected)"
                     " VALUES (?,?,?,1)", (name, json.dumps(flow, ensure_ascii=False), now))
    return {"ok": True, "id": cur, "saved_at": now, "created": True}


def select_flow(flow_id: int) -> dict:
    init_workflow_table()
    rows = db.query("SELECT id FROM workflow_defs WHERE id=?", (flow_id,))
    if not rows:
        return {"ok": False, "error": "流程不存在"}
    db.execute("UPDATE workflow_defs SET selected=0")
    db.execute("UPDATE workflow_defs SET selected=1 WHERE id=?", (flow_id,))
    return {"ok": True, "id": flow_id}


def delete_flow(flow_id: int) -> dict:
    init_workflow_table()
    rows = db.query("SELECT selected FROM workflow_defs WHERE id=?", (flow_id,))
    if not rows:
        return {"ok": False, "error": "流程不存在"}
    was_selected = bool(rows[0]["selected"])
    db.execute("DELETE FROM workflow_defs WHERE id=?", (flow_id,))
    if was_selected:
        nxt = db.query("SELECT id FROM workflow_defs ORDER BY id DESC LIMIT 1")
        if nxt:
            db.execute("UPDATE workflow_defs SET selected=1 WHERE id=?", (nxt[0]["id"],))
    return {"ok": True, "deleted": flow_id}


def reset_flow() -> dict:
    init_workflow_table()
    db.execute("DELETE FROM workflow_defs")
    return dict(DEFAULT_FLOW)


def validate_flow(flow: dict) -> list[str]:
    errors = []
    nodes = flow.get("nodes") or []
    edges = flow.get("edges") or []
    triggers = [n for n in nodes if n.get("type") == "trigger"]
    if len(triggers) != 1:
        errors.append(f"必须有且仅有 1 个触发节点（当前 {len(triggers)} 个）")
    ids = {n.get("id") for n in nodes}
    for n in nodes:
        if not n.get("id"):
            errors.append("存在缺少 id 的节点")
        if n.get("type") not in ("trigger", "condition", "action"):
            errors.append(f"节点 {n.get('id')} 类型不支持：{n.get('type')}")
        if n.get("type") == "condition" and not n.get("field"):
            errors.append(f"条件节点 {n.get('id')} 缺少判断字段")
        if n.get("type") == "action" and not (n.get("action") or n.get("label")):
            errors.append(f"动作节点 {n.get('id')} 缺少动作标识")
    # 已知字段/动作之外的自定义节点：允许（求值时按未识别处理并提示）
    for e in edges:
        if e.get("source") not in ids or e.get("target") not in ids:
            errors.append(f"边 {e.get('id')} 连接了不存在的节点")
    return errors


def _match(facts: dict, node: dict) -> tuple[bool, str]:
    """返回 (是否命中, 提示)。未知字段/非数值比较返回 False 并提示。"""
    field, op, value = node.get("field"), node.get("op"), node.get("value")
    if field not in CONDITION_FIELDS:
        return False, f"自定义字段「{field}」无对应事实数据，按否处理"
    actual = facts.get(field)
    if field == "scene_minor":
        return actual in (value or []), ""
    if field == "risk_signals":
        return bool(set(value or []) & set(actual or [])), ""
    if field == "risk_level":
        return str(actual or "") == str(value or ""), ""
    try:
        a, v = float(actual), float(value)
    except (TypeError, ValueError):
        return False, f"字段「{field}」当前值无法比较，按否处理"
    return {"<": a < v, "<=": a <= v, ">": a > v, ">=": a >= v, "==": a == v}.get(op, False), ""


def evaluate(flow: dict, facts: dict) -> dict:
    """从触发节点求值：返回命中路径、启用的动作与逐步 trace。"""
    nodes = {n["id"]: n for n in (flow.get("nodes") or []) if n.get("id")}
    edges = flow.get("edges") or []
    out_edges = {}
    for e in edges:
        out_edges.setdefault(e.get("source"), []).append(e)

    trigger = next((n for n in nodes.values() if n.get("type") == "trigger"), None)
    if not trigger:
        return {"path": [], "actions": {}, "trace": [], "error": "无触发节点"}

    actions, path, trace = {}, [], []
    visited, stack, steps = set(), [trigger["id"]], 0
    while stack and steps < 50:
        steps += 1
        nid = stack.pop(0)
        if nid in visited or nid not in nodes:
            continue
        visited.add(nid)
        node = nodes[nid]
        path.append(nid)
        if node.get("type") == "action":
            act = node.get("action") or "custom"
            actions[act] = ACTION_LABELS.get(act) or (node.get("label") or "自定义动作")
            trace.append({"node": nid, "label": node.get("label"), "result": "执行"})
            for e in out_edges.get(nid, []):
                stack.append(e.get("target"))
        elif node.get("type") == "condition":
            ok, note = _match(facts, node)
            trace.append({"node": nid, "label": node.get("label"),
                          "result": "是" if ok else "否", **({"note": note} if note else {})})
            for e in out_edges.get(nid, []):
                if (e.get("label") or "是") == ("是" if ok else "否"):
                    stack.append(e.get("target"))
        else:  # trigger
            trace.append({"node": nid, "label": node.get("label"), "result": "触发"})
            for e in out_edges.get(nid, []):
                stack.append(e.get("target"))

    return {"path": path, "actions": actions, "trace": trace,
            "labels": {nid: nodes[nid].get("label") for nid in path}}


# ─── AI 自然语言生成流程 ────────────────────────────────────

AI_FLOW_SYSTEM = """你是美妆电商客服的处置流程设计专家。根据用户的自然语言描述，生成一个可视化处置流程。
只输出 JSON（不要其它文字），格式：
{"name": "流程名",
 "nodes": [
   {"id": "start", "type": "trigger", "label": "买家进线", "x": 60, "y": 240},
   {"id": "c1", "type": "condition", "label": "情绪分 < 0.35", "field": "emotion_score", "op": "<", "value": 0.35, "x": 300, "y": 120},
   {"id": "a1", "type": "action", "label": "升级主管", "action": "escalate", "x": 540, "y": 120}
 ],
 "edges": [{"id": "e1", "source": "start", "target": "c1"},
           {"id": "e2", "source": "c1", "target": "a1", "label": "是"}]}

可用条件字段：emotion_score（情绪分，0-1）/ scene_minor（场景小类，in 数组）/ risk_score（升级风险分 0-100）/ risk_level（低/中/高）/ risk_signals（风险信号名，in 数组）
可用动作：reply 情绪自适应回复 / ticket 工单预填 / law 法规登记 / escalate 升级主管 / human 转人工 / qa 质检记录；也允许自定义动作（action 填自定义标识，label 填中文名）
硬性要求：
1) 有且仅有 1 个 trigger 节点；2) 每个 condition 节点的「是」「否」两个分支都必须连边；
3) 边从 condition 节点出发时必须带 label（是/否）；4) 节点 id 用简短英文，x/y 按 260/130 递减排布；
5) 流程要逻辑自洽：从触发出发能到达至少一个动作节点。"""

# Mock 模式的关键词兜底（离线也可演示"生成"）
_AI_KEYWORD_NODES = [
    (("过敏", "不良反应", "就医", "红肿"), "law", "法规登记（不良反应）"),
    (("投诉", "12315", "维权", "曝光", "工商", "升级", "主管"), "escalate", "升级主管"),
    (("退款", "退货", "补发", "换货"), "ticket", "工单预填"),
    (("转人工", "人工"), "human", "转人工"),
    (("质检", "复盘", "检查"), "qa", "质检记录"),
]


def ai_generate(prompt: str) -> dict:
    """自然语言 → 处置流程。无 Key 时按关键词生成简化流程（明确标注）。"""
    if use_mock():
        nodes = [{"id": "start", "type": "trigger", "label": "买家进线", "x": 60, "y": 240}]
        edges, x = [], 300
        for keywords, action, label in _AI_KEYWORD_NODES:
            if any(k in prompt for k in keywords):
                aid = f"a_{action}"
                nodes.append({"id": aid, "type": "action", "label": label, "action": action,
                              "x": x, "y": 240})
                edges.append({"id": f"e_{action}", "source": "start", "target": aid})
                x += 260
        if len(nodes) == 1:
            nodes.append({"id": "a_reply", "type": "action", "label": "情绪自适应回复",
                          "action": "reply", "x": 300, "y": 240})
            edges.append({"id": "e_reply", "source": "start", "target": "a_reply"})
        flow = {"name": f"AI 生成（关键词兜底）：{prompt[:16]}", "nodes": nodes, "edges": edges}
        return {"ok": True, "flow": flow, "mock": True,
                "note": "Mock 模式：按关键词生成的简化流程，接入 Key 后为 LLM 完整生成"}

    out = chat_json(AI_FLOW_SYSTEM, prompt, tier="main", temperature=0.3, max_tokens=1800)
    flow = out if isinstance(out, dict) and out.get("nodes") else None
    if not flow:
        return {"ok": False, "error": "AI 未返回有效流程，请补充描述后重试"}
    # 规范化：补 id/x/y
    for i, n in enumerate(flow.get("nodes") or []):
        n.setdefault("id", f"n{i}")
        n.setdefault("type", "action")
        n.setdefault("x", 60 + (i % 5) * 260)
        n.setdefault("y", 60 + (i // 5) * 130)
    for i, e in enumerate(flow.get("edges") or []):
        e.setdefault("id", f"e{i}")
    errors = validate_flow(flow)
    if errors:
        return {"ok": False, "error": "；".join(errors[:3]), "flow": flow}
    return {"ok": True, "flow": flow}
