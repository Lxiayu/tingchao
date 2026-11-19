"""FastAPI 后端：客服工作台 API。

启动：uvicorn app.main:app --reload --port 8000
首次运行前执行 ETL：python -m app.etl
"""
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path

from . import (actions, botlog, db, trajectory, config, vision, rehearsal, scene,
               llm, sentiment, learning, handoff, emotion_forecast, workflow,
               phrases, memory, promises, workbench, suggestions)
from .agent import pipeline
from .llm import usage_stats, degraded, use_mock, avg_latency_ms

app = FastAPI(title="数据共情者 — 消费者的AI管家", version="0.1.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)
db.init_action_tables()
learning.init_learning_tables()
botlog.init_bot_tables()
workflow.init_workflow_table()
memory.init_memory_tables()
phrases.init_phrase_tables()
promises.init_commitment_table()
workbench.init_workbench_tables()


@app.get("/api/health")
def health():
    return {"ok": True, "llm_mock": use_mock(), "degraded": degraded["active"],
            "degraded_reason": degraded["reason"],
            "main_model": llm.current_main_model(),
            "main_model_options": ["qwen-plus", "qwen-flash"],
            "model_usage": llm.model_usage()}


@app.post("/api/llm/main-model")
def set_main_model(body: dict):
    """A/B 开关：运行时切换主档模型（qwen-plus / qwen-flash / default）。

    放成接口而不是改 .env，是为了路演时能当场切、不用重启。
    """
    name = (body or {}).get("model")
    try:
        now = llm.set_main_model(name)
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "main_model": now}


@app.get("/api/sessions")
def list_sessions():
    """接待列表：全部会话 + 平台/SLA/风险，按最新消息倒序（千牛式消息区）。"""
    sessions = db.query("SELECT * FROM sessions")
    out = []
    for s in sessions:
        traj = trajectory.build_trajectory(s["session_id"])
        pending = s.get("reply_status") != "responded"
        platform = s.get("platform") or workbench.platform_of(s["session_id"])
        remaining = None
        if pending:
            remaining = workbench.remaining_seconds(
                s["session_id"], platform, not s.get("last_agent_at"))
        out.append({
            **s,
            "platform": platform,
            "reply_status": "pending" if pending else "responded",
            "remaining_sec": remaining,
            "risk_level": traj["risk_level"],
            "risk_names": [r["name"] for r in traj["risk_signals"][:3]],
            "last_message": _last_text(s["session_id"]),
            "last_message_at": _last_time(s["session_id"]),
        })
    return sorted(out, key=lambda x: (x.get("last_message_at") or x.get("start_time") or ""),
                  reverse=True)


def _last_text(session_id):
    m = db.query(
        "SELECT text FROM chat_messages WHERE session_id=? ORDER BY seq DESC LIMIT 1",
        (session_id,))
    return (m[0]["text"] or "")[:30] if m else ""


def _last_time(session_id):
    m = db.query(
        "SELECT sent_at FROM chat_messages WHERE session_id=? ORDER BY seq DESC LIMIT 1",
        (session_id,))
    return m[0]["sent_at"] if m else None


@app.get("/api/sessions/{session_id}/messages")
def session_messages(session_id: str):
    msgs = trajectory.get_messages(session_id)
    if not msgs:
        raise HTTPException(404, "session not found")
    return msgs


@app.get("/api/sessions/{session_id}/trajectory")
def session_trajectory(session_id: str):
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        raise HTTPException(404, traj["error"])
    return traj


@app.get("/api/sessions/{session_id}/analyze")
def session_analyze(session_id: str, upto_seq: int | None = None):
    """Agent 综合分析：情绪/场景/风险/回复建议（回放模式可传 upto_seq）。"""
    result = pipeline.analyze_session(session_id, upto_seq)
    if "error" in result:
        raise HTTPException(404, result["error"])
    return result


@app.get("/api/sessions/{session_id}/analyze/fast")
def session_analyze_fast(session_id: str, upto_seq: int | None = None):
    """本地层快速分析（0 LLM token，毫秒级）：前端先出结果，LLM 精修随后补齐。"""
    result = pipeline.analyze_fast(session_id, upto_seq)
    if "error" in result:
        raise HTTPException(404, result["error"])
    return result


