"""P0 回放：逐条买家消息跑本地候选与路由，输出可复现指标。

用法（backend 目录）：python scripts/replay_routing.py
输出：reports/P0_replay_metrics.json
"""
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, suggestions  # noqa: E402

OUT = Path(__file__).resolve().parent.parent.parent / "reports" / "P0_replay_metrics.json"


def main():
    rows = db.query(
        "SELECT session_id, seq, text, scene_major, scene_minor FROM chat_messages"
        " WHERE role='买家' AND text IS NOT NULL AND text != '' ORDER BY session_id, seq")
    latencies, routes, scene_ok, stage_ok, sendable, with_items = [], Counter(), 0, 0, 0, 0
    detail = []
    for r in rows:
        out = suggestions.suggest(r["session_id"], r["seq"])
        if "error" in out:
            continue
        items = out.get("items") or []
        routes[out["route"]] += 1
        latencies.append(out["latency_ms"])
        if items:
            with_items += 1
            top = items[0]
            if top.get("scene_minor") == r["scene_minor"] or top.get("scene_major") == r["scene_major"]:
                scene_ok += 1
            if top.get("stage") == out.get("stage") or out.get("stage") in ("通用", "首响"):
                stage_ok += 1
            if top.get("sendable"):
                sendable += 1
        detail.append({
            "session_id": r["session_id"], "seq": r["seq"],
            "status": out.get("status"), "route": out["route"],
            "items": len(items),
            "top_scene": items[0].get("scene_minor") if items else None,
            "top_match": items[0].get("match") if items else None,
            "latency_ms": out["latency_ms"],
        })

    n = len(detail)
    handled = routes.get("handled", 0)
    actionable = n - handled
    denom = actionable or 1
    lat_sorted = sorted(latencies)
    p50 = statistics.median(lat_sorted) if lat_sorted else 0
    p95 = lat_sorted[int(len(lat_sorted) * 0.95) - 1] if lat_sorted else 0
    metrics = {
        "n_messages": n,
        "handled_messages": handled,
        "actionable_messages": actionable,
        "routes": dict(routes),
        "handled_ratio": round(handled / n, 3) if n else 0,
        "cloud_ratio": round(routes.get("cloud", 0) / denom, 3),
        "local_ratio": round(routes.get("local", 0) / denom, 3),
        "clarify_ratio": round(routes.get("clarify", 0) / denom, 3),
        "with_items_rate": round(with_items / denom, 3) if denom else 0,
        "sendable_rate": round(sendable / denom, 3) if denom else 0,
        "top1_scene_consistency": round(scene_ok / with_items, 3) if with_items else 0,
        "top1_stage_consistency": round(stage_ok / with_items, 3) if with_items else 0,
        "p50_latency_ms": round(p50, 2),
        "p95_latency_ms": round(p95, 2),
        "detail": detail[:200],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in metrics.items() if k != "detail"},
                     ensure_ascii=False, indent=1))
    print("→", OUT)


if __name__ == "__main__":
    main()
