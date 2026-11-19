"""本地候选回复：模板加载 / 槽位 / 排序 / 路由（0 token）。

P0 目标：在 <100ms 内给出 Top-3 本店素材，带来源、匹配度、缺失槽位；
低置信/高风险不硬推，交给云端或澄清。
"""
import json
import math
import os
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
GENERIC_PATTERN = re.compile(
    r"^(好的|好嘞|收到|亲亲|感谢您的理解|祝您|后续有任何问题|还有其他可以帮您|稍等|马上为您查询)"
)


def _is_generic(t: dict) -> bool:
    """低信息量寒暄/收尾模板：没有槽位、很短、以套话开头。"""
    if t.get("required_slots"):
        return False
    text = t.get("text") or ""
    if len(text) > 42:
        return False
    return bool(GENERIC_PATTERN.search(text)) or text.count("亲") >= 2


NEED_KEYWORDS = (
    "优惠券", "满减", "赠品", "小样", "尾款", "定金", "发货", "单号",
    "物流", "签收", "退款", "到账", "色号", "换货", "补发", "少件",
    "漏发", "破损", "过敏", "价保", "补差", "改地址", "拦截", "发票",
    "催", "加急", "正品", "批次",
)


def _keyword_bonus(target_text: str, template_text: str) -> float:
    """买家这句话里的具体诉求词，模板里也出现 → 说明它在回答同一件事。"""
    target = target_text or ""
    text = template_text or ""
    hits = sum(1 for w in NEED_KEYWORDS if w in target and w in text)
    return min(hits * 0.12, 0.36)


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


MISSING_ITEM_PATTERNS = (
    re.compile(r"(?:少了|少发|漏发|缺少|缺|没有|没收到)([^，。！？；\s]{1,20})"),
    re.compile(r"(?:赠品?|赠)([^，。！？；\s]{1,20})"),
)


def _extract_missing_item(messages: list[dict] | None) -> str:
    """从买家话里抽取“少/漏/缺”的具体物品，供漏发类模板填槽。"""
    texts = [m.get("text") or "" for m in (messages or [])
             if m.get("role") == "买家" and m.get("text")]
    for text in reversed(texts[-4:]):
        for pat in MISSING_ITEM_PATTERNS:
            m = pat.search(text)
            if not m:
                continue
            item = m.group(1).strip()
            item = re.sub(r"^(了|的|个|件|瓶|支|盒|包|些|点)", "", item)
            item = re.sub(r"(了|的|吗|呢|呀|啊|哦|哈)+$", "", item)
            if len(item) >= 2 and item not in ("东西", "商品", "货"):
                return item
    return ""


def extract_slots(traj: dict, messages: list[dict] | None = None) -> dict:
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
    missing_item = _extract_missing_item(messages)
    if missing_item or slots.get("商品"):
        slots["缺失商品"] = missing_item or slots.get("商品")
    return slots


CLOSING_PREFIX = re.compile(
    r"^(好的|好嘞|好滴|好|嗯嗯|嗯|哦|噢|行|可以|没问题|收到|谢谢|感谢|"
    r"太好了|到了|刚看到|哈哈|emmm|那个|效率|好捏)"
)
CLOSING_PHRASES = (
    "谢谢", "感谢", "太好了", "挺快", "辛苦", "麻烦", "帮大忙",
    "我看看", "试试", "知道了", "明白", "ok", "OK", "到了", "好的", "行吧",
)
NON_CLOSING = (
    "退款", "退货", "退钱", "退差", "退运费", "申请退", "帮我退", "能退",
    "退吧", "退掉", "赔", "投诉", "举报", "12315", "差评", "太差", "太低",
    "垃圾", "恶心", "无语", "必须", "说法", "什么时候", "多久", "为什么",
    "怎么", "哪", "吗", "尽快", "加急", "催", "没收到", "没到", "未收到",
    "没发货", "少一", "少发", "少件", "漏发", "错发", "错", "破", "坏",
    "过敏", "红", "肿", "痛", "痒", "痘", "不行", "不要", "取消", "改地址",
    "补发", "补差", "补偿", "发票", "价保", "在吗", "随便", "反正", "要定",
    "瞧", "？", "?",
)


def _is_closing_ack(text: str) -> bool:
    """买家已经在收尾/确认，不需要再推回复素材。"""
    t = (text or "").strip()
    if not t or len(t) > 32:
        return False
    # “不错/差不多”里的“错/多”不是售后诉求
    probe = t.replace("不错", "").replace("差不多", "")
    if any(w in probe for w in NON_CLOSING):
        return False
    if CLOSING_PREFIX.match(probe):
        return True
    return any(w in probe for w in CLOSING_PHRASES)