@app.get("/api/dashboard/overview")
def dashboard_overview():
    """预警看板基础数据。"""
    sessions = list_sessions()
    by_level = {0: 0, 1: 0, 2: 0, 3: 0}
    for s in sessions:
        by_level[s["risk_level"]] += 1
    tickets = db.query(
        "SELECT ticket_type, status, COUNT(*) n FROM tickets GROUP BY ticket_type, status")
    return {
        "session_total": len(sessions),
        "risk_distribution": {"normal": by_level[0], "medium": by_level[1],
                              "high": by_level[2], "critical": by_level[3]},
        "high_risk_sessions": [s for s in sessions if s["risk_level"] >= 2][:20],
        "ticket_stats": tickets,
        "llm_usage": dict(usage_stats),
    }


@app.get("/api/dashboard/detail")
def dashboard_detail():
    """预警看板完整数据（P4：主管视角）。"""
    sessions = list_sessions()

    # 风险分布
    by_level = {0: 0, 1: 0, 2: 0, 3: 0}
    for s in sessions:
        by_level[s["risk_level"]] += 1

    # 场景分布（10 大类）
    scene_dist = db.query(
        "SELECT scene_major, COUNT(*) n, "
        "SUM(CASE WHEN scene_minor LIKE '%过敏%' OR scene_minor LIKE '%闷痘%' "
        "OR scene_minor LIKE '%泛红%' THEN 1 ELSE 0 END) adverse "
        "FROM sessions GROUP BY scene_major ORDER BY n DESC")

    # 风险事件列表（high + critical，含完整信号）
    risk_events = []
    for s in sessions:
        if s["risk_level"] >= 2:
            traj = trajectory.build_trajectory(s["session_id"])
            risk_events.append({
                "session_id": s["session_id"],
                "buyer_nick": s["buyer_nick"],
                "scene": f"{s['scene_major']}/{s['scene_minor']}",
                "risk_level": s["risk_level"],
                "risk_names": [r["name"] for r in traj["risk_signals"]],
                "start_time": s["start_time"],
                "msg_count": s["msg_count"],
                "has_ticket": bool(s.get("ticket_id")),
                "ticket_status": _ticket_status(s.get("ticket_id")),
                "status": _event_status(s, traj),
            })
    risk_events.sort(key=lambda x: -x["risk_level"])

    # 工单积压统计
    ticket_backlog = db.query(
        "SELECT ticket_type, status, COUNT(*) n FROM tickets GROUP BY ticket_type, status")
    open_tickets = db.query(
        "SELECT COUNT(*) n FROM tickets WHERE status != '已完结'")

    # 合规概览：不良反应工单法定分级统计（30/15/3 日档）
    from collections import Counter
    from . import compliance as comp_mod
    adv = [db.parse_ticket(t) for t in db.query(
        "SELECT * FROM tickets WHERE ticket_type='不良反应'")]
    batches = Counter(str(t["detail"].get("产品批次号") or "").strip() for t in adv)
    levels = {"一般": 0, "严重": 0, "较大社会影响": 0}
    for t in adv:
        b = str(t["detail"].get("产品批次号") or "").strip()
        bc = batches[b] if b not in ("", "0", "00", "-", "无") else 1
        levels[comp_mod.classify_adverse(t["detail"], bc)["level"]] += 1
    compliance_overview = {
        "adverse_total": len(adv),
        "open": sum(1 for t in adv if t["status"] != "已完结"),
        "levels": levels,
    }

    # 合规时钟：不良反应工单的法定报告倒计时（以服务时点计）
    compliance_clock = []
    for t in adv:   # adv 已由 parse_ticket 解析
        sid = t.get("session_id")
        if not sid:
            continue
        try:
            msgs = trajectory.get_messages(sid)
            card = comp_mod.build_compliance_card(t, batch_count=1,
                                                  as_of=_last_sent(msgs))
            compliance_clock.append({
                "session_id": sid, "ticket_id": t["ticket_id"],
                "level": card["legal"]["level"],
                "days_left": card["legal"]["days_left"],
                "status": t["status"]})
        except Exception:
            continue
    compliance_clock.sort(key=lambda x: (x["days_left"] is None, x["days_left"] or 0))

    # 情绪预警：高危会话的升级风险分（本地层，0 token）
    escalation_alerts = []
    for s in sessions:
        if s["risk_level"] < 2:
            continue
        try:
            fast = pipeline.analyze_fast(s["session_id"])
            r = fast.get("forecast", {}).get("risk", {})
            escalation_alerts.append({"session_id": s["session_id"],
                                      "scene": f"{s['scene_major']}/{s['scene_minor']}",
                                      "score": r.get("score"), "level": r.get("level")})
        except Exception:
            continue
    escalation_alerts.sort(key=lambda x: -(x["score"] or 0))

    # 前置智能客服交接过的会话
    bot_ids = [r["session_id"] for r in db.query("SELECT session_id FROM bot_handoffs")]

    # 情绪概览（按场景大类的平均风险等级）
    emotion_by_scene = []
    for sd in scene_dist:
        scene_sessions = [s for s in sessions if s["scene_major"] == sd["scene_major"]]
        avg_risk = sum(s["risk_level"] for s in scene_sessions) / max(len(scene_sessions), 1)
        emotion_by_scene.append({
            "scene": sd["scene_major"],
            "count": sd["n"],
            "adverse": sd["adverse"],
            "avg_risk": round(avg_risk, 2),
        })

    return {
        "session_total": len(sessions),
        "risk_distribution": {"normal": by_level[0], "medium": by_level[1],
                              "high": by_level[2], "critical": by_level[3]},
        "risk_events": risk_events,
        "scene_distribution": scene_dist,
        "emotion_by_scene": emotion_by_scene,
        "ticket_backlog": ticket_backlog,
        "open_tickets": open_tickets[0]["n"] if open_tickets else 0,
        "compliance_overview": compliance_overview,
        "compliance_clock": compliance_clock[:12],
        "escalation_alerts": escalation_alerts[:12],
        "escalation_alert_count": sum(1 for a in escalation_alerts if (a["score"] or 0) >= 45),
        "bot_handoff_ids": bot_ids,
        "llm_usage": {**dict(usage_stats), "avg_latency_ms": avg_latency_ms()},
    }


