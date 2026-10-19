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
        id INTEGER PRIMARY KEY CHECK (id = 1), name TEXT, flow TEXT,
        updated_at TEXT)""")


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
        if n.get("type") == "condition":
            if n.get("field") not in CONDITION_FIELDS:
                errors.append(f"条件节点 {n.get('id')} 的字段不支持：{n.get('field')}")
        if n.get("type") == "action" and n.get("action") not in ACTIONS:
            errors.append(f"动作节点 {n.get('id')} 的动作不支持：{n.get('action')}")
    for e in edges:
        if e.get("source") not in ids or e.get("target") not in ids:
            errors.append(f"边 {e.get('id')} 连接了不存在的节点")
    return errors


def save_flow(flow: dict) -> dict:
    init_workflow_table()
    errors = validate_flow(flow)
    if errors:
        return {"ok": False, "errors": errors}
    db.execute(
        "INSERT OR REPLACE INTO workflow_defs(id, name, flow, updated_at)"
        " VALUES (1,?,?,?)",
        (str(flow.get("name") or "自定义流程"), json.dumps(flow, ensure_ascii=False),
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    return {"ok": True, "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def get_flow() -> dict:
    init_workflow_table()
    rows = db.query("SELECT flow FROM workflow_defs WHERE id=1")
    if not rows:
        return dict(DEFAULT_FLOW)
    try:
        return json.loads(rows[0]["flow"])
    except json.JSONDecodeError:
        return dict(DEFAULT_FLOW)


def reset_flow() -> dict:
    init_workflow_table()
    db.execute("DELETE FROM workflow_defs WHERE id=1")
    return dict(DEFAULT_FLOW)


def _match(facts: dict, node: dict) -> bool:
    field, op, value = node.get("field"), node.get("op"), node.get("value")
    actual = facts.get(field)
    if field == "scene_minor":
        return actual in (value or [])
    if field == "risk_signals":
        return bool(set(value or []) & set(actual or []))
    if field == "risk_level":
        return str(actual or "") == str(value or "")
    try:
        a, v = float(actual), float(value)
    except (TypeError, ValueError):
        return False
    return {"<": a < v, "<=": a <= v, ">": a > v, ">=": a >= v, "==": a == v}.get(op, False)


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
            actions[node.get("action")] = ACTION_LABELS.get(node.get("action"), node.get("label"))
            trace.append({"node": nid, "label": node.get("label"), "result": "执行"})
            for e in out_edges.get(nid, []):
                stack.append(e.get("target"))
        elif node.get("type") == "condition":
            ok = _match(facts, node)
            trace.append({"node": nid, "label": node.get("label"),
                          "result": "是" if ok else "否"})
            for e in out_edges.get(nid, []):
                if (e.get("label") or "是") == ("是" if ok else "否"):
                    stack.append(e.get("target"))
        else:  # trigger
            trace.append({"node": nid, "label": node.get("label"), "result": "触发"})
            for e in out_edges.get(nid, []):
                stack.append(e.get("target"))

    return {"path": path, "actions": actions, "trace": trace,
            "labels": {nid: nodes[nid].get("label") for nid in path}}
