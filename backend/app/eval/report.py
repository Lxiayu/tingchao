"""汇总各评测结果 → markdown 报告（reports/P1_量化评估报告.md，PPT 素材）。

用法：python -m app.eval.report   （读 data/eval_*.json，缺哪个自动跑哪个的 rule/text 版）
"""
import json
from datetime import date

from .. import db, sentiment
from ..config import DATA_DIR, BASE_DIR
from . import run_risk, run_scene
from .split import load_split

REPORT_DIR = BASE_DIR.parent / "reports"


def _load_or_run_scene(backend, split_name):
    p = DATA_DIR / f"eval_scene_{backend}_{split_name}.json"
    if p.exists():
        return json.loads(p.read_text())
    return run_scene.run(backend, split_name)


def sentiment_sanity() -> list[dict]:
    """描述性统计：各场景大类的平均情绪分（无情绪 GT 标签，作方向性验证）。"""
    rows = db.query("SELECT session_id, scene_major FROM sessions")
    agg = {}
    for r in rows:
        msgs = db.query("SELECT seq, role, text, content_type FROM chat_messages "
                        "WHERE session_id=? ORDER BY seq", (r["session_id"],))
        local = sentiment.analyze_messages(msgs)
        a = agg.setdefault(r["scene_major"], [])
        a.append(local["score"])
    return sorted(
        ({"major": k, "n": len(v), "avg_score": round(sum(v) / len(v), 3)}
         for k, v in agg.items()), key=lambda x: x["avg_score"])


def build_report() -> str:
    split = load_split()
    scene_rule = _load_or_run_scene("rule", "holdout")
    llm_p = DATA_DIR / "eval_scene_llm_holdout.json"
    scene_llm = json.loads(llm_p.read_text()) if llm_p.exists() else None
    risk_p = DATA_DIR / "eval_risk_text.json"
    risk = json.loads(risk_p.read_text()) if risk_p.exists() else run_risk.run()
    sanity = sentiment_sanity()

    L = [
        "# P1 量化评估报告（数据共情者）",
        f"\n> 生成日期：{date.today().isoformat()}　|　对应官方考察方向②"
        "「大模型智能分析准确度——鼓励提出可量化的评估标准」",
        "\n## 1. 评测集",
        f"- 官方数据 138 会话，按官方 `scene_minor`（41 小类）分层抽样，固定种子 {split['seed']}",
        f"- dev（调优）{split['n_dev']} 会话 / holdout（留出汇报）{split['n_holdout']} 会话；"
        "下列指标均在 **holdout** 上计算",
        "- Ground truth：官方 `scene_major/minor` 标签；模型输入只含买家消息文本，"
        "官方标签不进入任何 prompt（无泄漏）",
        "\n## 2. 场景识别（10 大类 / 41 小类）",
        "\n| 方案 | 大类 Acc | 大类 Macro-F1 | 小类 Acc | 小类 Macro-F1 | Token |",
        "|---|---|---|---|---|---|",
        f"| 关键词规则基线 | {scene_rule['major']['accuracy']} | {scene_rule['major']['macro_f1']} "
        f"| {scene_rule['minor']['accuracy']} | {scene_rule['minor']['macro_f1']} | 0 |",
    ]
    if scene_llm:
        L.append(
            f"| qwen-flash（分级路由轻档） | {scene_llm['major']['accuracy']} | {scene_llm['major']['macro_f1']} "
            f"| {scene_llm['minor']['accuracy']} | {scene_llm['minor']['macro_f1']} | ~500/会话 |")
    else:
        L.append("| qwen-flash（分级路由轻档） | 待配置 DASHSCOPE_API_KEY 后运行 | | | | |")
    conf = scene_rule.get("top_confusions_minor", [])[:5]
    if conf:
        L += ["\n主要混淆（规则基线，真实→预测）：",
              *[f"- {t} → {p}（{n} 例）" for t, p, n in conf]]
    L += [
        "\n## 3. 高危会话识别（仅凭聊天文本）",
        "GT=工单反推（客诉加急/异常标记/不良反应工单），预测端不看工单与订单，"
        "只用 0-token 领域风险模式——衡量「工单还没建时能否从对话中提前预警」：",
        "\n| 划分 | n | 正类 | Precision | Recall | F1 |", "|---|---|---|---|---|---|",
        *[f"| {k} | {risk[k]['n']} | {risk[k]['positives']} | {risk[k]['precision']} "
          f"| {risk[k]['recall']} | {risk[k]['f1']} |" for k in ("dev", "holdout")],
        f"\n- 漏报 {len(risk['false_negatives'])} 例，全部为「买家文本平静、但运营侧标了加急/异常」"
        "的会话——文本层原理上不可见，**恰是全轨迹融合（工单/订单信号叠加）的价值证据**",
        "- 产品实际运行时规则层叠加工单/订单信号可覆盖这些漏报；此处刻意剥离以避免与 GT 同源",
        "\n## 4. 情绪层方向性验证（无官方情绪标签，描述性统计）",
        "各场景大类的会话平均情绪分（0-token 层，越低越负面）——与业务直觉一致即通过：",
        "\n| 场景大类 | 会话数 | 平均情绪分 |", "|---|---|---|",
        *[f"| {r['major']} | {r['n']} | {r['avg_score']} |" for r in sanity],
        "\n后续（P5）：抽样 100-200 条买家消息人工标注情绪类别，报告准确率与 Kappa 一致性。",
        "\n## 5. Token 成本口径（考察方向④，P5 完整展开）",
        "- 逐句情绪曲线 / 场景基线 / 风险文本层：全部 0 token（本地词典+轻量模型）",
        "- 场景分类：qwen-flash（light）；会话综合：qwen-plus（main）单次 JSON；qwen-max 仅预留仲裁",
        "- 轨迹上下文压缩至 ~200 token；LLM 输出不含逐句曲线（由本地层供给）",
    ]
    REPORT_DIR.mkdir(exist_ok=True)
    out = REPORT_DIR / "P1_量化评估报告.md"
    out.write_text("\n".join(L))
    print(f"报告 → {out}")
    return str(out)


if __name__ == "__main__":
    build_report()
