"""前置智能客服记录（机器人接待 → 转人工交接）的存储与演示数据生成。

设计定位（按用户要求修正）：
- 不是一个对话界面，而是"前置客服服务发生过后"给人工客服的**提示与信息**
- 插件面板显示交接摘要卡片，点击后中栏切子页面展示完整前置对话与交接简报
- 真实系统中由机器人平台推送 transcript；本模块提供演示数据生成（明确标注演示用途）
"""
import json
from datetime import datetime

from . import db, handoff


def init_bot_tables():
    db.execute("""CREATE TABLE IF NOT EXISTS bot_handoffs(
        session_id TEXT PRIMARY KEY, turns INTEGER,
        transcript TEXT, brief TEXT, source TEXT, created_at TEXT)""")


def save_handoff(session_id: str, transcript: list, brief: dict,
                 source: str = "demo") -> dict:
    db.execute(
        "INSERT OR REPLACE INTO bot_handoffs(session_id, turns, transcript, brief,"
        " source, created_at) VALUES (?,?,?,?,?,?)",
        (session_id, len(transcript), json.dumps(transcript, ensure_ascii=False),
         json.dumps(brief, ensure_ascii=False), source,
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    return {"session_id": session_id, "turns": len(transcript), "source": source}


def get_handoff(session_id: str) -> dict | None:
    rows = db.query("SELECT * FROM bot_handoffs WHERE session_id=?", (session_id,))
    if not rows:
        return None
    r = rows[0]
    return {"session_id": r["session_id"], "turns": r["turns"],
            "transcript": json.loads(r["transcript"]),
            "brief": json.loads(r["brief"]),
            "source": r["source"], "created_at": r["created_at"]}


def summary(session_id: str) -> dict | None:
    """插件面板用的轻量摘要（不返回完整 transcript）。"""
    h = get_handoff(session_id)
    if not h:
        return None
    b = h["brief"]
    return {
        "session_id": session_id,
        "turns": h["turns"],
        "emotion": b.get("emotion"),
        "risk_level": b.get("risk", {}).get("level"),
        "risk_score": b.get("risk", {}).get("score"),
        "scene": b.get("scene"),
        "handoff_reason": (b.get("handoff_reason") or {}).get("reason", ""),
        "source": h["source"],
        "created_at": h["created_at"],
    }


def generate_demo(session_id: str, buyer_lines: list[str]) -> dict:
    """生成一条演示前置对话：按 buyer_lines 逐轮与机器人对话，命中风险即交接。"""
    history = []
    for text in buyer_lines:
        history.append({"role": "买家", "text": text})
        reply = handoff.bot_reply(history)
        history.append({"role": "机器人", "text": reply})
    brief = handoff.build_handoff(history, session_id=session_id)
    return {"transcript": history, "brief": brief}


# ─── 演示数据生成（明确标注演示用途） ────────────────────────
DEMO_SCENARIOS = {
    "S00015": ["你们面膜用了脸过敏，红肿刺痛，我人现在医院！",
               "资料给你，咋赔偿说个方案，不行我就走12315"],
    "S00024": ["我申请的仅退款你们凭什么拒绝？",
               "包裹我根本没收到，空包裹退钱天经地义，不行我就投诉平台"],
    "S00064": ["我买的面膜少发了一盒，说好的赠品也没有",
               "这都第三次了，你们到底能不能一次搞对？"],
}


def seed_demo(session_ids=None) -> dict:
    """为指定会话生成演示前置对话（由本系统机器人模拟器产生，UI 标注演示用途）。"""
    init_bot_tables()
    out = {}
    for sid in (session_ids or list(DEMO_SCENARIOS)):
        lines = DEMO_SCENARIOS.get(sid)
        if not lines:
            continue
        r = generate_demo(sid, lines)
        save_handoff(sid, r["transcript"], r["brief"], source="demo")
        out[sid] = {"turns": len(r["transcript"]),
                    "risk": r["brief"]["risk"]["score"],
                    "reason": r["brief"]["handoff_reason"]["reason"]}
    return out


if __name__ == "__main__":
    import sys
    ids = sys.argv[1:] or None
    res = seed_demo(ids)
    for sid, info in res.items():
        print(f"  {sid}: {info['turns']} 轮 · 风险 {info['risk']} · {info['reason']}")
    print(f"已生成 {len(res)} 条演示前置对话（source=demo）")
