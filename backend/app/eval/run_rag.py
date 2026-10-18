"""RAG 检索质量评测：以官方场景标签为预期，测 Top-k 命中率。

方法：对每个会话构造与线上一致的检索 query（场景 + 最近买家文本），
检索 Top-3，检查命中文档是否属于该场景的"应命中"文档集合。
输出 data/eval_rag.json，并打印总体与分类命中率。

用法：python -m app.eval.run_rag
"""
import json

from .. import db, rag
from ..config import DATA_DIR

# 大类 → 应命中文档（兜底映射）
EXPECTED_MAJOR = {
    "不良反应": ["02_不良反应处理SOP", "08_成分知识与配伍禁忌"],
    "补发换货": ["01_退换货与补发SOP"],
    "售后退货": ["01_退换货与补发SOP", "11_直播承诺与大促政策", "10_正品鉴别与批次规则"],
    "订单服务": ["05_订单服务与退款SOP"],
    "物流异常": ["03_物流异常处理SOP"],
    "物流服务": ["03_物流异常处理SOP"],
    "退款打款": ["05_订单服务与退款SOP", "11_直播承诺与大促政策"],
    "产品咨询": ["04_产品咨询与美妆知识", "07_产品手册",
                 "08_成分知识与配伍禁忌", "09_色号与肤色指南"],
    "会员服务": ["12_高频FAQ", "11_直播承诺与大促政策"],
    "其他服务": ["12_高频FAQ", "06_情绪应对与共情话术"],
}

# 小类 → 应命中文档（优先于大类）
EXPECTED_MINOR = {
    "质疑正品退货": ["10_正品鉴别与批次规则"],
    "正品鉴别咨询": ["10_正品鉴别与批次规则"],
    "仅退款疑似异常": ["11_直播承诺与大促政策"],
    "拆封少件拒收": ["11_直播承诺与大促政策", "01_退换货与补发SOP"],
    "直播间承诺纠纷": ["11_直播承诺与大促政策"],
    "保价申请被拒": ["11_直播承诺与大促政策"],
    "预售尾款咨询": ["11_直播承诺与大促政策"],
    "会员权益加赠补发": ["01_退换货与补发SOP", "11_直播承诺与大促政策"],
    "售后期关闭过敏退款": ["02_不良反应处理SOP", "11_直播承诺与大促政策", "12_高频FAQ"],
    "退货运费报销": ["11_直播承诺与大促政策", "12_高频FAQ"],
    "催发货": ["03_物流异常处理SOP", "12_高频FAQ"],
    "物流查询": ["03_物流异常处理SOP", "12_高频FAQ"],
    "漏发赠品": ["01_退换货与补发SOP", "12_高频FAQ"],
    "大促价保补差": ["11_直播承诺与大促政策"],
    "退款金额少退补打": ["05_订单服务与退款SOP"],
    "退款迟迟不到账": ["05_订单服务与退款SOP"],
    "孕妇可用咨询": ["08_成分知识与配伍禁忌"],
    "成分与肤质适配": ["08_成分知识与配伍禁忌"],
    "色号选择": ["09_色号与肤色指南"],
    "色号不合适退货": ["09_色号与肤色指南"],
    "使用方法": ["04_产品咨询与美妆知识", "08_成分知识与配伍禁忌"],
    "好评回访": ["06_情绪应对与共情话术", "12_高频FAQ"],
    "积分兑换咨询": ["12_高频FAQ", "11_直播承诺与大促政策"],
    "过敏就医": ["02_不良反应处理SOP"],
    "泛红刺痒": ["02_不良反应处理SOP"],
    "闷痘爆痘": ["02_不良反应处理SOP"],
}


def _expected(major: str, minor: str) -> list[str]:
    return EXPECTED_MINOR.get(minor) or EXPECTED_MAJOR.get(major, [])


def run() -> dict:
    sessions = db.query("SELECT * FROM sessions ORDER BY session_id")
    results, misses = [], []
    for s in sessions:
        sid = s["session_id"]
        msgs = db.query(
            "SELECT text FROM chat_messages WHERE session_id=? AND role='买家'"
            " AND text IS NOT NULL AND text != '' ORDER BY seq", (sid,))
        buyer_texts = [m["text"] for m in msgs]
        query = f"{s['scene_major']} {s['scene_minor']} {' '.join(buyer_texts[-3:])}"
        hits = rag.retrieve(query, top_k=3, scene_hint=s["scene_minor"])
        sources = [h["source"] for h in hits]
        expected = _expected(s["scene_major"], s["scene_minor"])
        hit1 = bool(sources) and sources[0] in expected
        hit3 = any(src in expected for src in sources)
        results.append({"session_id": sid, "scene": f"{s['scene_major']}/{s['scene_minor']}",
                        "sources": sources, "expected": expected,
                        "hit@1": hit1, "hit@3": hit3})
        if not hit3:
            misses.append(results[-1])

    n = len(results)
    hit1 = sum(r["hit@1"] for r in results) / n if n else 0
    hit3 = sum(r["hit@3"] for r in results) / n if n else 0

    # 按大类细分
    by_major = {}
    for r in results:
        major = r["scene"].split("/")[0]
        d = by_major.setdefault(major, {"n": 0, "hit3": 0})
        d["n"] += 1
        d["hit3"] += r["hit@3"]
    for major, d in by_major.items():
        d["hit3_rate"] = round(d["hit3"] / d["n"], 3)

    out = {"task": "rag_retrieval", "n": n,
           "hit@1": round(hit1, 3), "hit@3": round(hit3, 3),
           "by_major": by_major, "misses": misses[:10]}
    (DATA_DIR / "eval_rag.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    out = run()
    print(f"[rag/holdout-all] n={out['n']} 命中@1={out['hit@1']} 命中@3={out['hit@3']}")
    for major, d in sorted(out["by_major"].items(), key=lambda x: x[1]["hit3_rate"]):
        print(f"  {major}: {d['hit3_rate']:.2f} ({d['hit3']}/{d['n']})")
    if out["misses"]:
        print(f"  未命中样例（最多10条）:")
        for m in out["misses"][:5]:
            print(f"    {m['session_id']} {m['scene']} → 实得 {m['sources'][:2]}")
    print("→ eval_rag.json")
