"""案例记忆（长期记忆 v1）：把"已验证的处置方案"沉淀为可检索案例。

对标 Anthropic 智能体记忆架构（2026-11：记忆笔记 / 检索注入 / 复盘合并）：
- 会话内标记（salience）：客服把风险状态流转为「已验证」时，自动提炼一条案例记忆
- 检索注入：新会话命中同类场景 → 注入【本店历史处置经验（已验证）】
- 复盘（consolidation）：合并重复案例、累计命中次数

边界：只存"场景 → 处置方案"，不存买家个人特征（不画像消费者）；
处置路径来自行动日志与工单事实，不做推测。
"""
import json
import re
from datetime import datetime

from . import db, scene, sentiment, trajectory


def init_memory_tables():
    db.execute("""CREATE TABLE IF NOT EXISTS case_memories(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scene_minor TEXT, emotion TEXT, core_issue TEXT,
        resolution TEXT, source_session TEXT, verified INTEGER DEFAULT 1,
        hits INTEGER DEFAULT 0, created_at TEXT)""")


def _bigrams(text: str) -> set[str]:
    text = re.sub(r"\s+", "", text or "")
    return {text[i:i + 2] for i in range(len(text) - 1)} if len(text) >= 2 else set()


def _resolution_from_facts(session_id: str, traj: dict) -> str:
    """从行动日志/工单还原实际处置路径（只读事实，不推测）。"""
    parts = []
    for lg in db.query(
            "SELECT action_type, payload FROM action_logs WHERE session_id=? ORDER BY id",
            (session_id,)):
        try:
            p = json.loads(lg["payload"] or "{}")
        except (json.JSONDecodeError, TypeError):
            p = {}
        if lg["action_type"] == "ticket_submit":
            parts.append(f"提交{p.get('ticket_type') or '售后'}工单"
                         f"（{p.get('reason') or '售后处理'}）")
        elif lg["action_type"] == "escalate":
            parts.append(f"升级至{p.get('target') or '客诉主管'}")
    if not parts:
        tickets = traj.get("current_tickets", [])
        if tickets:
            t = tickets[0]
            parts.append(f"已有{t.get('ticket_type') or '售后'}工单"
                         f"（{t.get('status') or '处理中'}）")
    return " → ".join(parts) if parts else "人工跟进处理（未登记具体动作）"


def extract_case(session_id: str) -> dict:
    """从会话事实提炼一条案例（0 token）：场景 / 情绪 / 诉求摘录 / 处置路径。"""
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        return {}
    messages = trajectory.get_messages(session_id)
    local = sentiment.analyze_messages(messages)
    scene_pred = scene.classify_rule(scene.buyer_text_of(messages))
    # 核心诉求取"情绪最负面的一条买家消息"（通常是真正的投诉点），
    # 而不是最后一条（常是"好的，麻烦啦"这类收尾客套）
    by_seq = {m["seq"]: m["text"] for m in messages
              if m["role"] == "买家" and m.get("text")}
    if local["points"]:
        worst = min(local["points"],
                    key=lambda p: (p["score"], -len(by_seq.get(p["seq"], ""))))
        core_issue = by_seq.get(worst["seq"], "")
    else:
        core_issue = (messages[-1]["text"] if messages else "") or ""
    return {
        "scene_minor": scene_pred["minor"],
        "emotion": local["emotion"],
        "core_issue": core_issue[:60],
        "resolution": _resolution_from_facts(session_id, traj),
        "source_session": session_id,
    }


