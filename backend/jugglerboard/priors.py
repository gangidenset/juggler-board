"""設定推測に使う事前確率の決定。

manual  : 設定画面の値（既定は既存アプリと同じ 65/15/5/5/5/5）
store_em: その店舗の「対象日の前日まで180日」のデータから、混合EMで機種別の設定配分を推定して使う
          （対象日以降のデータは使わない。データが30件未満なら manual にフォールバック）
"""
from __future__ import annotations

from datetime import date, timedelta

from . import db
from .estimator import EM_MIN_GAMES, em_setting_mix, floored, normalize_prior

AUTO_PRIOR_DAYS = 180
AUTO_PRIOR_ALPHA = 100


def prior_for(conn, registry, store_id: int, business_date: str, model_id: str | None) -> tuple[dict, str]:
    """(事前確率, 説明) を返す。"""
    mode = db.get_setting(conn, "estimate.prior_mode")
    manual = normalize_prior(db.get_setting(conn, "estimate.prior"))
    if mode != "store_em":
        return manual, "手入力の事前確率"
    res = _store_em(conn, registry, store_id, business_date)
    if res is None:
        return manual, "店舗データ不足のため手入力の事前確率"
    all_pi, by_model, n = res
    if model_id and model_id in by_model:
        return by_model[model_id], f"店舗の過去{AUTO_PRIOR_DAYS}日（{n}件）から推定した機種別配分"
    return all_pi, f"店舗の過去{AUTO_PRIOR_DAYS}日（{n}件）から推定した全機種配分"


def _store_em(conn, registry, store_id, business_date):
    end = (date.fromisoformat(business_date) - timedelta(days=1)).isoformat()
    start = (date.fromisoformat(business_date) - timedelta(days=AUTO_PRIOR_DAYS)).isoformat()
    rows = conn.execute(
        """SELECT model_id, games, big, reg FROM unit_days WHERE store_id=? AND business_date BETWEEN ? AND ?
           AND model_id IS NOT NULL AND games>=? AND big IS NOT NULL AND reg IS NOT NULL""",
        (store_id, start, end, EM_MIN_GAMES)).fetchall()
    key = (store_id, start, end, len(rows), sum(r["games"] for r in rows))
    return _cached_em(key, tuple((r["model_id"], r["games"], r["big"], r["reg"]) for r in rows), registry)


_cache: dict = {}


def _cached_em(key, rows, registry):
    if key in _cache:
        return _cache[key]
    items = [(registry.get(m), g, b, r) for (m, g, b, r) in rows if registry.get(m)]
    allfit = em_setting_mix(items, tol=1e-5)
    out = None
    if allfit and allfit["n"] >= 30:
        base = [allfit["pi"][s] for s in range(1, 7)]
        by_model = {}
        for mid in {it[0].id for it in items}:
            sub = [it for it in items if it[0].id == mid]
            fit = em_setting_mix(sub, base=base, alpha=AUTO_PRIOR_ALPHA, init=base, tol=1e-5, max_iter=200)
            if fit:
                by_model[mid] = floored(fit["pi"])
        out = (floored(allfit["pi"]), by_model, allfit["n"])
    if len(_cache) > 256:
        _cache.clear()
    _cache[key] = out
    return out

