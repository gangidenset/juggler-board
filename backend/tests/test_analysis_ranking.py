from datetime import date

from jugglerboard.analysis import analyze
from jugglerboard.backtest import predictive_check, simulate
from jugglerboard.collector import run_collection
from jugglerboard.ranking import ranking
from jugglerboard.store import create_store


def load_all(app, demo_store):
    run_collection(app.conn, app.registry, app.provider_factory, mode="range", start=date(2026, 9, 1),
                   end=date(2026, 10, 30), today=date(2026, 10, 30), sleep=lambda s: None)


def test_ranking_sorted_by_probability_not_diff(app, demo_store):
    load_all(app, demo_store)
    r = ranking(app.conn, app.registry, demo_store["id"], "2026-09-05")  # 土曜
    ph = [x["p_high"] for x in r["ranked"]]
    assert ph == sorted(ph, reverse=True)
    assert all(x["games"] >= r["min_games"] for x in r["ranked"])
    assert all(x["games"] < r["min_games"] for x in r["insufficient"])
    assert {x["reason"] for x in r["not_estimable"]} == {"機種マスタ未登録（スペック不明）"}
    x = r["ranked"][0]
    for k in ("rank", "store_name", "model_name", "unit_no", "games", "big", "reg", "big_rate", "reg_rate", "diff",
              "probs", "best", "reliability", "evidence"):
        assert k in x
    assert abs(sum(x["probs"].values()) - 1) < 1e-9


def test_saturday_trend_is_visible(app, demo_store):
    """疑似データには「1001〜1006番は土曜に設定6」を仕込んでいる → 曜日別・台番別で見えるか。"""
    load_all(app, demo_store)
    wd = analyze(app.conn, app.registry, demo_store["id"], "weekday")
    sat = next(g for g in wd["groups"] if g["key"] == 5)
    others = [g for g in wd["groups"] if g["key"] != 5]
    assert sat["estimate"]["high_share"] > max(g["estimate"]["high_share"] for g in others)
    assert wd["period"] == {"start": "2026-09-01", "end": "2026-10-30"}
    assert wd["total"]["n"] == 60 * 32 and wd["total"]["days"] == 60
    unit = analyze(app.conn, app.registry, demo_store["id"], "unit")
    assert len(unit["groups"]) == 32 and all("model_name" in g for g in unit["groups"])
    for kind in ("overview", "day", "tail", "event", "date"):
        res = analyze(app.conn, app.registry, demo_store["id"], kind)
        assert res["groups"]


def test_event_days(app, demo_store):
    load_all(app, demo_store)
    for d in ("2026-09-05", "2026-09-12", "2026-09-19"):
        app.conn.execute("INSERT INTO event_days(store_id,date,label,source) VALUES(?,?,?,?)", (demo_store["id"], d, "テスト特定日", "テスト"))
    res = analyze(app.conn, app.registry, demo_store["id"], "event")
    keys = {g["key"]: g for g in res["groups"]}
    assert keys["特定日"]["days"] == 3 and keys["通常日"]["days"] == 57


def test_store_em_prior_uses_only_past_data(app, demo_store):
    load_all(app, demo_store)
    app.conn.execute("UPDATE settings SET value='\"store_em\"' WHERE key='estimate.prior_mode'")
    from jugglerboard.priors import prior_for
    p_early, note_early = prior_for(app.conn, app.registry, demo_store["id"], "2026-09-02", "my_juggler")
    assert "手入力" in note_early  # 前日までのデータが少ないので手入力にフォールバック
    p, note = prior_for(app.conn, app.registry, demo_store["id"], "2026-10-30", "my_juggler")
    assert "過去180日" in note and abs(sum(p.values()) - 1) < 1e-9


def test_backtest_simulation_improves_with_games(app):
    res = simulate(app.registry.get("my_juggler"), games_list=(1000, 8000), trials=600)
    a, b = res["results"]
    assert b["high_low_accuracy"] > a["high_low_accuracy"]
    assert "実ホールでの的中率ではありません" in res["note"]


def test_predictive_check_runs(app, demo_store):
    load_all(app, demo_store)
    res = predictive_check(app.conn, app.registry, demo_store["id"])
    assert res["high"]["n"] + res["other"]["n"] > 0
