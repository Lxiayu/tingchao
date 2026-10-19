"""升级预警回测：用会话前段（60%）预测后续是否升级，对照工单/规则信号 GT。

预测口径（不看工单，仅文本）：前 60% 买家消息 → 情绪曲线 + 规则场景 →
emotion_forecast.escalation_risk 打分，score ≥ 45 视为预警。

GT 两套口径（分开报告，避免混淆）：
- GT_operational：会话关联工单 urgent/abnormal 或不良反应就医（**文本不可见**的运营侧信号）
- GT_all：GT_operational ∪ 规则信号含"舆情威胁信号/不良反应-已就医"（含文本可见信号）

输出：P/R/F1、平均提前轮次（预警时剩余买家消息数）。
用法：python -m app.eval.run_escalation
"""
import json
import math

from .. import db, emotion_forecast, scene, sentiment, trajectory
from ..config import DATA_DIR


def _buyer_messages(session_id):
    return [m for m in trajectory.get_messages(session_id)
            if m["role"] == "买家" and m.get("text") and m.get("content_type") != "图片"]


def _gt(session_id, tickets):
    operational = False
    for t in tickets:
        if t.get("urgent") or t.get("abnormal"):
            operational = True
        if t.get("ticket_type") == "不良反应" and (t.get("detail") or {}).get("是否就医") == "是":
            operational = True
    traj = trajectory.build_trajectory(session_id)
    signal_names = [s["name"] for s in traj.get("risk_signals", [])]
    text_visible = any(n in ("舆情威胁信号", "不良反应-已就医") for n in signal_names)
    return operational, operational or text_visible, signal_names


def run() -> dict:
    sessions = db.query("SELECT session_id FROM sessions ORDER BY session_id")
    rows = []
    for s in sessions:
        sid = s["session_id"]
        msgs = trajectory.get_messages(sid)
        buyer = _buyer_messages(sid)
        if len(buyer) < 2:
            continue
        k = max(1, math.ceil(len(buyer) * 0.6))
        cutoff_seq = buyer[k - 1]["seq"]
        partial = [m for m in msgs if m["seq"] <= cutoff_seq]

        local = sentiment.analyze_messages(partial)
        scene_pred = scene.classify_rule(scene.buyer_text_of(partial))

        # 变体 A：仅轨迹（情绪曲线 + 场景）——"时光机"的独有信号
        risk_traj = emotion_forecast.escalation_risk(
            local["curve"], risk_signals=[], scene_minor=scene_pred["minor"],
            has_adverse_ticket=False)
        # 变体 B：轨迹 + 前段文本风险命中（生产环境口径：信号来自当前可见消息）
        hits = sorted({h for m in partial if m["role"] == "买家" and m.get("text")
                       for h in sentiment.risk_hits(m["text"])})
        risk_comb = emotion_forecast.escalation_risk(
            local["curve"], risk_signals=[{"name": h} for h in hits],
            scene_minor=scene_pred["minor"], has_adverse_ticket=False)

        tickets = [db.parse_ticket(t) for t in db.query(
            "SELECT * FROM tickets WHERE session_id=?", (sid,))]
        gt_op, gt_all, signals = _gt(sid, tickets)
        rows.append({"session_id": sid,
                     "score_traj": risk_traj["score"], "score_comb": risk_comb["score"],
                     "gt_operational": gt_op, "gt_all": gt_all,
                     "lead_turns": len(buyer) - k, "signals": signals})

    def metrics(pred_key, score_key, gt_key, threshold):
        tp = sum(1 for r in rows if r[score_key] >= threshold and r[gt_key])
        fp = sum(1 for r in rows if r[score_key] >= threshold and not r[gt_key])
        fn = sum(1 for r in rows if r[score_key] < threshold and r[gt_key])
        p = tp / (tp + fp) if tp + fp else 0
        rec = tp / (tp + fn) if tp + fn else 0
        f1 = 2 * p * rec / (p + rec) if p + rec else 0
        return {"threshold": threshold, "tp": tp, "fp": fp, "fn": fn,
                "precision": round(p, 3), "recall": round(rec, 3), "f1": round(f1, 3)}

    sweep = {}
    for variant, score_key in (("trajectory_only", "score_traj"), ("trajectory_plus_text", "score_comb")):
        sweep[variant] = {}
        for gt_key in ("gt_operational", "gt_all"):
            curve = [metrics(variant, score_key, gt_key, t) for t in (25, 30, 35, 40, 45, 50, 55, 60)]
            best = max(curve, key=lambda m: m["f1"])
            sweep[variant][gt_key] = {"best_f1_point": best, "sweep": curve}

    best_overall = max(
        (sweep[v][g]["best_f1_point"] for v in sweep for g in sweep[v]),
        key=lambda m: m["f1"])
    warned = [r for r in rows if r["score_comb"] >= best_overall["threshold"]]
    out = {
        "task": "escalation_early_warning",
        "n": len(rows),
        "note": ("预测仅用会话前 60% 买家消息（不看工单）；阈值扫描后取各变体 F1 最优点。"
                 "GT_operational 为文本不可见的运营侧信号（加急/异常/就医），"
                 "GT_all 额外含文本可见的舆情威胁信号"),
        "avg_lead_turns_at_best": (round(sum(r["lead_turns"] for r in warned) / len(warned), 2)
                                   if warned else 0),
        "best_overall": best_overall,
        "sweep": sweep,
    }
    (DATA_DIR / "eval_escalation.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    out = run()
    print(f"[escalation] n={out['n']} · 最优点阈值 {out['best_overall']['threshold']} "
          f"平均提前 {out['avg_lead_turns_at_best']} 轮")
    for variant in ("trajectory_only", "trajectory_plus_text"):
        for gt in ("gt_operational", "gt_all"):
            b = out["sweep"][variant][gt]["best_f1_point"]
            print(f"  {variant:22s} {gt:15s} 阈值{b['threshold']:>3} "
                  f"P={b['precision']:.3f} R={b['recall']:.3f} F1={b['f1']:.3f} "
                  f"(TP{b['tp']} FP{b['fp']} FN{b['fn']})")
    print("→ eval_escalation.json")
