"""从官方聊天数据挖掘"买家消息 → 客服回复"模板（离线，一次性）。

用法（在 backend 目录）：
  python scripts/mine_templates.py
输出：backend/data/reply_templates.json
"""
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "data" / "reply_templates.json"
OPTIONAL_SLOTS = {"快递公司", "物流节点", "预计时效", "日期"}


def bigrams(text: str) -> Counter:
    text = re.sub(r"\s+", "", text or "")
    text = re.sub(r"[，。！？、；：,.!?;:~…（）()【】\[\]\"'“”‘’]", "", text)
    if len(text) < 2:
        return Counter([text]) if text else Counter()
    return Counter(text[i:i + 2] for i in range(len(text) - 1))


def cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def stage_of(text: str) -> str:
    if re.search(r"拍|图|照片|底标|核实|确认一下|提供", text):
        return "核实"
    if re.search(r"换货|退款|补发|工单|打款|退货", text):
        return "方案"
    if re.search(r"小时|工作日|明天|今天|尽快|第一时间", text):
        return "承诺"
    if re.search(r"祝|后续|谢谢|没问题|辛苦", text):
        return "收尾"
    return "通用"


def intent_of(scene_major: str, text: str) -> str:
    if re.search(r"退款|退钱|到账", text):
        return "退款"
    if re.search(r"补发|换货|错发|漏发", text):
        return "补发换货"
    if re.search(r"投诉|维权|12315|假货", text):
        return "投诉维权"
    if re.search(r"物流|快递|发货|签收", text):
        return "物流"
    return {"产品咨询": "咨询", "订单服务": "查询", "不良反应": "不良反应"}.get(
        scene_major, "其他")


def _facts_of(session_id: str, order: dict, ticket: dict, buyer_nick: str) -> list[tuple[str, str]]:
    facts = [("买家", buyer_nick or "")]
    if order:
        for label, key in (("订单号", "order_id"), ("物流单号", "tracking_no"),
                           ("商品", "product_name"), ("快递公司", "courier")):
            v = order.get(key)
            if v:
                facts.append((label, str(v)))
        paid = order.get("paid_amount")
        if paid is not None:
            facts.append(("金额", str(paid)))
            if float(paid) == int(float(paid)):
                facts.append(("金额", str(int(float(paid)))))
    detail = (ticket or {}).get("detail") or {}
    for label, key in (("批次号", "产品批次号"), ("物流节点", "物流节点"),
                       ("预计时效", "预计时效")):
        if detail.get(key):
            facts.append((label, str(detail[key])))
    return [(label, v) for label, v in facts if v and len(v) >= 2]


