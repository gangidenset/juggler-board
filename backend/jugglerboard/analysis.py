"""店舗別の傾向分析。

ここでは「差枚ベースの成績」と「設定推測ベースの指標」を必ず別の列として出す（混同しない）。
- 差枚ベース: 平均差枚・プラス台率など（取得元に差枚が無い台は集計から除外し、その件数も出す）
- 推測ベース: 混合EMで推定した「そのグループで設定4以上が使われていた割合」と、その台数換算
  （グループ内の台×日ごとに設定が違ってよいモデル。データの少ないグループは店舗全体の配分に寄せる）
すべての集計にサンプル数（台×日の件数・日数）と対象期間を付ける。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from . import db
from .estimator import em_setting_mix

WD = ["月", "火", "水", "木", "金", "土", "日"]  # date.weekday() の順
GROUP_EM_ALPHA = 20


def _rows(conn, store_id, start=None, end=None, model_id=None):
    q = "SELECT * FROM unit_days WHERE store_id=? AND is_juggler=1"
    a: list = [store_id]
    if start:
        q += " AND business_date>=?"
        a.append(start)
    if end:
        q += " AND business_date<=?"
        a.append(end)
    if model_id:
        q += " AND model_id=?"
        a.append(model_id)
    return [dict(r) for r in conn.execute(q + " ORDER BY business_date, unit_no", a)]


def _est_items(rows, registry, min_games):
    out = []
    for r in rows:
        m = registry.get(r.get("model_id"))
        if m and r.get("games") and r["games"] >= min_games and r.get("big") is not None and r.get("reg") is not None:
            out.append((m, r["games"], r["big"], r["reg"]))
    return out


def _summarize(rows, registry, min_games, base_pi=None):
    n = len(rows)
    diffs = [r["diff"] for r in rows if r.get("diff") is not None]
    games = [r["games"] for r in rows if r.get("games") is not None]
    tb = sum(r["big"] for r in rows if r.get("big") is not None and r.get("games"))
    tr = sum(r["reg"] for r in rows if r.get("reg") is not None and r.get("games"))
    tg = sum(r["games"] for r in rows if r.get("games") and r.get("big") is not None and r.get("reg") is not None)
    items = _est_items(rows, registry, min_games)
    em = None
    if len(items) >= 5:
        fit = em_setting_mix(items, base=base_pi, alpha=GROUP_EM_ALPHA if base_pi else 0, init=base_pi,
                             tol=1e-4, max_iter=150)
        if fit:
            pi = fit["pi"]
            em = {"pi": {str(k): round(v, 4) for k, v in pi.items()},
                  "high_share": round(pi[4] + pi[5] + pi[6], 4),
                  "high_units_est": round((pi[4] + pi[5] + pi[6]) * len(items), 1),
                  "n_used": len(items)}
    return {
        "n": n, "days": len({r["business_date"] for r in rows}), "units": len({r["unit_no"] for r in rows}),
        # 差枚ベース
        "diff_n": len(diffs),
        "avg_diff": round(sum(diffs) / len(diffs)) if diffs else None,
        "plus_rate": round(sum(1 for d in diffs if d > 0) / len(diffs), 3) if diffs else None,
        "good_count": sum(1 for d in diffs if d >= 1000),  # 差枚+1000枚以上（好成績台）
        "avg_games": round(sum(games) / len(games)) if games else None,
        # 合算確率（参考）
        "big_rate": round(tg / tb, 1) if tb else None, "reg_rate": round(tg / tr, 1) if tr else None,
        "combined_rate": round(tg / (tb + tr), 1) if (tb + tr) else None,
        # 推測ベース
        "estimate": em,
    }


def _base_pi(rows, registry, min_games):
    items = _est_items(rows, registry, min_games)
    fit = em_setting_mix(items, tol=1e-4, max_iter=200) if len(items) >= 5 else None
    return [fit["pi"][s] for s in range(1, 7)] if fit else None


def _group(rows, keyfn, registry, min_games, base_pi, order=None, label=None):
    g = defaultdict(list)
    for r in rows:
        k = keyfn(r)
        if k is not None:
            g[k].append(r)
    keys = order if order is not None else sorted(g)
    out = []
    for k in keys:
        if k not in g:
            continue
        s = _summarize(g[k], registry, min_games, base_pi)
        s["key"] = k
        s["label"] = label(k) if label else str(k)
        out.append(s)
    return out


def analyze(conn, registry, store_id: int, kind: str = "overview", start: str | None = None, end: str | None = None,
            model_id: str | None = None) -> dict:
    min_games = int(db.get_setting(conn, "estimate.min_games") or 3000)
    rows = _rows(conn, store_id, start, end, model_id)
    period = {"start": rows[0]["business_date"] if rows else start, "end": rows[-1]["business_date"] if rows else end}
    base_pi = _base_pi(rows, registry, min_games)
    res = {"store_id": store_id, "kind": kind, "period": period, "model_id": model_id, "min_games": min_games,
           "total": _summarize(rows, registry, min_games), "groups": [],
           "notes": ["平均差枚・プラス台率・好成績台数（差枚+1000以上）は差枚ベースの成績で、設定推測とは別物です。",
                     "「高設定割合（推定）」は混合EMで推定した設定4以上の使用割合です。G数が最低G数未満の台は推測に使いません。",
                     "サンプル数（n）が少ないグループの推定は店舗全体の配分に寄せています。"]}
    name_of = lambda mid: (registry.get(mid).name if registry.get(mid) else (mid or "(機種マスタ未登録)"))  # noqa: E731
    if kind in ("overview", "model"):
        res["groups"] = _group(rows, lambda r: r.get("model_id") or ("?" + (r.get("model_name_raw") or "")),
                               registry, min_games, base_pi,
                               label=lambda k: name_of(k) if not k.startswith("?") else f"{k[1:]}（マスタ未登録）")
    elif kind == "unit":
        res["groups"] = _group(rows, lambda r: r["unit_no"], registry, min_games, base_pi,
                               label=lambda k: f"{k}番台")
        model_by_unit = {}
        for r in rows:
            model_by_unit[r["unit_no"]] = name_of(r.get("model_id")) if r.get("model_id") else r.get("model_name_raw")
        for g in res["groups"]:
            g["model_name"] = model_by_unit.get(g["key"])
    elif kind == "weekday":
        res["groups"] = _group(rows, lambda r: date.fromisoformat(r["business_date"]).weekday(), registry,
                               min_games, base_pi, order=list(range(7)), label=lambda k: WD[k] + "曜")
    elif kind == "day":
        res["groups"] = _group(rows, lambda r: int(r["business_date"][8:10]), registry, min_games, base_pi,
                               order=list(range(1, 32)), label=lambda k: f"{k}日")
    elif kind == "tail":
        res["groups"] = _group(rows, lambda r: int(r["business_date"][9]), registry, min_games, base_pi,
                               order=list(range(10)), label=lambda k: f"末尾{k}の日")
    elif kind == "event":
        ev = defaultdict(list)
        for e in conn.execute("SELECT date, label FROM event_days WHERE store_id=?", (store_id,)):
            ev[e["date"]].append(e["label"])
        res["groups"] = _group(rows, lambda r: "特定日" if r["business_date"] in ev else "通常日", registry,
                               min_games, base_pi, order=["特定日", "通常日"])
        res["events"] = [{"date": d, "labels": v} for d, v in sorted(ev.items())]
        if not ev:
            res["notes"].append("特定日が登録されていません。確認できた特定日（イベント日など）だけを登録してください。")
    elif kind == "date":
        res["groups"] = _group(rows, lambda r: r["business_date"], registry, min_games, base_pi)
    else:
        raise ValueError(f"未知の分析種別: {kind}")
    return res
