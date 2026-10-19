"""美妆 Agent 演练场：41 小类场景回归套件。

对标 Sierra Voice Sims / Decagon Simulations（"上线前先跑回归"），
国内空白：现有"训练场"只训练真人坐席，没有给美妆 AI agent 做的场景回归。

方法（可复现、可验证）：
- 对 41 个小类各取 1 个代表性真实会话（官方数据）
- 跑完整分析（场景识别 + 护栏 + 共情回复），检查四项：
  1) 场景识别是否正确（大类/小类 vs 官方标签）
  2) 回复是否通过合规护栏（guardrail）
  3) 回复是否引用知识库（RAG 命中）
  4) 风险/行动辅助是否产出（看板可用性）
- 输出总体通过率、失败清单与分类统计

用法：python -m app.eval.run_simulation
"""
import json

from .. import db, rag
from ..actions import SCENE_TICKET_MAP
from ..agent.pipeline import analyze_session
from ..config import DATA_DIR


def _representative_sessions() -> dict:
    """每个小类取第一个会话（按 session_id 排序，保证可复现）。"""
    rows = db.query(
        "SELECT session_id, scene_minor FROM sessions ORDER BY session_id")
    out = {}
    for r in rows:
        out.setdefault(r["scene_minor"], r["session_id"])
    return out


def run(limit_per_scene: int = 1) -> dict:
    reps = _representative_sessions()
    results = []
    for scene_minor, sid in reps.items():
        row = db.query("SELECT scene_major, scene_minor FROM sessions WHERE session_id=?",
                       (sid,))[0]
        try:
            out = analyze_session(sid)
        except Exception as e:
            results.append({"session_id": sid, "scene": scene_minor, "error": str(e)[:80],
                            "pass": False})
            continue
        if "error" in out:
            results.append({"session_id": sid, "scene": scene_minor,
                            "error": out["error"], "pass": False})
            continue

        analysis = out.get("analysis", {})
        replies = analysis.get("replies") or []
        scene_pred = analysis.get("scene") or {}
        scene_ok = (scene_pred.get("major") == row["scene_major"]
                    and scene_pred.get("minor") == row["scene_minor"])
        guardrail_ok = all(r.get("compliance", {}).get("checked") for r in replies) \
            if replies else False
        rag_ok = bool(out.get("local_layer", {}).get("rag_sources"))
        # 只有"需要建工单"的场景才要求预填；咨询/信息类场景不建工单属正常
        needs_ticket = row["scene_minor"] in SCENE_TICKET_MAP
        assist_ok = (bool(out.get("action_assist", {}).get("ticket_prefill"))
                     if needs_ticket else True)

        checks = {"scene": bool(scene_ok), "guardrail": bool(guardrail_ok),
                  "rag": bool(rag_ok), "assist": bool(assist_ok)}
        results.append({
            "session_id": sid, "scene": scene_minor,
            "replies": len(replies),
            "scene_pred": f"{scene_pred.get('major')}/{scene_pred.get('minor')}",
            "checks": checks,
            "pass": all(checks.values()),
        })

    n = len(results)
    passed = sum(1 for r in results if r["pass"])
    by_check = {}
    for key in ("scene", "guardrail", "rag", "assist"):
        by_check[key] = round(sum(1 for r in results if r.get("checks", {}).get(key)) / n, 3) if n else 0

    out = {
        "task": "scene_regression", "n_scenes": n, "passed": passed,
        "pass_rate": round(passed / n, 3) if n else 0,
        "by_check": by_check,
        "failures": [r for r in results if not r["pass"]],
    }
    (DATA_DIR / "eval_simulation.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    out = run()
    print(f"[simulation] 场景回归 {out['passed']}/{out['n_scenes']} 通过（{out['pass_rate']:.0%}）")
    print("  分项:", out["by_check"])
    if out["failures"]:
        print("  失败样例:")
        for f in out["failures"][:8]:
            ck = {k: v for k, v in f.get("checks", {}).items() if not v}
            print(f"    {f['session_id']} {f['scene']} → 未过: {ck or f.get('error')}")
    print("→ eval_simulation.json")
