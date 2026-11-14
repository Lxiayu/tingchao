"""RAG A/B（SOP 维度）：知识库是否让处置步骤更贴合本店 SOP。

回复质量 A/B（run_reply_ab）显示：RAG 对回复的自然度/共情度没有显著增益
（Δ 在裁判噪声内）。RAG 的价值应体现在"处置流程是否符合本店 SOP / 政策"。
本评测以检索到的知识库段落为参照，对 sop_steps 的覆盖度/正确性打分。

用法：python -m app.eval.run_sop_ab [--n 12] [--seed 42]
输出：data/eval_sop_ab.json
"""
import argparse
import json
import random
import statistics

from .. import config, db, rag
from ..agent.pipeline import analyze_session
from ..config import DATA_DIR
from ..llm import chat_json, degraded

DIMS = ["coverage", "correctness"]

JUDGE_SYSTEM = """你是美妆电商客服 SOP 审核专家。输入：本店知识库相关段落 + AI 生成的处理步骤。
从两个维度打分（1-5 分）：
1. coverage（覆盖度）：处理步骤是否覆盖知识库 SOP 的关键步骤（漏掉关键步骤扣分）
2. correctness（正确性）：步骤是否符合知识库政策（与政策冲突、编造流程或数字扣分）
只输出 JSON：{"coverage": N, "correctness": N, "comment": "一句话点评"}"""


def _pick_sessions(n: int, seed: int) -> list[str]:
    ids = [r["session_id"] for r in
           db.query("SELECT session_id FROM sessions ORDER BY session_id")]
    return random.Random(seed).sample(ids, min(n, len(ids)))


def _judge(kb: str, steps: list[str]) -> dict:
    return chat_json(JUDGE_SYSTEM,
                     f"【知识库段落】\n{kb}\n\n【AI 处理步骤】\n" +
                     "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)),
                     tier="light", temperature=0.1)


def run(n: int = 12, seed: int = 42) -> dict | None:
    ids = _pick_sessions(n, seed)
    print(f"RAG SOP A/B：{len(ids)} 个会话（seed={seed}）")
    rows = []
    try:
        for i, sid in enumerate(ids, 1):
            if degraded["active"]:
                raise RuntimeError(f"LLM 已降级（{degraded['reason']}），中止评测")
            s = db.query(
                "SELECT scene_major, scene_minor FROM sessions WHERE session_id=?",
                (sid,))[0]
            msgs = db.query(
                "SELECT text FROM chat_messages WHERE session_id=? AND role='买家'"
                " AND text IS NOT NULL AND text != '' ORDER BY seq", (sid,))
            query = f"{s['scene_major']} {s['scene_minor']} " + \
                    " ".join(m["text"] for m in msgs[-3:])
            hits = rag.retrieve(query, top_k=3, scene_hint=s["scene_minor"])
            if not hits:
                print(f"  [{i}/{len(ids)}] {sid}: 无检索结果，跳过")
                continue
            kb = rag.format_context(hits, max_chars=1600)

            got = {}
            for cond in ("rag", "no_rag"):
                config.RAG_DISABLED = cond == "no_rag"
                analysis = analyze_session(sid)
                steps = analysis["analysis"].get("sop_steps") or []
                if not steps:
                    continue
                scores = _judge(kb, steps)
                if not all(isinstance(scores.get(k), (int, float)) for k in DIMS):
                    continue
                got[cond] = {"session_id": sid, "cond": cond,
                             **{k: scores[k] for k in DIMS},
                             "steps_n": len(steps)}
                print(f"  [{i}/{len(ids)}] {sid} {cond}: "
                      f"coverage={scores.get('coverage')} "
                      f"correctness={scores.get('correctness')}")
            if "rag" in got and "no_rag" in got:
                rows.append(got)
    finally:
        config.RAG_DISABLED = False

    if not rows:
        print("无有效配对样本")
        return None

    def summ(cond):
        picked = [r[cond] for r in rows]
        return {**{d: round(statistics.mean(x[d] for x in picked), 3) for d in DIMS},
                "steps_n": round(statistics.mean(x["steps_n"] for x in picked), 1)}

    s_rag, s_norag = summ("rag"), summ("no_rag")
    delta = {d: round(s_rag[d] - s_norag[d], 3) for d in DIMS}
    out = {"task": "sop_ab", "n": len(rows), "seed": seed,
           "rag": s_rag, "no_rag": s_norag, "delta": delta, "rows": rows}
    (DATA_DIR / "eval_sop_ab.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1))
    print(f"\n=== SOP 配对结果（n={len(rows)}）===")
    for d in DIMS:
        print(f"  {d:12s} 有RAG={s_rag[d]}  无RAG={s_norag[d]}  Δ={delta[d]:+.3f}")
    print(f"  步骤数：有RAG={s_rag['steps_n']} 无RAG={s_norag['steps_n']}")
    print("→ data/eval_sop_ab.json")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=12)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    run(args.n, args.seed)
