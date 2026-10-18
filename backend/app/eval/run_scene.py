"""场景识别评测：官方 scene_major/minor 标签为 ground truth。

预测只用买家消息文本（官方标签绝不进入模型输入，见 trajectory.compact_context 注释）。
用法：
  python -m app.eval.run_scene --backend rule            # 0-token 关键词基线
  python -m app.eval.run_scene --backend llm             # qwen-flash（light 档，需 DASHSCOPE_API_KEY）
  python -m app.eval.run_scene --backend rule --split dev
结果落盘 data/eval_scene_<backend>_<split>.json，供 report.py 汇总。
"""
import argparse
import json
import time

from .. import config, db, scene
from ..config import DATA_DIR
from . import metrics
from .split import load_split


def get_buyer_text(session_id: str) -> str:
    msgs = db.query(
        "SELECT text FROM chat_messages WHERE session_id=? AND role='买家' "
        "AND content_type!='图片' AND text IS NOT NULL ORDER BY seq", (session_id,))
    return "\n".join(m["text"] for m in msgs[:8])


def run(backend: str, split_name: str) -> dict:
    split = load_split()
    sids = split["dev"] + split["holdout"] if split_name == "all" else split[split_name]
    gt = {r["session_id"]: r for r in db.query(
        "SELECT session_id, scene_major, scene_minor FROM sessions")}

    preds, t0 = [], time.time()
    for i, sid in enumerate(sids):
        text = get_buyer_text(sid)
        if backend == "llm":
            if config.LLM_MOCK:
                raise SystemExit("未配置 DASHSCOPE_API_KEY，无法运行 llm 后端（请填 backend/.env）")
            p = scene.classify_llm(text)
        else:
            p = scene.classify_rule(text)
        preds.append({"session_id": sid, "pred_major": p["major"], "pred_minor": p["minor"],
                      "gt_major": gt[sid]["scene_major"], "gt_minor": gt[sid]["scene_minor"],
                      "method": p.get("method", backend)})
        if backend == "llm" and (i + 1) % 20 == 0:
            print(f"  {i+1}/{len(sids)} ...")

    y_maj_t = [p["gt_major"] for p in preds]
    y_maj_p = [p["pred_major"] for p in preds]
    y_min_t = [p["gt_minor"] for p in preds]
    y_min_p = [p["pred_minor"] for p in preds]
    result = {
        "task": "scene", "backend": backend, "split": split_name, "n": len(preds),
        "elapsed_s": round(time.time() - t0, 1),
        "major": {"accuracy": round(metrics.accuracy(y_maj_t, y_maj_p), 3),
                  "macro_f1": round(metrics.macro_f1(y_maj_t, y_maj_p), 3)},
        "minor": {"accuracy": round(metrics.accuracy(y_min_t, y_min_p), 3),
                  "macro_f1": round(metrics.macro_f1(y_min_t, y_min_p), 3)},
        "top_confusions_minor": metrics.top_confusions(y_min_t, y_min_p),
        "per_class_major": metrics.per_class_report(y_maj_t, y_maj_p),
        "predictions": preds,
    }
    out = DATA_DIR / f"eval_scene_{backend}_{split_name}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(f"[scene/{backend}/{split_name}] n={result['n']} "
          f"大类 acc={result['major']['accuracy']} F1={result['major']['macro_f1']} | "
          f"小类 acc={result['minor']['accuracy']} F1={result['minor']['macro_f1']} → {out.name}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["rule", "llm"], default="rule")
    ap.add_argument("--split", choices=["dev", "holdout", "all"], default="holdout")
    args = ap.parse_args()
    run(args.backend, args.split)