def _ticket_status(ticket_id):
    if not ticket_id:
        return None
    rows = db.query("SELECT status FROM tickets WHERE ticket_id=?", (ticket_id,))
    return rows[0]["status"] if rows else None


def _last_sent(messages):
    """会话最后一条消息时间（合规计时基准）。"""
    from datetime import datetime as _dt
    if not messages:
        return None
    try:
        return _dt.fromisoformat(str(messages[-1]["sent_at"]))
    except (ValueError, TypeError, KeyError):
        return None


def _event_status(session, traj):
    """风险事件处理状态：人工流转优先，未流转时按工单状态推断（闭环跟踪）。"""
    manual = actions.get_risk_status(session["session_id"])
    if manual:
        return manual
    tickets = traj.get("current_tickets", [])
    if not tickets:
        return "待处理"
    t = tickets[0]
    if t.get("status") == "已完结":
        return "已解决"
    if t.get("status") == "进行中":
        return "处理中"
    return "待处理"


# ─── 行动闭环 API（客服确认后的动作落库） ─────────────────────

@app.post("/api/actions/ticket-submit")
def action_ticket_submit(body: dict = Body(...)):
    """确认提交工单：落库 + 推进风险状态。"""
    session_id = body.get("session_id") or ""
    if not session_id:
        raise HTTPException(400, "session_id required")
    prefill = body.get("prefill") or {}
    if not isinstance(prefill, dict):
        raise HTTPException(400, "prefill must be an object")
    return actions.submit_ticket(session_id, prefill)


@app.post("/api/actions/escalate")
def action_escalate(body: dict = Body(...)):
    """风险升级：落库 + 推进风险状态。"""
    session_id = body.get("session_id") or ""
    if not session_id:
        raise HTTPException(400, "session_id required")
    return actions.escalate(session_id, body.get("level") or "high",
                            body.get("target") or "客诉主管")


