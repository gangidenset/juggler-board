"""設定推測のバックテスト。

実際の設定は公表されないため、蓄積データだけで「的中率」を出すことはできない。
そこで次の2つを分けて行う:

1. simulate(): 機種スペックから「設定が分かっている」疑似データを乱数で作り、推測エンジンが
   回転数に応じてどの程度判別できるかを測る（エンジンの性能確認。実ホールの的中率ではない）
2. predictive_check(): 実データで「ある日に設定4以上の確率が高いと推測された台」の、
   同じ台の次に記録された営業日の成績（REG確率・差枚）を、その他の台と比べる（設定の据え置きがあれば差が出る。
   差が出なくても推測が外れているとは言えない＝参考値）
"""
from __future__ import annotations

import math
import random
from collections import defaultdict

from .estimator import UNIFORM_PRIOR, estimate
from .models import SETTINGS


def _poisson(rng: random.Random, lam: float) -> int:
    # Knuth 法は λ が大きいと遅いので正規近似（λ>50）を使う
    if lam > 50:
        return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


def simulate(model, games_list=(2000, 4000, 6000, 8000), trials: int = 2000, prior=None, seed: int = 1) -> dict:
    """設定を一様に選んで疑似データを作り、推測結果と照合する。"""
    rng = random.Random(seed)
    pri = prior or UNIFORM_PRIOR
    rows = []
    for g in games_list:
        exact = hi_ok = 0
        brier = 0.0
        calib = defaultdict(lambda: [0, 0])  # P(>=4) の帯 → [件数, 実際に4以上だった件数]
        for _ in range(trials):
            s = rng.choice(SETTINGS)
            big = _poisson(rng, g / model.spec[s]["big"])
            reg = _poisson(rng, g / model.spec[s]["reg"])
            e = estimate(model, g, big, reg, prior=pri, min_games=0)
            exact += int(e.best == s)
            truth_hi = s >= 4
            hi_ok += int((e.p_high >= 0.5) == truth_hi)
            brier += (e.p_high - (1.0 if truth_hi else 0.0)) ** 2
            b = min(9, int(e.p_high * 10))
            calib[b][0] += 1
            calib[b][1] += int(truth_hi)
        rows.append({
            "games": g, "trials": trials,
            "exact_setting_accuracy": round(exact / trials, 3),
            "high_low_accuracy": round(hi_ok / trials, 3),
            "brier_high": round(brier / trials, 4),
            "calibration": [{"p_high_band": f"{b/10:.1f}-{(b+1)/10:.1f}", "n": c[0],
                             "actual_high_rate": round(c[1] / c[0], 3) if c[0] else None}
                            for b, c in sorted(calib.items())],
        })
    return {"model_id": model.id, "prior": "均等（1/6ずつ）" if prior is None else "指定", "results": rows,
            "note": "疑似データ（設定を一様に選択）による推測エンジンの判別性能。実ホールでの的中率ではありません。"}


def predictive_check(conn, registry, store_id: int, min_games: int = 3000, threshold: float = 0.5) -> dict:
    rows = [dict(r) for r in conn.execute(
        """SELECT * FROM unit_days WHERE store_id=? AND is_juggler=1 AND model_id IS NOT NULL AND games IS NOT NULL
           AND big IS NOT NULL AND reg IS NOT NULL ORDER BY unit_no, business_date""", (store_id,))]
    by_unit = defaultdict(list)
    for r in rows:
        by_unit[r["unit_no"]].append(r)
    grp = {"high": [], "other": []}
    for unit, lst in by_unit.items():
        for a, b in zip(lst, lst[1:]):
            m = registry.get(a["model_id"])
            if m is None or a["model_id"] != b["model_id"] or a["games"] < min_games or b["games"] < min_games:
                continue
            e = estimate(m, a["games"], a["big"], a["reg"], min_games=0)
            grp["high" if e.p_high >= threshold else "other"].append(b)

    def stat(lst):
        if not lst:
            return {"n": 0}
        g = sum(x["games"] for x in lst)
        r = sum(x["reg"] for x in lst)
        diffs = [x["diff"] for x in lst if x["diff"] is not None]
        return {"n": len(lst), "next_reg_rate": round(g / r, 1) if r else None,
                "next_avg_diff": round(sum(diffs) / len(diffs)) if diffs else None}

    return {"store_id": store_id, "threshold": threshold, "high": stat(grp["high"]), "other": stat(grp["other"]),
            "note": "同じ台の次の記録日の成績比較（参考）。実際の設定は不明なので、これを推測の的中率とみなしてはいけません。"}
