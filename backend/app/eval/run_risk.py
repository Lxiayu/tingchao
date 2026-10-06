"""高危会话识别评测：只凭聊天文本，能否提前识别出会升级成高危工单的会话？

Ground truth（工单反推，技术方案 §五）：会话关联工单中存在
  客诉加急 / 是否异常 / 不良反应类工单 → 该会话为高危正类。
预测端刻意不看任何工单/订单数据（否则与 GT 同源、评测无意义），
只用 sentiment.py 的 0-token 领域风险模式（维权升级/投诉意向/不良反应/欺诈质疑）。
规则在 dev 上调，dev/holdout 分开报告，holdout 为最终口径。

用法：python -m app.eval.run_risk
"""
import json

from .. import db, sentiment
from ..config import DATA_DIR
from . import metrics
from .split import load_split


def gt_labels() -> dict:
    rows = db.query("""
        SELECT s.session_id,
          MAX(CASE WHEN t.urgent=1 OR t.abnormal=1 OR t.ticket_type='不良反应'
              THEN 1 ELSE 0 END) risky
        FROM sessions s LEFT JOIN tickets t ON t.session_id=s.session_id
        GROUP BY s.session_id""")
    return {r["session_id"]: bool(r["risky"]) for r in rows}


def predict_from_text(session_id: str) -> tuple[bool, str]:
    msgs = db.query(
        "SELECT text FROM chat_messages WHERE session_id=? AND role='买家' "
        "AND content_type!='图片' AND text IS NOT NULL ORDER BY seq", (session_id,))
    text = "\n".join(m["text"] for m in msgs)
    hits = sentiment.risk_hits(text)
    return bool(hits), ",".join(hits)


def run() -> dict:
    gt = gt_labels()
    split = load_split()
    holdout = set(split["holdout"])
    preds = []
    for sid, risky in sorted(gt.items()):
        p, why = predict_from_text(sid)
        preds.append({"session_id": sid, "gt": risky, "pred": p, "why": why,
                      "split": "holdout" if sid in holdout else "dev"})

    def prf_of(subset):
        sub = [p for p in preds if subset == "all" or p["split"] == subset]
        r = metrics.binary_prf([p["gt"] for p in sub], [p["pred"] for p in sub])
        return {"n": len(sub), "positives": sum(p["gt"] for p in sub), **r}

    result = {"task": "risk", "backend": "text-only(0 token)",
              "all": prf_of("all"), "dev": prf_of("dev"), "holdout": prf_of("holdout"),
              "false_negatives": [p["session_id"] for p in preds if p["gt"] and not p["pred"]],
              "false_positives": [p["session_id"] for p in preds if not p["gt"] and p["pred"]],
              "predictions": preds}
    out = DATA_DIR / "eval_risk_text.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    for k in ("dev", "holdout", "all"):
        r = result[k]
        print(f"[risk/text-only/{k}] n={r['n']} 正类={r['positives']} "
              f"P={r['precision']} R={r['recall']} F1={r['f1']}")
    return result


if __name__ == "__main__":
    run()