@app.post("/api/actions/record-edit")
def action_record_edit(body: dict = Body(...)):
    """记录一次发送：与 AI 建议一致=采纳；有编辑=蒸馏一条本店偏好规则。"""
    sent = str(body.get("sent_text") or "").strip()
    if not sent:
        raise HTTPException(400, "sent_text required")
    result = learning.record_edit(
        session_id=str(body.get("session_id") or ""),
        scene_minor=str(body.get("scene_minor") or ""),
        emotion=str(body.get("emotion") or ""),
        ai_text=str(body.get("ai_text") or ""),
        sent_text=sent,
        style=str(body.get("style") or ""))
    result["stats"] = learning.learning_stats()
    return result


# ─── 可视化处置流程（n8n 式，看板内嵌） ──────────────────────

@app.get("/api/workflow")
def workflow_get(id: int | None = None, default: bool = False):
    """流程定义（默认当前选中；可传 id 取指定流程，default=1 取内置默认流程）。"""
    return workflow.get_flow(id, default=default)


@app.get("/api/workflow/list")
def workflow_list():
    """全部流程列表（含当前选中标记）。"""
    return {"flows": workflow.list_flows()}


@app.post("/api/workflow")
def workflow_save(body: dict = Body(...)):
    """保存流程：带 id 为更新当前流程，不带 id 为另存为新流程。"""
    return workflow.save_flow(body, flow_id=body.get("id"))


@app.post("/api/workflow/select")
def workflow_select(body: dict = Body(...)):
    """切换当前流程。"""
    return workflow.select_flow(int(body.get("id") or 0))


@app.post("/api/workflow/delete")
def workflow_delete(body: dict = Body(...)):
    """删除指定流程。"""
    return workflow.delete_flow(int(body.get("id") or 0))


@app.post("/api/workflow/ai-generate")
def workflow_ai_generate(body: dict = Body(...)):
    """自然语言 → 处置流程（LLM 生成；Mock 模式按关键词兜底）。"""
    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(400, "prompt required")
    return workflow.ai_generate(prompt)


@app.post("/api/workflow/reset")
def workflow_reset():
    """恢复默认流程。"""
    return workflow.reset_flow()


@app.post("/api/workflow/evaluate")
def workflow_evaluate(body: dict = Body(...)):
    """对指定会话试跑流程：返回命中路径与启用动作（0 token 本地事实）。"""
    session_id = str(body.get("session_id") or "")
    if not session_id:
        raise HTTPException(400, "session_id required")
    flow = workflow.get_flow()
    if body.get("flow"):           # 允许试跑未保存的流程
        errs = workflow.validate_flow(body["flow"])
        if errs:
            raise HTTPException(400, "; ".join(errs))
        flow = body["flow"]
    fast = pipeline.analyze_fast(session_id)
    if "error" in fast:
        raise HTTPException(404, fast["error"])
    a = fast["analysis"]
    facts = {
        "emotion_score": a.get("score"),
        "scene_minor": (a.get("scene") or {}).get("minor"),
        "risk_score": fast["forecast"]["risk"]["score"],
        "risk_level": fast["forecast"]["risk"]["level"],
        "risk_signals": [s["name"] for s in fast["risk"]["rule_signals"]],
    }
    out = workflow.evaluate(flow, facts)
    out["facts"] = facts
    return out


@app.get("/api/learning/rules")
def learning_rules(scene_minor: str = "", emotion: str = ""):
    """本店偏好规则（越改越懂你）：规则列表 + 学习统计。"""
    return {"rules": learning.get_rules(scene_minor, emotion, limit=10),
            "stats": learning.learning_stats()}


@app.post("/api/actions/risk-status")
def action_risk_status(body: dict = Body(...)):
    """风险事件状态流转：待处理→处理中→已解决→已验证（留痕）。"""
    status = body.get("status") or ""
    if status not in ("待处理", "处理中", "已解决", "已验证"):
        raise HTTPException(400, "status must be 待处理/处理中/已解决/已验证")
    session_id = body.get("session_id") or ""
    if not session_id:
        raise HTTPException(400, "session_id required")
    actions.set_risk_status(session_id, status)
    return {"ok": True, "session_id": session_id, "status": status}


# ─── 多模态：图片证据解析（qwen3-vl） ────────────────────────

