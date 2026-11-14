"""本地候选回复：模板加载 / 槽位 / 排序 / 路由（0 token）。

P0 目标：在 <100ms 内给出 Top-3 本店素材，带来源、匹配度、缺失槽位；
低置信/高风险不硬推，交给云端或澄清。
"""
import json
import math
import re
import time
from collections import Counter
from pathlib import Path

from . import db, guardrail, sentiment, trajectory

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
HISTORY_FILE = DATA_DIR / "reply_templates.json"
CURATED_FILE = DATA_DIR / "curated_templates.json"

OPTIONAL_SLOTS = {"快递公司", "物流节点", "预计时效", "日期"}
PLACEHOLDER = re.compile(r"\{([^}]+)\}")

_metrics = {"local": 0, "cloud": 0, "clarify": 0}
_templates_cache = {"ts": 0.0, "items": []}


def _bigrams(text: str) -> Counter:
    text = re.sub(r"\s+", "", text or "")
    text = re.sub(r"[，。！？、；：,.!?;:~…（）()【】\[\]\"'“”‘’]", "", text)
    if len(text) < 2:
        return Counter([text]) if text else Counter()
    return Counter(text[i:i + 2] for i in range(len(text) - 1))


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _load_json(path: Path) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def reload_templates():
    items = []
    for t in _load_json(HISTORY_FILE) + _load_json(CURATED_FILE):
        if not isinstance(t, dict) or not t.get("text"):
            continue
        t = dict(t)
        t.setdefault("source", "history")
        t.setdefault("required_slots", [])
        t.setdefault("optional_slots", [])
        t.setdefault("scene_minor", "")
        t.setdefault("scene_major", "")
        t.setdefault("stage", "通用")
        t.setdefault("adoption", 0)
        t["_vec"] = _bigrams(t["text"])
        items.append(t)
    _templates_cache["items"] = items
    _templates_cache["ts"] = time.time()
    return items


def templates() -> list[dict]:
    if not _templates_cache["items"]:
        reload_templates()
    return _templates_cache["items"]


def extract_slots(traj: dict) -> dict:
    """从轨迹事实抽取可填槽位（只取事实，不猜）。"""
    slots = {}
    orders = traj.get("current_orders") or traj.get("buyer_overview", {}).get("orders", [])
    order = orders[0] if orders else {}
    for key, label in (("order_id", "订单号"), ("tracking_no", "物流单号"),
                       ("courier", "快递公司"), ("product_name", "商品")):
        if order.get(key):
            slots[label] = str(order[key])
    paid = order.get("paid_amount")
    if paid is not None:
        try:
            val = float(paid)
            slots["金额"] = str(int(val)) if val == int(val) else f"{val:.2f}"
        except (TypeError, ValueError):
            pass
    m = re.search(r"#\d{1,3}", str(order.get("product_name") or ""))
    if m:
        slots["色号"] = m.group(0)
    for t in traj.get("current_tickets", []):
        d = t.get("detail") or {}
        if d.get("产品批次号"):
            slots["批次号"] = str(d["产品批次号"])
            break
    for candidate in (order.get("shipped_at"), order.get("paid_at")):
        if candidate:
            slots["日期"] = str(candidate)[:10]
            break
    if traj.get("buyer_nick"):
        slots["买家"] = traj["buyer_nick"]
    return slots


def stage_of(messages: list[dict]) -> str:
    agent = [m for m in messages if m.get("role") == "客服" and m.get("text")]
    buyer = [m for m in messages if m.get("role") == "买家" and m.get("text")]
    if not agent:
        return "首响"
    last_agent = agent[-1]["text"]
    last_buyer = buyer[-1]["text"] if buyer else ""
    if last_buyer and re.match(r"^(好的|好|嗯嗯|嗯|收到|谢谢|行|可以|没问题)", last_buyer) \
            and not re.search(r"[?？]", last_buyer):
        return "收尾"
    if re.search(r"拍|图|照片|底标|核实|提供|确认一下", last_agent + last_buyer):
        return "核实"
    if re.search(r"小时|工作日|明天|今天|尽快|第一时间", last_agent):
        return "承诺"
    if re.search(r"换货|退款|补发|工单|打款|退货", last_agent):
        return "方案"
    if re.search(r"祝|后续|谢谢|没问题|辛苦", last_agent):
        return "收尾"
    return "通用"


def _query_text(messages: list[dict], scene_major: str, scene_minor: str) -> str:
    buyer = [m["text"] for m in messages if m.get("role") == "买家" and m.get("text")]
    return f"{scene_major} {scene_minor} " + " ".join(buyer[-3:])


def _score(t: dict, q_vec: Counter, scene_major: str, scene_minor: str, stage: str,
           slots: dict, known_ids: set) -> float:
    s = _cosine(q_vec, t["_vec"])
    if scene_minor and t.get("scene_minor") == scene_minor:
        s += 0.35
    elif scene_major and t.get("scene_major") == scene_major:
        s += 0.15
    elif t.get("source") != "curated":
        s -= 0.08  # 不同大类的历史模板降权，避免"加急"串到"退款"场景
    if stage and t.get("stage") == stage:
        s += 0.15
    required = t.get("required_slots") or []
    if required:
        got = sum(1 for r in required if r in slots)
        s += 0.12 * (got / len(required))
    if t.get("source") == "curated":
        s += 0.05
    s += min(float(t.get("adoption") or 0), 5) * 0.01
    return s