def record_case(case: dict) -> dict:
    """写入案例；同场景同处置路径视为重复，命中次数 +1（不重复膨胀）。"""
    if not case:
        return {"created": False}
    existing = db.query(
        "SELECT id, hits FROM case_memories WHERE scene_minor=? AND resolution=?"
        " ORDER BY id DESC LIMIT 1",
        (case["scene_minor"], case["resolution"]))
    if existing:
        db.execute("UPDATE case_memories SET hits=hits+1, verified=1 WHERE id=?",
                   (existing[0]["id"],))
        return {"created": False, "id": existing[0]["id"]}
    cid = db.execute(
        "INSERT INTO case_memories(scene_minor, emotion, core_issue, resolution,"
        " source_session, verified, hits, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (case["scene_minor"], case["emotion"], case["core_issue"],
         case["resolution"], case["source_session"], 1, 1,
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    return {"created": True, "id": cid}


def list_cases(scene_minor: str = "", limit: int = 10) -> dict:
    if scene_minor:
        rows = db.query(
            "SELECT * FROM case_memories WHERE scene_minor=?"
            " ORDER BY hits DESC, id DESC LIMIT ?", (scene_minor, limit))
    else:
        rows = db.query(
            "SELECT * FROM case_memories ORDER BY hits DESC, id DESC LIMIT ?",
            (limit,))
    return {"total": len(rows), "cases": rows}


def build_memory_context(scene_minor: str = "", buyer_text: str = "",
                         limit: int = 3) -> str:
    """检索已验证案例并生成 prompt 注入文本；无案例时返回空串。"""
    rows = db.query(
        "SELECT * FROM case_memories WHERE verified=1 ORDER BY hits DESC, id DESC")
    if not rows:
        return ""
    q = _bigrams(buyer_text)

    def score(r):
        s = 0.0
        if scene_minor and r["scene_minor"] == scene_minor:
            s += 3.0
        dg = _bigrams(r["core_issue"])
        if q and dg:
            s += len(q & dg) / max(1, len(q | dg)) * 2
        if s == 0:  # 无场景/文本相关性：不因历史命中次数而入选
            return 0.0
        return s + min(r["hits"] or 0, 3) * 0.3

    top = [r for r in rows if score(r) > 0]
    top = sorted(top, key=score, reverse=True)[:limit]
    if not top:
        return ""
    lines = ["【本店历史处置经验（已验证案例，仅供参考；需结合当前会话事实，"
             "不得照搬具体金额/时效承诺）】"]
    for i, r in enumerate(top, 1):
        lines.append(
            f"{i}. [{r['scene_minor']}·{r['emotion']}] 诉求：{r['core_issue']}"
            f"｜处置：{r['resolution']}")
    return "\n".join(lines)


def consolidate() -> dict:
    """复盘：合并"同场景 + 同处置路径"的重复案例，累计命中次数。"""
    rows = db.query("SELECT * FROM case_memories ORDER BY id")
    groups = {}
    for r in rows:
        groups.setdefault((r["scene_minor"], r["resolution"]), []).append(r)
    merged = 0
    for items in groups.values():
        if len(items) <= 1:
            continue
        keep = max(items, key=lambda x: ((x["verified"] or 0), (x["hits"] or 0), x["id"]))
        total_hits = sum(x["hits"] or 0 for x in items)
        db.execute("UPDATE case_memories SET hits=?, verified=1 WHERE id=?",
                   (total_hits, keep["id"]))
        for x in items:
            if x["id"] != keep["id"]:
                db.execute("DELETE FROM case_memories WHERE id=?", (x["id"],))
                merged += 1
    remaining = db.query("SELECT COUNT(*) n FROM case_memories")[0]["n"]
    return {"merged": merged, "remaining": remaining}


def memory_stats() -> dict:
    row = db.query(
        "SELECT COUNT(*) total, SUM(verified) verified, SUM(hits) hits"
        " FROM case_memories")[0]
    by_scene = db.query(
        "SELECT scene_minor, COUNT(*) n FROM case_memories"
        " GROUP BY scene_minor ORDER BY n DESC LIMIT 8")
    return {"total": row["total"] or 0, "verified": row["verified"] or 0,
            "hits": row["hits"] or 0, "by_scene": by_scene}


if __name__ == "__main__":
    import sys
    init_memory_tables()
    if "--seed" in sys.argv:
        # 从数据集里"工单已完成"的会话自举案例（演示/冷启动用）
        rows = db.query(
            "SELECT s.session_id, t.status FROM sessions s JOIN tickets t"
            " ON s.session_id=t.session_id WHERE (t.status LIKE '%完结%'"
            " OR t.status LIKE '%完成%' OR t.status LIKE '%关闭%')"
            " GROUP BY s.session_id LIMIT 8")
        n = 0
        for r in rows:
            case = extract_case(r["session_id"])
            if case and case.get("resolution"):
                out = record_case(case)
                n += 1 if out.get("created") else 0
        print(f"已从数据集沉淀 {n} 条案例")
    print(memory_stats())
