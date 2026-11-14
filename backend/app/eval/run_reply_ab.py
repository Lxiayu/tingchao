"""RAG A/B 评测：同一批会话、同一裁判，比较「有 RAG / 无 RAG」的回复质量。

目的：回答"知识库检索到底有没有用"——用配对样本给出逐维度差值，
避免"检索命中率很高但回复没变好"的伪增益。

用法：python -m app.eval.run_reply_ab [--n 20] [--seed 42]
输出：data/eval_reply_ab.json
"""
import argparse
import json
import random
import statistics

from .. import config, db
from ..agent.pipeline import analyze_session
from ..llm import degraded
from ..config import DATA_DIR
from .run_reply import judge_reply

DIMS = ["empathy", "accuracy", "actionability", "naturalness"]


def _pick_sessions(n: int, seed: int) -> list[str]:
    ids = [r["session_id"] for r in
           db.query("SELECT session_id FROM sessions ORDER BY session_id")]
    return random.Random(seed).sample(ids, min(n, len(ids)))


def _run_condition(ids: list[str]) -> list[dict]:
    rows = []
    for i, sid in enumerate(ids, 1):
        if degraded["active"]:
            raise RuntimeError(f"LLM 已降级（{degraded['reason']}），中止评测避免污染结果")
        try:
            analysis = analyze_session(sid)
            replies = analysis["analysis"].get("replies", [])
            if not replies:
                continue
            reply = replies[0]["text"]
            msgs = db.query(
                "SELECT role, text FROM chat_messages WHERE session_id=? ORDER BY seq LIMIT 6",
                (sid,))
            ctx = "\n".join(f"[{m['role']}] {m['text'] or ''}" for m in msgs)
            scores = judge_reply(ctx, reply)
            if not all(isinstance(scores.get(k), (int, float)) for k in DIMS):
                continue
            rows.append({
                "session_id": sid,
                **{k: scores[k] for k in DIMS},
                "rag_covered": analysis.get("local_layer", {}).get("rag_covered"),
                "ungrounded_claims": sum(
                    len((r.get("grounding") or {}).get("ungrounded") or [])
                    for r in replies),
            })
            avg = sum(scores[k] for k in DIMS) / len(DIMS)
            print(f"  [{i}/{len(ids)}] {sid}: avg={avg:.1f} "
                  f"covered={rows[-1]['rag_covered']} "
                  f"ungrounded={rows[-1]['ungrounded_claims']}")
        except RuntimeError:
            raise
        except Exception as e:
            print(f"  [{i}/{len(ids)}] {sid}: ERROR {e}")
    return rows


def _summary(rows: list[dict]) -> dict:
    if not rows:
        return {}
    out = {}
    for d in DIMS:
        out[d] = round(statistics.mean(r[d] for r in rows), 3)
    out["overall"] = round(statistics.mean(
        sum(r[d] for d in DIMS) / len(DIMS) for r in rows), 3)
    out["ungrounded_claims"] = sum(r["ungrounded_claims"] for r in rows)
    return out


def run(n: int = 20, seed: int = 42) -> dict:
    ids = _pick_sessions(n, seed)
    print(f"RAG A/B：{len(ids)} 个会话（seed={seed}）")

    print("== 条件 A：有 RAG ==")
    config.RAG_DISABLED = False
    rows_rag = _run_condition(ids)

    print("== 条件 B：无 RAG ==")
    config.RAG_DISABLED = True
    try:
        rows_norag = _run_condition(ids)
    finally:
        config.RAG_DISABLED = False

    # 配对：两条件都成功的会话才参与对比
    ok_rag = {r["session_id"]: r for r in rows_rag}
    ok_norag = {r["session_id"]: r for r in rows_norag}
    paired = [sid for sid in ids if sid in ok_rag and sid in ok_norag]
    rag_paired = [ok_rag[sid] for sid in paired]
    norag_paired = [ok_norag[sid] for sid in paired]

    s_rag, s_norag = _summary(rag_paired), _summary(norag_paired)
    delta = {d: round(s_rag.get(d, 0) - s_norag.get(d, 0), 3)
             for d in (*DIMS, "overall")}

    out = {
        "task": "reply_ab", "n": len(paired), "seed": seed,
        "rag": s_rag, "no_rag": s_norag, "delta": delta,
        "rows": {"rag": rag_paired, "no_rag": norag_paired},
    }
    (DATA_DIR / "eval_reply_ab.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1))

    print(f"\n=== 配对结果（n={len(paired)}）===")
    for d in (*DIMS, "overall"):
        print(f"  {d:14s} 有RAG={s_rag.get(d)}  无RAG={s_norag.get(d)}  "
              f"Δ={delta[d]:+.3f}")
    print(f"  未溯源数字断言：有RAG={s_rag.get('ungrounded_claims')} 条 · "
          f"无RAG={s_norag.get('ungrounded_claims')} 条")
    print("→ data/eval_reply_ab.json")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    run(args.n, args.seed)