@app.post("/api/vision/analyze")
async def vision_analyze(file: UploadFile = File(...)):
    """买家图片证据解析：破损/色号对比/皮肤状况/物流面单 → 风险提示与处置建议。"""
    data = await file.read()
    if not data:
        raise HTTPException(400, "empty file")
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(400, "image too large (max 8MB)")
    return vision.analyze_image(data, file.content_type or "image/jpeg")


# ─── 智能客服（机器人前置）与转人工交接 ────────────────────

@app.get("/api/phrases")
def phrase_search(q: str = "", category: str = ""):
    """本店快捷话术库检索（0 token，千牛式话术面板）。"""
    return phrases.search(q, category)


@app.post("/api/phrases")
def phrase_save(body: dict = Body(...)):
    """新建/修改话术（人工客服维护本店话术库）。"""
    return phrases.save_phrase(
        pid=str(body.get("id") or ""), category=str(body.get("category") or ""),
        title=str(body.get("title") or ""), text=str(body.get("text") or ""),
        tags=str(body.get("tags") or ""))


@app.delete("/api/phrases/{phrase_id}")
def phrase_delete(phrase_id: str):
    return phrases.delete_phrase(phrase_id)


# ─── 跨会话服务承诺台账 ─────────────────────────────────────

@app.get("/api/commitments")
def commitment_list(status: str = "open", limit: int = 50):
    return promises.list_commitments(status, limit)


@app.post("/api/commitments/{cid}/close")
def commitment_close(cid: int):
    return promises.close_commitment(cid)


@app.post("/api/commitments/{cid}/reopen")
def commitment_reopen(cid: int):
    return promises.reopen_commitment(cid)


# ─── 工作台：SLA 队列 / 本地候选 / 发送闭环 ─────────────────

@app.get("/api/queue")
def queue_list(filter: str = "all", limit: int = 50):
    """SLA 接待队列：未回复优先，剩余时间升序，风险降序。"""
    return workbench.queue(filter, limit)


@app.get("/api/sessions/{session_id}/suggestions")
def session_suggestions(session_id: str, upto_seq: int | None = None):
    """本地候选素材（0 token）：Top-3 + 槽位 + 路由。"""
    return suggestions.suggest(session_id, upto_seq)


@app.get("/api/closings")
def list_closings():
    """结束语库（stage=收尾 的模板）。

    右栏「结束语」卡片常驻展示，与具体会话无关——收尾是低频轻决策，
    客服按当下情境点一条插入输入框即可，不需要也不应该由模型排序
    （8 条收尾模板跨 8 个场景，余弦相似度分不出高下）。
    """
    items = []
    for t in suggestions.templates():
        if t.get("stage") != "收尾":
            continue
        items.append({
            "template_id": t.get("id"),
            "text": t.get("text") or t.get("example_reply") or "",
            "scene_minor": t.get("scene_minor") or "",
            "source": suggestions._source_label(t),
        })
    return {"items": items, "total": len(items)}


@app.get("/api/sessions/{session_id}/sent-messages")
def session_sent_messages(session_id: str):
    return {"items": workbench.list_sent(session_id)}


@app.post("/api/actions/send-reply")
def action_send_reply(body: dict = Body(...)):
    """客服确认发送：写入 sent_messages、更新会话状态（不真实外发）。"""
    session_id = str(body.get("session_id") or "")
    text = str(body.get("text") or "").strip()
    if not session_id or not text:
        raise HTTPException(400, "session_id and text required")
    if not db.query("SELECT 1 FROM sessions WHERE session_id=?", (session_id,)):
        raise HTTPException(404, "session not found")
    msg = workbench.record_sent(
        session_id, text,
        source=str(body.get("source") or ""),
        template_id=str(body.get("template_id") or ""),
        match_score=float(body.get("match_score") or 0),
        latency_ms=float(body.get("latency_ms") or 0),
        slots=body.get("slots") if isinstance(body.get("slots"), dict) else {},
        ai_text=str(body.get("ai_text") or ""),
        edited=bool(body.get("edited")),
    )
    return {"ok": True, "message": msg, "reply_status": "responded"}


@app.get("/api/metrics/routing")
def routing_metrics():
    return suggestions.routing_metrics()


