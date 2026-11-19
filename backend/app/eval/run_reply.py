"""回复质量评估：LLM-as-Judge 对生成回复打分。

评估维度（1-5分）：
- empathy: 共情度（是否承认感受、有温度）
- accuracy: 准确度（事实是否来自轨迹、不虚构）
- actionability: 可操作性（是否有具体方案/时间/步骤）
- naturalness: 自然度（是否像真人客服、非模板）

用法：python -m app.eval.run_reply [--n 20]
"""
import argparse
import json
import random

from .. import db
from ..agent.pipeline import analyze_session
from ..llm import degraded
from ..llm import chat_json

JUDGE_SYSTEM = """你是客服质量评审专家。你将收到一段客服对话的AI生成回复，请从4个维度打分（1-5分）：

1. empathy（共情度）：是否承认买家感受、语气有温度、不机械
2. accuracy（准确度）：事实信息是否合理、不虚构承诺、不编造单号/金额
3. actionability（可操作性）：是否给出具体解决方案、时间节点、下一步动作
4. naturalness（自然度）：是否像真人美妆旗舰店客服说话、非AI模板腔

只输出JSON：{"empathy": N, "accuracy": N, "actionability": N, "naturalness": N, "comment": "一句话点评"}"""


def judge_reply(dialogue_context: str, reply_text: str) -> dict:
    user = f"【对话上下文】\n{dialogue_context}\n\n【AI生成的回复】\n{reply_text}"
    return chat_json(JUDGE_SYSTEM, user, tier="light", temperature=0.1)


def run(n: int = 20):
    dims = ["empathy", "accuracy", "actionability", "naturalness"]
    sessions = db.query("SELECT session_id FROM sessions ORDER BY RANDOM() LIMIT ?", (n,))
    results, skipped = [], 0
    for s in sessions:
        sid = s["session_id"]
        # 熔断：LLM 已降级（Key/模型名/网络问题）时立即中止，避免产出无意义评分
        if degraded["active"]:
            print(f"[中止] LLM 已降级：{degraded['reason']} —— 请检查 Key 与模型名后重试")
            break
        try:
            analysis = analyze_session(sid)
            replies = analysis["analysis"].get("replies", [])
            if not replies:
                continue
            # 取第一条回复评估
            reply = replies[0]["text"]
            # 构建简要上下文
            msgs = db.query(
                "SELECT role, text FROM chat_messages WHERE session_id=? ORDER BY seq LIMIT 6",
                (sid,))
            ctx = "\n".join(f"[{m['role']}] {m['text'] or ''}" for m in msgs)
            scores = judge_reply(ctx, reply)
            # 校验裁判输出完整（降级/解析失败时不记录，避免污染统计）
            if not all(isinstance(scores.get(k), (int, float)) for k in dims):
                skipped += 1
                print(f"  {sid}: 跳过（裁判输出无效）")
                continue
            scores["session_id"] = sid
            scores["scene"] = analysis["analysis"].get("scene", {})
            scores["rag_sources"] = [s["source"] for s in
                                     analysis.get("local_layer", {}).get("rag_sources", [])]
            results.append(scores)
            avg = sum(scores.get(k, 0) for k in ["empathy", "accuracy", "actionability", "naturalness"]) / 4
            print(f"  {sid}: E={scores.get('empathy')} A={scores.get('accuracy')} "
                  f"Act={scores.get('actionability')} N={scores.get('naturalness')} avg={avg:.1f}")
        except Exception as e:
            print(f"  {sid}: ERROR {e}")

    # 汇总
    if results:
        dims = ["empathy", "accuracy", "actionability", "naturalness"]
        print(f"\n=== 汇总（{len(results)} 条有效 / 跳过 {skipped} 条）===")
        for d in dims:
            vals = [r[d] for r in results if isinstance(r.get(d), (int, float))]
            if vals:
                print(f"  {d:15s}: avg={sum(vals)/len(vals):.2f}  min={min(vals)}  max={max(vals)}")
        all_avgs = [sum(r.get(d, 0) for d in dims) / 4 for r in results]
        print(f"  {'overall':15s}: avg={sum(all_avgs)/len(all_avgs):.2f}")

        # 有效样本过少时不覆盖既有结果（防止一次故障跑坏历史数据）
        if len(results) < max(5, n // 3):
            print(f"\n有效样本不足（{len(results)} < {max(5, n // 3)}），保留既有结果文件不覆盖")
            return

        # 保存。用 pathlib 的 write_text 而不是 open()：输出路径是硬编码常量，
        # 无任何外部输入；这样写也让"无路径穿越"成为代码事实。
        from pathlib import Path
        Path("data/eval_reply_scores.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n结果已保存: data/eval_reply_scores.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=20)
    args = parser.parse_args()
    run(args.n)
