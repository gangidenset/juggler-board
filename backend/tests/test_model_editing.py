"""機種スペックの手入力・既存アプリからの取り込み。"""
import pytest

from jugglerboard.app import App
from jugglerboard.models import model_from_input
from jugglerboard.server import ApiError, route

from conftest import FIXTURES


def spec(big6=229.1, reg6=229.1):
    t = {s: {"big": 270 - s * 5, "reg": 400 - s * 30, "payout": 96 + s * 2} for s in range(1, 6)}
    t[6] = {"big": big6, "reg": reg6, "payout": 110}
    return t


def test_validation_messages():
    with pytest.raises(ValueError, match="機種名"):
        model_from_input({"name": "", "spec": spec()})
    bad = spec()
    bad[3]["reg"] = ""
    with pytest.raises(ValueError, match="設定3のREG"):
        model_from_input({"name": "x", "spec": bad})
    bad = spec()
    bad[1]["big"] = 5  # 1/5 はありえない
    with pytest.raises(ValueError, match="範囲"):
        model_from_input({"name": "x", "spec": bad})
    m = model_from_input({"name": "x", "spec": {**spec(), 2: {"big": 265, "reg": 370, "payout": ""}}})
    assert m.spec[2]["payout"] is None  # 機械割は空欄可


def test_edit_bumps_version_and_recomputes_estimates(app, demo_store):
    from datetime import date
    from jugglerboard.collector import run_collection
    run_collection(app.conn, app.registry, app.provider_factory, mode="range", start=date(2026, 9, 1),
                   end=date(2026, 9, 1), today=date(2026, 9, 1), sleep=lambda s: None)
    q = "/api/ranking"
    before = route(app, "GET", q, {"store_id": [str(demo_store["id"])], "date": ["2026-09-01"], "model_id": ["my_juggler"]}, None)
    cur = app.registry.get("my_juggler")
    body = {"id": "my_juggler", "name": cur.name, "aliases": ",".join(cur.aliases),
            "spec": {str(s): dict(cur.spec[s]) for s in range(1, 7)}}
    same = route(app, "POST", "/api/models", {}, body)
    assert same["version"] == cur.version  # 変更なしなら版は上がらない
    body["spec"]["6"]["reg"] = 200.0
    m = route(app, "POST", "/api/models", {}, body)
    assert m["version"] == cur.version + 1 and m["spec"]["6"]["reg"] == 200.0
    after = route(app, "GET", q, {"store_id": [str(demo_store["id"])], "date": ["2026-09-01"], "model_id": ["my_juggler"]}, None)
    b = {x["unit_no"]: x["probs"]["6"] for x in before["ranked"] + before["insufficient"]}
    a = {x["unit_no"]: x["probs"]["6"] for x in after["ranked"] + after["insufficient"]}
    assert b.keys() == a.keys() and any(abs(a[k] - b[k]) > 1e-6 for k in a)
    assert after["ranked"][0]["evidence"]["spec_version"] == f"my_juggler@v{cur.version + 1}"
    with pytest.raises(ApiError):
        route(app, "POST", "/api/models", {}, {"name": "x", "spec": {}})


def test_manual_edit_survives_restart(tmp_path):
    a = App.open(tmp_path / "d", fixture_dir=FIXTURES)
    cur = a.registry.get("aim_juggler")
    body = {"id": "aim_juggler", "name": cur.name, "aliases": cur.aliases,
            "spec": {str(s): {**cur.spec[s]} for s in range(1, 7)}}
    body["spec"]["1"]["reg"] = 440.0
    route(a, "POST", "/api/models", {}, body)
    a.conn.close()
    b = App.open(tmp_path / "d", fixture_dir=FIXTURES)  # 再起動しても初期値で上書きされない
    assert b.registry.get("aim_juggler").spec[1]["reg"] == 440.0
    b.conn.close()


def test_import_machines_from_pwa_backup(app):
    my = app.registry.get("my_juggler")
    pwa_machines = [
        # 既存アプリのまま（変更なし）
        {"id": "my_juggler", "name": my.name, "aliases": my.aliases,
         "table": {str(s): {"big": my.spec[s]["big"], "reg": my.spec[s]["reg"], "payout": my.spec[s]["payout"]} for s in range(1, 7)}},
        # 既存アプリで値を直した機種
        {"id": "gogo_juggler", "name": "ゴーゴージャグラー", "aliases": ["ゴージャグ"],
         "table": {**{str(s): {"big": 259.0, "reg": 354.2, "payout": 99.08} for s in range(1, 6)},
                   "6": {"big": 234.9, "reg": 230.0, "payout": 108.51}}},
        # 既存アプリで追加した新機種（IDは既存アプリ側の自動採番）
        {"id": "machine_1700000000000", "name": "ネオアイムジャグラーEX", "aliases": ["ネオアイム"],
         "table": {str(s): {"big": 273.1 - s, "reg": 439.8 - s * 30, "payout": None} for s in range(1, 7)}},
        # 入力漏れ
        {"id": "broken", "name": "壊れたデータ", "aliases": [], "table": {"1": {"big": 270}}},
    ]
    r = route(app, "POST", "/api/models/import_pwa", {}, {"machines": pwa_machines})
    assert r["unchanged"] == ["マイジャグラー"]
    assert r["updated"] == ["ゴーゴージャグラー"]
    assert r["added"] == ["ネオアイムジャグラーEX"]
    assert len(r["errors"]) == 1 and "壊れたデータ" in r["errors"][0]
    assert app.registry.get("gogo_juggler").spec[6]["reg"] == 230.0
    # 新機種が機種名で判別できる（部分一致の旧機種より、長い名前の新機種が優先される）
    m = app.registry.match("ネオアイムジャグラーEX")
    assert m.model_id == "machine_1700000000000" and m.method == "exact"
    assert app.registry.match("ネオアイム").model_id == "machine_1700000000000"  # 別名が重なっても手入力側を優先