# ─── 案例记忆（长期记忆）：已验证处置经验 ────────────────────

@app.get("/api/memory/cases")
def memory_cases(scene_minor: str = "", limit: int = 10):
    return memory.list_cases(scene_minor, limit)


@app.get("/api/memory/stats")
def memory_stats():
    return memory.memory_stats()


@app.post("/api/memory/consolidate")
def memory_consolidate():
    """复盘：合并重复案例（同场景同处置路径），累计命中次数。"""
    return memory.consolidate()


@app.post("/api/bot/message")
def bot_message(body: dict = Body(...)):
    """机器人前置接待一轮：返回机器人回复 + 是否建议立即转人工。"""
    history = [m for m in (body.get("history") or []) if isinstance(m, dict)]
    if not history:
        raise HTTPException(400, "history required")
    reply = handoff.bot_reply(history)
    last_buyer = next((m.get("text") for m in reversed(history)
                       if m.get("role") == "买家"), "")
    local = sentiment.analyze_messages(history)      # 0-token 情绪
    risk = emotion_forecast.escalation_risk(local["curve"], scene_minor="")
    return {"bot_reply": reply,
            "handoff": handoff.detect_handoff(last_buyer, risk["score"]),
            "emotion": local["emotion"]}


@app.post("/api/bot/handoff")
def bot_handoff(body: dict = Body(...)):
    """转人工：生成交接简报（情绪轨迹/风险/场景/承诺/建议开场/合规提示）。

    传入 session_id 时同时留存记录，供工作台"前置智能客服"子模块展示。
    """
    history = [m for m in (body.get("history") or []) if isinstance(m, dict)]
    if not history:
        raise HTTPException(400, "history required")
    brief = handoff.build_handoff(history, session_id=str(body.get("session_id") or ""))
    if body.get("session_id"):
        botlog.save_handoff(str(body["session_id"]), history, brief)
    return brief


@app.get("/api/sessions/{session_id}/bot-handoff")
def session_bot_handoff(session_id: str):
    """前置智能客服记录（存在时返回完整对话 + 交接简报）。"""
    h = botlog.get_handoff(session_id)
    if not h:
        return {"exists": False}
    return {"exists": True, **h}


@app.get("/api/sessions/{session_id}/bot-summary")
def session_bot_summary(session_id: str):
    """前置智能客服摘要（插件面板卡片用）。"""
    s = botlog.summary(session_id)
    return {"exists": bool(s), "summary": s}


# ─── 回复彩排室：候选回复发出前的买家反应预演 ────────────────

@app.post("/api/sessions/{session_id}/rehearsal")
def session_rehearsal(session_id: str, body: dict = Body(...)):
    """对候选回复做买家 persona 预演（反事实模拟，仅候选间相对比较）。"""
    candidates = [c for c in (body.get("candidates") or []) if isinstance(c, dict)]
    texts = [c.get("text") for c in candidates if c.get("text")]
    if not texts:
        raise HTTPException(400, "candidates required")
    if len(texts) > 5:
        raise HTTPException(400, "max 5 candidates")
    traj = trajectory.build_trajectory(session_id)
    if "error" in traj:
        raise HTTPException(404, traj["error"])
    messages = trajectory.get_messages(session_id)
    local = sentiment.analyze_messages(messages)
    scene_pred = scene.classify_rule(scene.buyer_text_of(messages))
    persona = rehearsal.build_persona(
        messages, scene=f"{scene_pred['major']}/{scene_pred['minor']}",
        emotion=local["emotion"], score=local["score"],
        risk_signals=traj["risk_signals"])
    raw = rehearsal.rehearse(texts, persona, n_samples=2)
    out = rehearsal.summarize_rehearsal(texts, raw)
    out["styles"] = [c.get("style") for c in candidates]
    out["persona"] = persona
    return out


# ─── 单端口生产模式：存在前端构建产物时，由后端直接托管（现场无需 Node） ───
_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if _DIST.is_dir():
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    if (_DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        """SPA 路由回退：静态文件优先，其余交给 index.html。"""
        if full_path.startswith("api/"):
            raise HTTPException(404, "not found")
        candidate = _DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(_DIST / "index.html")