def _fill(t: dict, slots: dict) -> tuple[str, list[str]]:
    """按句/分句填槽：可选槽缺失删整句，必填槽缺失标注 …。"""
    text = t["text"]
    optional = set(t.get("optional_slots") or OPTIONAL_SLOTS)
    missing = []
    parts = re.split(r"([，。；！？])", text)
    out = []
    for i in range(0, len(parts), 2):
        clause = parts[i]
        sep = parts[i + 1] if i + 1 < len(parts) else ""
        if not clause.strip():
            continue
        drop = False
        for name in PLACEHOLDER.findall(clause):
            if name in slots:
                clause = clause.replace("{" + name + "}", str(slots[name]))
            elif name in optional:
                drop = True  # 可选槽缺失 → 整句删掉，不留下"目前，预计送达"
            else:
                missing.append(name)
                clause = clause.replace("{" + name + "}", "…")
        if not drop:
            out.append(clause + sep)
    text = "".join(out)
    text = re.sub(r"[，。；、]{2,}", "，", text)
    text = re.sub(r"([，。；])[，。；]", r"\1", text).strip()
    if not text:
        text = t["text"]
    return text, missing


def _known_ids(traj: dict) -> set:
    ids = set()
    for o in (traj.get("current_orders", [])
              + traj.get("buyer_overview", {}).get("orders", [])):
        for k in ("order_id", "tracking_no"):
            if o.get(k):
                ids.add(str(o[k]))
    for t in (traj.get("current_tickets", [])
              + traj.get("buyer_overview", {}).get("tickets", [])):
        if t.get("ticket_id"):
            ids.add(str(t["ticket_id"]))
    return ids


def _route(items: list[dict], risk_level: int, emotion: str,
           irony: bool) -> tuple[str, str]:
    if risk_level >= 2:
        return "cloud", "高风险/不良反应，需云端增强"
    if emotion == "愤怒":
        return "cloud", "情绪激烈，需云端增强"
    if irony:
        return "cloud", "疑似反讽/隐含不满，需云端复核"
    if not items:
        return "clarify", "无匹配素材，建议先澄清问题"
    if any(it["missing"] for it in items):
        return "clarify", "缺少关键信息（如订单号/物流单号），建议先补充"
    return "local", "本地可发"


def suggest(session_id: str, upto_seq: int | None = None) -> dict:
    """本地候选：Top-3 + 槽位 + 路由。0 token。"""
    t0 = time.perf_counter()
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        return {"error": traj["error"], "items": [], "route": "clarify"}
    messages = trajectory.get_messages(session_id)
    # 默认针对"最后一条买家消息"给建议（即使会话已回复，也能看当时该怎么回）
    if upto_seq is None:
        buyers = [m for m in messages if m.get("role") == "买家" and m.get("text")]
        if buyers:
            upto_seq = buyers[-1]["seq"]
    if upto_seq is not None:
        messages = [m for m in messages if m["seq"] <= upto_seq]
    local = sentiment.analyze_messages(messages)
    scene_major = traj["session"].get("scene_major") or ""
    scene_minor = traj["session"].get("scene_minor") or ""
    risk_level = traj.get("risk_level", 0)
    stage = stage_of(messages)
    slots = extract_slots(traj)
    q_vec = _bigrams(_query_text(messages, scene_major, scene_minor))
    known = _known_ids(traj)

    scored = []
    for t in templates():
        if stage == "收尾" and t.get("stage") != "收尾":
            continue  # 买家已在收尾，不再推"方案/核实"类素材
        if risk_level >= 2 and t.get("stage") == "收尾":
            continue  # 高风险会话不推寒暄收尾，优先核实/方案或云端
        s = _score(t, q_vec, scene_major, scene_minor, stage, slots, known)
        if s < 0.05:
            continue
        text, missing = _fill(t, slots)
        # 护栏：医疗宣称/绝对化/虚构单号 + 数字溯源
        if guardrail.check_reply(text, known)["hits"]:
            continue
        facts = trajectory.grounding_facts(traj, messages)
        if not guardrail.check_grounding(text, [t["text"], facts])["passed"]:
            continue
        scored.append({
            "template_id": t.get("id"),
            "text": text,
            "source": "本店历史回复" if t.get("source") != "curated" else "本店话术库",
            "match": round(s, 3),
            "missing": missing,
            "stage": t.get("stage"),
            "scene_major": t.get("scene_major"),
            "scene_minor": t.get("scene_minor"),
            "slots": {k: v for k, v in slots.items() if "{" + k + "}" in t["text"]},
            "sendable": not missing,
        })

    scored.sort(key=lambda x: -x["match"])
    items = scored[:3]
    buyer_text = " ".join(m["text"] for m in messages if m.get("role") == "买家")
    irony = bool(re.search(r"算了|行吧|随便吧|呵呵|真是谢谢|好棒哦", buyer_text))
    route, reason = _route(items, risk_level, local["emotion"], irony)
    _metrics[route] += 1

    return {
        "session_id": session_id,
        "items": items,
        "route": route,
        "reason": reason,
        "stage": stage,
        "scene": {"major": scene_major, "minor": scene_minor},
        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
    }


def routing_metrics() -> dict:
    total = sum(_metrics.values())
    return {**_metrics, "total": total,
            "cloud_ratio": round(_metrics["cloud"] / total, 3) if total else 0.0}
