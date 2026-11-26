"""高設定候補ランキング（設定推測確率で並べる。差枚順ではない）。"""
from __future__ import annotations

import json

from . import db
from .db import now_iso
from .estimator import estimate, prior_key
from .priors import prior_for

RANK_METRICS = {
    "p_high": "設定4以上の確率",
    "p_top": "設定5・6の確率",
    "expected": "期待設定（1〜6の加重平均）",
}


def estimate_unit_day(conn, registry, ud: dict, min_games: int, persist: bool = True) -> dict | None:
    model = registry.get(ud.get("model_id"))
    if model is None:
        return None
    pri, prior_note = prior_for(conn, registry, ud["store_id"], ud["business_date"], model.id)
    est = estimate(model, ud.get("games"), ud.get("big"), ud.get("reg"), prior=pri, diff=ud.get("diff"), min_games=min_games)
    if est is None:
        return None
    d = est.to_dict()
    d["evidence"]["prior_note"] = prior_note
    if ud.get("model_match") == "partial":
        d["evidence"]["notes"].append(
            f"機種名「{ud.get('model_name_raw')}」はマスタの別名の部分一致で「{model.name}」と判定しました。"
            "世代違い（スペック違い）の可能性があるため、機種マスタで確認してください。")
    if persist and ud.get("id"):
        conn.execute(
            """INSERT INTO estimates(unit_day_id,model_id,spec_version,prior_key,prior,posterior,best,p_high,expected,
               confidence,evidence,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(unit_day_id,spec_version,prior_key) DO UPDATE SET posterior=excluded.posterior,
               best=excluded.best, p_high=excluded.p_high, expected=excluded.expected, confidence=excluded.confidence,
               evidence=excluded.evidence, created_at=excluded.created_at""",
            (ud["id"], model.id, model.spec_version, prior_key(pri), json.dumps(pri), json.dumps(d["probs"]),
             est.best, est.p_high, est.expected, est.reliability, json.dumps(d["evidence"], ensure_ascii=False),
             now_iso()))
    return d


def ranking(conn, registry, store_id: int, business_date: str, model_id: str | None = None,
            metric: str = "p_high", persist: bool = True) -> dict:
    if metric not in RANK_METRICS:
        metric = "p_high"
    min_games = int(db.get_setting(conn, "estimate.min_games") or 3000)
    store = conn.execute("SELECT name FROM stores WHERE id=?", (store_id,)).fetchone()
    q = "SELECT * FROM unit_days WHERE store_id=? AND business_date=? AND is_juggler=1"
    args = [store_id, business_date]
    if model_id:
        q += " AND model_id=?"
        args.append(model_id)
    rows = [dict(r) for r in conn.execute(q + " ORDER BY unit_no", args)]
    ranked, insufficient, not_estimable = [], [], []
    for ud in rows:
        model = registry.get(ud.get("model_id"))
        base = {
            "store_name": store["name"] if store else None, "business_date": ud["business_date"],
            "unit_no": ud["unit_no"], "model_id": ud.get("model_id"),
            "model_name": model.name if model else ud.get("model_name_raw"),
            "model_name_raw": ud.get("model_name_raw"), "model_match": ud.get("model_match"),
            "games": ud.get("games"), "big": ud.get("big"), "reg": ud.get("reg"), "diff": ud.get("diff"),
            "big_rate": round(ud["games"] / ud["big"], 1) if ud.get("games") and ud.get("big") else None,
            "reg_rate": round(ud["games"] / ud["reg"], 1) if ud.get("games") and ud.get("reg") else None,
            "combined_rate": round(ud["games"] / (ud["big"] + ud["reg"]), 1)
            if ud.get("games") and ud.get("big") is not None and ud.get("reg") is not None and (ud["big"] + ud["reg"]) > 0 else None,
            "source": ud.get("source"), "source_url": ud.get("source_url"), "fetched_at": ud.get("fetched_at"),
        }
        est = estimate_unit_day(conn, registry, ud, min_games, persist=persist)
        if est is None:
            reason = ("機種マスタ未登録（スペック不明）" if model is None
                      else "BIG・REG・総回転数のいずれかが取得元に無い")
            not_estimable.append({**base, "reason": reason})
            continue
        item = {**base, "probs": est["probs"], "best": est["best"], "best_p": est["best_p"],
                "expected": est["expected"], "p_high": est["p_high"], "p_top": est["p_top"],
                "reliability": est["reliability"], "evidence": est["evidence"]}
        (insufficient if est["insufficient"] else ranked).append(item)
    key = lambda x: (-x[metric], -x["games"])  # noqa: E731
    ranked.sort(key=key)
    insufficient.sort(key=key)
    for i, it in enumerate(ranked, 1):
        it["rank"] = i
    if persist:
        conn.commit()
    return {"store_id": store_id, "store_name": store["name"] if store else None, "business_date": business_date,
            "model_id": model_id, "metric": metric, "metric_label": RANK_METRICS[metric], "min_games": min_games,
            "ranked": ranked, "insufficient": insufficient, "not_estimable": not_estimable}
