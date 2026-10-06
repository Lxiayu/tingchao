"""评测集划分：138 会话按官方 scene_minor 分层抽样 → dev（调优）/ holdout（留出汇报）。

固定随机种子保证可复现；每个小类至少留 1 个进 holdout，整体约 7:3。
用法：python -m app.eval.split
"""
import json
import random
from collections import defaultdict

from .. import db
from ..config import DATA_DIR

SPLIT_PATH = DATA_DIR / "eval_split.json"
SEED = 42
HOLDOUT_RATIO = 0.3


def make_split(seed=SEED) -> dict:
    rows = db.query("SELECT session_id, scene_major, scene_minor FROM sessions")
    by_minor = defaultdict(list)
    for r in rows:
        by_minor[r["scene_minor"]].append(r["session_id"])

    rng = random.Random(seed)
    dev, holdout = [], []
    for minor, sids in sorted(by_minor.items()):
        sids = sorted(sids)
        rng.shuffle(sids)
        n_hold = max(1, round(len(sids) * HOLDOUT_RATIO))
        holdout += sids[:n_hold]
        dev += sids[n_hold:]

    split = {"seed": seed, "dev": sorted(dev), "holdout": sorted(holdout),
             "n_dev": len(dev), "n_holdout": len(holdout)}
    SPLIT_PATH.write_text(json.dumps(split, ensure_ascii=False, indent=1))
    return split


def load_split() -> dict:
    if not SPLIT_PATH.exists():
        return make_split()
    return json.loads(SPLIT_PATH.read_text())


if __name__ == "__main__":
    s = make_split()
    print(f"dev={s['n_dev']}  holdout={s['n_holdout']}  → {SPLIT_PATH}")