GREETING_RE = re.compile(
    r"^(在吗|在么|你好|您好|有人吗|哈喽|hello|hi)[啊呀呢哦~!！。？?\s]*$",
    re.I,
)


def _is_greeting(text: str) -> bool:
    return bool(GREETING_RE.match((text or "").strip()))


def stage_of(messages: list[dict]) -> str:
    agent = [m for m in messages if m.get("role") == "客服" and m.get("text")]
    buyer = [m for m in messages if m.get("role") == "买家" and m.get("text")]
    if not agent:
        return "首响"
    last_agent = agent[-1]["text"]
    last_buyer = buyer[-1]["text"] if buyer else ""
    if _is_closing_ack(last_buyer):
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
           slots: dict, known_ids: set, generic: bool = False) -> float:
    s = _cosine(q_vec, t["_vec"])
    if scene_minor and t.get("scene_minor") == scene_minor:
        s += 0.45  # 精确小类优先于只匹配大类
    elif scene_major and t.get("scene_major") == scene_major:
        s += 0.15
    elif t.get("source") != "curated":
        s -= 0.08  # 不同大类的历史模板降权，避免"加急"串到"退款"场景
    if stage and t.get("stage") == stage:
        s += 0.15
    required = t.get("required_slots") or []
    if required:
        got = sum(1 for r in required if r in slots)
        s += 0.18 * (got / len(required))
        s += 0.02 * got  # 能落到具体订单/物流的素材优先
    if t.get("source") == "curated":
        s += 0.06
    if generic:
        # 收尾/首响阶段寒暄是合理的；有实质诉求的阶段已在 suggest() 中过滤
        s -= 0.02 if stage in ("首响", "收尾") else 0.18
    else:
        s += min(float(t.get("source_count") or 0), 10) * 0.003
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


def _env_flag(name: str) -> bool:
    """环境变量开关（与 config.py 的 LLM_MOCK 同款语义）。"""
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def _apply_decision(session_id, target, items, traj, messages, slots, route, reason,
                    skip_decision=False):
    """决策模型细化灰区。返回 None = 不改动，调用方保持原路由。

    三道保护，任何一道不过就直接放弃：
      1. DECISION_PROVIDER 未设或为 rule → 不启用（默认行为与接入前完全一致）
      2. 原路由是 cloud → 硬规则命中，模型无权改写（契约红线）
      3. skip_decision → 收尾等轻决策场景，不值得为它多花一次前向
      4. 决策模型抛任何异常 → 静默放行，绝不影响主链路
    """
    if skip_decision:
        return None
    if os.getenv("DECISION_PROVIDER", "rule").strip().lower() == "rule":
        return None
    if route == "cloud":
        return None
    try:
        from . import decision
        out = decision.decide(session_id, target, items, traj, messages, slots)
        # 模型没跑成（降级）时保持宿主自己的原路由，不采信回落结果
        if out.get("degraded"):
            return None
        new_route = out.get("route")
        if new_route not in ("local", "clarify"):
            return None
        return {"route": new_route,
                "reason": f"{reason}｜决策模型：{out.get('notes', '')}"[:200],
                "decision": out}
    except Exception:
        return None


def _pack_item(t: dict, slots: dict, known: set) -> dict | None:
    """把一条模板打成前端 item；过不了护栏返回 None。

    收尾分支与正常候选分支共用它，保证两条路出来的 item 形状一致，
    否则前端要写两套渲染逻辑。
    """
    text, missing = _fill(t, slots)
    if guardrail.check_reply(text, known)["hits"]:
        return None
    if not guardrail.check_grounding(text, [t.get("text", "")])["passed"]:
        return None
    matched = {
        "scene": False,
        "stage": True,
        "slots": [k for k in slots if "{" + k + "}" in t.get("text", "")],
        "text_sim": 0.0,
    }
    return {
        "template_id": t.get("id"),
        "text": text,
        "source": _source_label(t),
        "source_detail": {
            "kind": t.get("source") or "history",
            "count": int(t.get("source_count") or 0),
            "examples": (t.get("example_sessions") or [])[:2],
        },
        "match": 1.0,
        "matched": matched,
        "why": "收尾结束语（平台要求以客服末句结束）",
        "generic": _is_generic(t),
        "missing": missing,
        "stage": t.get("stage"),
        "scene_major": t.get("scene_major"),
        "scene_minor": t.get("scene_minor"),
        "slots": {k: v for k, v in slots.items() if "{" + k + "}" in t.get("text", "")},
        "sendable": not missing,
    }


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


