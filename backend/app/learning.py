"""越改越懂你：从客服对 AI 回复的编辑中学习可读的偏好规则。

学术对标：PRELUDE/CIPHER（NeurIPS 2024：从用户编辑推断潜在偏好并生成可读规则，
免微调）；PAHF（2026，显式记忆 + 双反馈）；Dietvorst（Management Science 2018）：
"哪怕只能轻微修改，人们也会使用不完美的算法"——人工可干预是采纳前提。

边界：规则来自本店客服的真实编辑，仅用于本店话术风格适配；
不学习、不画像任何消费者个人特征。
"""
from datetime import datetime

from . import db
from .llm import chat_json, use_mock

RULE_SYSTEM = """你是客服偏好提炼专家。给你一段 AI 建议原文和客服修改后的版本，
提炼一条可执行、可读的偏好规则（20 字以内，说明"以后遇到类似情况该怎么做"）。
只输出 JSON：{"rule": "偏好规则", "principle": "改动类型（更简短/更具体/更共情/更合规/其他）"}"""


def init_learning_tables():
    db.execute("""CREATE TABLE IF NOT EXISTS edit_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, style TEXT,
        scene_minor TEXT, emotion TEXT, ai_text TEXT, sent_text TEXT,
        edited INTEGER, created_at TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS pref_rules(
        id INTEGER PRIMARY KEY AUTOINCREMENT, scene_minor TEXT, emotion TEXT,
        rule_text TEXT, principle TEXT, source TEXT, hits INTEGER DEFAULT 0,
        created_at TEXT)""")


def _heuristic_rule(ai_text: str, sent_text: str) -> dict:
    """无 LLM 时的规则兜底（离线可演示）。"""
    if len(sent_text) < len(ai_text) * 0.7:
        return {"rule": "同类场景倾向更简短，删去冗余修饰", "principle": "更简短"}
    if len(sent_text) > len(ai_text) * 1.3:
        return {"rule": "同类场景倾向补充更多细节与承诺", "principle": "更具体"}
    return {"rule": "客服按本店习惯调整了表述（详见原文对比）", "principle": "其他"}


def _distill_rule(ai_text: str, sent_text: str, scene_minor: str, emotion: str) -> dict:
    if use_mock():
        return _heuristic_rule(ai_text, sent_text)
    out = chat_json(
        RULE_SYSTEM,
        f"场景：{scene_minor}｜买家情绪：{emotion}\n【AI 原文】{ai_text}\n【客服修改后】{sent_text}",
        tier="light", temperature=0.2, max_tokens=160)
    rule = str(out.get("rule") or "").strip()
    if not rule:
        return _heuristic_rule(ai_text, sent_text)
    return {"rule": rule[:60], "principle": str(out.get("principle") or "其他")[:20]}


def record_edit(session_id: str, scene_minor: str, emotion: str, ai_text: str,
                sent_text: str, style: str = "") -> dict:
    """记录一次发送：与 AI 建议一致 → 采纳；有编辑 → 蒸馏一条偏好规则入库。"""
    edited = bool(ai_text.strip()) and ai_text.strip() != sent_text.strip()
    db.execute(
        "INSERT INTO edit_logs(session_id, style, scene_minor, emotion, ai_text,"
        " sent_text, edited, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (session_id, style, scene_minor, emotion, ai_text, sent_text,
         1 if edited else 0, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    rule = None
    if edited:
        r = _distill_rule(ai_text, sent_text, scene_minor, emotion)
        db.execute(
            "INSERT INTO pref_rules(scene_minor, emotion, rule_text, principle,"
            " source, created_at) VALUES (?,?,?,?,?,?)",
            (scene_minor, emotion, r["rule"], r["principle"],
             f"来自 {session_id} 的编辑", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        rule = r["rule"]
    return {"edited": edited, "rule": rule, "session_id": session_id}


def get_rules(scene_minor: str = "", emotion: str = "", limit: int = 3) -> list:
    """检索偏好规则：场景匹配优先，其次情绪匹配与历史命中。"""
    rows = db.query("SELECT * FROM pref_rules ORDER BY id DESC")

    def score(r):
        s = 0.0
        if scene_minor and r["scene_minor"] == scene_minor:
            s += 3
        if emotion and r["emotion"] == emotion:
            s += 1
        s += min(r.get("hits") or 0, 2) * 0.5
        return s

    return sorted(rows, key=lambda r: (-score(r), -r["id"]))[:limit]


def build_learning_context(scene_minor: str = "", emotion: str = "",
                           limit: int = 3) -> str:
    """生成注入 prompt 的偏好上下文（无规则时返回空）。"""
    rules = get_rules(scene_minor, emotion, limit)
    if not rules:
        return ""
    lines = ["【本店偏好规则（来自客服历史编辑，生成回复时请遵循）】"]
    for i, r in enumerate(rules, 1):
        lines.append(f"{i}. [{r['scene_minor']}·{r['emotion']}] {r['rule_text']}")
    return "\n".join(lines)


def learning_stats() -> dict:
    """学习面板统计：发送次数/被编辑次数/规则数/编辑率。"""
    edits = db.query("SELECT COUNT(*) n, SUM(edited) e FROM edit_logs")[0]
    rules = db.query("SELECT COUNT(*) n FROM pref_rules")[0]["n"]
    total, edited = edits["n"], edits["e"] or 0
    return {
        "edit_total": total,
        "edited_total": edited,
        "edit_rate": round(edited / total, 3) if total else 0,
        "rule_count": rules,
        "top_rules": db.query(
            "SELECT scene_minor, emotion, rule_text, principle FROM pref_rules"
            " ORDER BY id DESC LIMIT 5"),
    }


def seed_demo_rules() -> dict:
    """演示数据：预置 2 条本店偏好规则（模拟客服编辑沉淀）。

    场景数据是静态的（不发生真实对话），演示需要一个非空的规则库；
    这些规则与真实编辑走同一张表与同一注入路径，并非"假展示"。
    """
    if db.query("SELECT COUNT(*) n FROM pref_rules")[0]["n"]:
        return {"seeded": 0, "reason": "已有规则，跳过"}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    demo = [
        ("退款迟迟不到账", "焦虑",
         "退款场景先给出明确到账时限，再致歉，避免空泛安抚", "更具体"),
        ("泛红刺痒", "不满",
         "过敏场景开头必须先给停用建议与就医指引，不先谈赔偿", "更合规"),
    ]
    for scene, emotion, rule, principle in demo:
        db.execute(
            "INSERT INTO pref_rules(scene_minor, emotion, rule_text, principle,"
            " source, created_at) VALUES (?,?,?,?,?,?)",
            (scene, emotion, rule, principle, "演示数据（模拟客服编辑）", now))
        db.execute(
            "INSERT INTO edit_logs(session_id, style, scene_minor, emotion,"
            " ai_text, sent_text, edited, created_at) VALUES (?,?,?,?,?,?,?,?)",
            ("DEMO", "共情安抚型", scene, emotion,
             "（演示）AI 原建议", "（演示）客服修改后的话术", 1, now))
    return {"seeded": len(demo)}


if __name__ == "__main__":
    import sys
    init_learning_tables()
    if "--seed" in sys.argv:
        print(seed_demo_rules())
    print(learning_stats())