def templatize(text: str, facts: list[tuple[str, str]]) -> str:
    out = text
    for label, value in sorted(facts, key=lambda x: -len(x[1])):
        if value and value in out:
            out = out.replace(value, "{" + label + "}")
    # 通用单号
    out = re.sub(r"(?<![A-Za-z0-9])(?:SF|YT|ZT|YD|JD|KOC|TK)\d{8,}(?![A-Za-z0-9])",
                 "{物流单号}", out)
    out = re.sub(r"(?<!\d)\d{14,20}(?!\d)", "{订单号}", out)
    out = re.sub(r"¥\s*\d+(?:\.\d+)?", "{金额}", out)
    out = re.sub(r"(?<!\d)\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?(?!\d)", "{日期}", out)
    out = re.sub(r"(?<!\d)\d{1,2}月\d{1,2}日", "{日期}", out)
    out = re.sub(r"#\d{1,3}", "{色号}", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return out


def main():
    rows = db.query(
        "SELECT session_id, seq, role, text, scene_major, scene_minor FROM chat_messages"
        " WHERE text IS NOT NULL AND text != '' ORDER BY session_id, seq")
    by_session = defaultdict(list)
    for r in rows:
        by_session[r["session_id"]].append(r)

    orders = {r["session_id"]: r for r in db.query(
        "SELECT * FROM orders WHERE session_id IS NOT NULL")}
    tickets = {}
    for t in db.query("SELECT * FROM tickets WHERE session_id IS NOT NULL"):
        tickets.setdefault(t["session_id"], db.parse_ticket(t))
    nick = {r["session_id"]: r["buyer_nick"] for r in db.query(
        "SELECT session_id, buyer_nick FROM sessions")}

    pairs = []
    for sid, msgs in by_session.items():
        for i, m in enumerate(msgs):
            if m["role"] != "买家":
                continue
            for j in range(i + 1, min(i + 6, len(msgs))):
                if msgs[j]["role"] == "客服":
                    facts = _facts_of(sid, orders.get(sid), tickets.get(sid), nick.get(sid, ""))
                    tpl = templatize(msgs[j]["text"], facts)
                    pairs.append({
                        "session_id": sid,
                        "buyer": m["text"],
                        "reply": msgs[j]["text"],
                        "template": tpl,
                        "scene_major": m["scene_major"],
                        "scene_minor": m["scene_minor"],
                        "stage": stage_of(msgs[j]["text"]),
                    })
                    break

    # 聚类：同簇模板合并
    uniq = {}
    for p in pairs:
        if len(p["template"]) < 8 or len(p["template"]) > 140:
            continue
        uniq.setdefault(p["template"], {"template": p["template"], "count": 0,
                                        "scenes": Counter(), "sessions": [],
                                        "stage": p["stage"], "reply": p["reply"]})
        u = uniq[p["template"]]
        u["count"] += 1
        u["scenes"][(p["scene_major"], p["scene_minor"])] += 1
        if len(u["sessions"]) < 3:
            u["sessions"].append(p["session_id"])

    items = list(uniq.values())
    parent = list(range(len(items)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    vecs = [bigrams(it["template"]) for it in items]
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if cosine(vecs[i], vecs[j]) >= 0.75:
                union(i, j)

    clusters = defaultdict(list)
    for i in range(len(items)):
        clusters[find(i)].append(items[i])

    templates = []
    for idx, cluster in enumerate(
            sorted(clusters.values(), key=lambda c: -sum(x["count"] for x in c))):
        rep = max(cluster, key=lambda x: x["count"])
        scenes = Counter()
        sessions = []
        count = 0
        for x in cluster:
            scenes.update(x["scenes"])
            sessions.extend(x["sessions"])
            count += x["count"]
        major, minor = scenes.most_common(1)[0][0]
        placeholders = re.findall(r"\{([^}]+)\}", rep["template"])
        required = [p for p in dict.fromkeys(placeholders) if p not in OPTIONAL_SLOTS]
        optional = [p for p in dict.fromkeys(placeholders) if p in OPTIONAL_SLOTS]
        policy_refs = re.findall(r"价保|无理由|质保|7天|15天|30天|48小时", rep["template"])
        templates.append({
            "id": f"T{idx + 1:03d}",
            "text": rep["template"],
            "example_reply": rep["reply"],
            "scene_major": major,
            "scene_minor": minor,
            "intent": intent_of(major, rep["template"]),
            "stage": rep["stage"],
            "required_slots": required,
            "optional_slots": optional,
            "policy_refs": sorted(set(policy_refs)),
            "source": "history",
            "source_count": count,
            "example_sessions": list(dict.fromkeys(sessions))[:3],
            "last_verified": date.today().isoformat(),
            "adoption": 0,
        })

    OUT.write_text(json.dumps(templates, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"pairs={len(pairs)} unique={len(uniq)} clusters={len(templates)} -> {OUT}")
    print("top scenes:", Counter(t["scene_minor"] for t in templates).most_common(8))
    print("top 5 templates:")
    for t in templates[:5]:
        print(" ", t["id"], t["scene_minor"], t["stage"], t["text"][:50])


if __name__ == "__main__":
    main()