def _msg_ref(m: dict | None) -> dict | None:
    if not m:
        return None
    return {"seq": m.get("seq"), "text": m.get("text") or "",
            "sent_at": m.get("sent_at") or ""}


def _source_label(t: dict) -> str:
    return "本店话术库" if t.get("source") == "curated" else "本店历史回复"


def _why_label(t: dict, matched: dict, stage: str) -> str:
    parts = []
    if matched.get("scene"):
        parts.append("场景匹配")
    if matched.get("stage"):
        parts.append(f"阶段匹配（{stage}）")
    if matched.get("slots"):
        parts.append("已填 " + "、".join(matched["slots"]))
    if t.get("source") == "curated":
        parts.append("人工精修")
    elif t.get("source_count"):
        parts.append(f"本店用过 {t['source_count']} 次")
    return " · ".join(parts) or "文本相似"


def suggest(session_id: str, upto_seq: int | None = None) -> dict:
    """本地候选：只针对“当前待回复的买家消息”，Top-3 + 槽位 + 路由。0 token。

    关键区别：
    - 实时（upto_seq=None）：找最后一条客服消息之后的买家消息；没有则 handled。
    - 回放（upto_seq=N）：找 N 之前最后一条买家消息，还原当时可见上下文。
    """
    t0 = time.perf_counter()
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        return {"error": traj["error"], "items": [], "route": "handled",
                "status": "empty", "reason": "会话不存在"}
    messages_all = trajectory.get_messages(session_id)
    scene_major = traj["session"].get("scene_major") or ""
    scene_minor = traj["session"].get("scene_minor") or ""
    last_agent_all = next(
        (m for m in reversed(messages_all)
         if m.get("role") == "客服" and m.get("text")), None)

    if upto_seq is not None:
        scoped = [m for m in messages_all if m["seq"] <= upto_seq]
        buyers = [m for m in scoped if m.get("role") == "买家" and m.get("text")]
        target = buyers[-1] if buyers else None
        if target is None:
            return {"session_id": session_id, "status": "empty", "route": "handled",
                    "items": [], "reason": "回放点尚无买家消息",
                    "scene": {"major": scene_major, "minor": scene_minor},
                    "stage": stage_of(scoped), "target": None,
                    "last_agent": _msg_ref(last_agent_all),
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        status = "replay"
    else:
        last_agent_seq = last_agent_all["seq"] if last_agent_all else None
        buyers = [m for m in messages_all if m.get("role") == "买家" and m.get("text")
                  and (last_agent_seq is None or m["seq"] > last_agent_seq)]
        target = buyers[-1] if buyers else None
        if target is None:
            last_buyer = next(
                (m for m in reversed(messages_all)
                 if m.get("role") == "买家" and m.get("text")), None)
            return {"session_id": session_id, "status": "handled", "route": "handled",
                    "items": [], "reason": "会话已回复，无待处理买家消息",
                    "scene": {"major": scene_major, "minor": scene_minor},
                    "stage": stage_of(messages_all), "target": _msg_ref(last_buyer),
                    "last_agent": _msg_ref(last_agent_all),
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
        status = "pending"

    messages = [m for m in messages_all if m["seq"] <= target["seq"]]
    last_agent = next(
        (m for m in reversed(messages)
         if m.get("role") == "客服" and m.get("text")), None)
    # 买家最后一句是“好的/谢谢/收到”这类收尾确认。
    # 曾经这里直接返回 handled + 空 items，理由是"不用再回"。但电商平台要求
    # 会话必须以客服最后一句结束，所以正确做法是推一句结束语，而不是教客服别回。
    # 收尾是低频轻决策：8 条收尾模板跨 8 个场景，余弦相似度分不出高下（同一类
    # "库外场景高置信选通用模板"的问题），所以不调决策模型、只推候选，由客服按
    # 当下情境挑。skip_decision 让 HybridProvider 也跳过前向，省 300-600ms。
    if last_agent and _is_closing_ack(target.get("text")):
        closings = [t for t in templates() if t.get("stage") == "收尾"]
        known = _known_ids(traj)
        items = [it for it in (_pack_item(t, {}, known) for t in closings[:4]) if it]
        return {"session_id": session_id, "status": "closing", "route": "local",
                "mode": "replay" if upto_seq is not None else "live",
                "skip_decision": True,
                "items": items,
                "reason": "买家已确认收尾，平台要求以客服末句结束，请选一句结束语",
                "scene": {"major": scene_major, "minor": scene_minor},
                "stage": "收尾", "target": _msg_ref(target),
                "last_agent": _msg_ref(last_agent),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 2)}
    local = sentiment.analyze_messages(messages)
    risk_level = traj.get("risk_level", 0)
    stage = stage_of(messages)
    slots = extract_slots(traj, messages)
    q_vec = _bigrams(_query_text(messages, scene_major, scene_minor))
    known = _known_ids(traj)
    greeting_only = stage == "首响" and _is_greeting(target.get("text"))

    scored = []
    for t in templates():
        if greeting_only and t.get("stage") != "首响":
            continue  # 买家只发了“在吗/你好”，先问候探询，不急着推具体商品
        if stage == "收尾" and t.get("stage") != "收尾":
            continue  # 买家已在收尾，不再推"方案/核实"类素材
        if risk_level >= 2 and t.get("stage") == "收尾":
            continue  # 高风险会话不推寒暄收尾，优先核实/方案或云端
        generic = _is_generic(t)
        if generic and stage in ("核实", "方案", "承诺"):
            continue  # 有实质诉求时，不拿"好的亲/稍等"占位
        s = _score(t, q_vec, scene_major, scene_minor, stage, slots, known, generic)
        s += _keyword_bonus(target.get("text", ""), t.get("text", ""))
        if s < 0.05:
            continue
        text, missing = _fill(t, slots)
        # 护栏：医疗宣称/绝对化/虚构单号 + 数字溯源
        if guardrail.check_reply(text, known)["hits"]:
            continue
        facts = trajectory.grounding_facts(traj, messages)
        if not guardrail.check_grounding(text, [t["text"], facts])["passed"]:
            continue
        filled_slots = [k for k in slots if "{" + k + "}" in t["text"]]
        matched = {
            "scene": bool(scene_minor and t.get("scene_minor") == scene_minor)
                     or bool(scene_major and t.get("scene_major") == scene_major),
            "stage": bool(stage and t.get("stage") == stage),
            "slots": filled_slots,
            "text_sim": round(_cosine(q_vec, t["_vec"]), 3),
        }
        scored.append({
            "template_id": t.get("id"),
            "text": text,
            "source": _source_label(t),
            "source_detail": {
                "kind": t.get("source") or "history",
                "count": int(t.get("source_count") or 0),
                "examples": (t.get("example_sessions") or [])[:2],
            },
            "match": round(s, 3),
            "matched": matched,
            "why": _why_label(t, matched, stage),
            "generic": generic,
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

    # 覆盖率感知路由：会话场景在本店语料里没有任何对应模板时，本地候选本质是
    # "拿通用话术碰运气"。实测这种情况下决策模型会以 0.7-0.96 的高置信选中
    # 同一句通用模板（"好的亲，马上为您查询"），abstain 阈值完全失效——而决赛
    # 换新数据集时必然出现训练时没见过的场景。
    # 因此场景零覆盖时直接走澄清/云端，不把高置信当依据。
    # 可用 SUGGEST_NO_COVERAGE_GUARD=1 关掉（A/B 用）。
    coverage = sum(1 for t in templates() if t.get("scene_minor") == scene_minor)
    if (scene_minor and coverage == 0 and route == "local"
            and not _env_flag("SUGGEST_NO_COVERAGE_GUARD")):
        route = "clarify"
        reason = f"场景「{scene_minor}」在本店语料无覆盖，建议澄清或转云端"

    # 决策模型细化灰区：默认不启用；硬规则的 cloud 不被覆盖；任何异常静默放行。
    # 收尾阶段跳过：收尾模板跨多个场景、余弦相似度分不出高下，模型的排序没有
    # 信息量，只为它多花一次前向不值得。
    decision_info = _apply_decision(session_id, target, items, traj, messages,
                                    slots, route, reason,
                                    skip_decision=(stage == "收尾"))
    if decision_info:
        route = decision_info["route"]
        reason = decision_info["reason"]
    _metrics[route] += 1

    result = {
        "session_id": session_id,
        "status": status,
        "mode": "replay" if upto_seq is not None else "live",
        "target": _msg_ref(target),
        "last_agent": _msg_ref(last_agent),
        "items": items,
        "route": route,
        "reason": reason,
        "scene_coverage": coverage,
        "stage": stage,
        "scene": {"major": scene_major, "minor": scene_minor},
        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
    # 决策模型明细（含模型名/延迟/abstain），仅在启用时出现，便于 A/B 与灰度对比
    if decision_info:
        result["decision"] = decision_info["decision"]
    return result


def routing_metrics() -> dict:
    total = sum(_metrics.values())
    return {**_metrics, "total": total,
            "cloud_ratio": round(_metrics["cloud"] / total, 3) if total else 0.0}
