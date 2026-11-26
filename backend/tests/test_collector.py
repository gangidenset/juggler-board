import json
import shutil
from datetime import date

import pytest

from jugglerboard.collector import run_collection
from jugglerboard.providers.files import FixtureProvider
from jugglerboard.store import create_store, get_store, update_store

from conftest import FIXTURES

TODAY = date(2026, 9, 5)


def run(app, factory=None, **kw):
    return run_collection(app.conn, app.registry, factory or app.provider_factory, today=TODAY,
                          sleep=lambda s: None, inbox_dir=app.inbox_dir, **kw)


def count(app, sql="SELECT COUNT(*) FROM unit_days", args=()):
    return app.conn.execute(sql, args).fetchone()[0]


def test_new_mode_fetches_and_extracts_juggler_only(app, demo_store):
    r = run(app)
    # 初回は lookback 3日（9/2〜9/5）
    assert r["status"] == "ok" and r["dates_ok"] == 4
    assert count(app) == 4 * 32  # 36台中、ジャグラー以外4台は保存しない
    assert count(app, "SELECT COUNT(*) FROM unit_days WHERE model_id IS NULL") == 4 * 2  # 未登録ジャグラー
    # BIG/REG/台番/営業日が取得元と一致
    src = json.loads((FIXTURES / "demo_store" / "2026-09-03.json").read_text(encoding="utf-8"))
    for rec in src["records"]:
        row = app.conn.execute("SELECT * FROM unit_days WHERE business_date='2026-09-03' AND unit_no=?", (rec["unit_no"],)).fetchone()
        if rec["unit_no"] >= 2000:
            assert row is None
            continue
        assert (row["games"], row["big"], row["reg"], row["diff"]) == (rec["games"], rec["big"], rec["reg"], rec["diff"])
        assert row["source_url"] == "fixture://demo_store/2026-09-03"
    # 差枚が取得元に無い台は NULL のまま
    assert app.conn.execute("SELECT diff FROM unit_days WHERE unit_no=1030 LIMIT 1").fetchone()[0] is None
    # 推測まで自動で保存されている
    assert count(app, "SELECT COUNT(*) FROM estimates") > 0


def test_incremental_and_no_duplicates(app, demo_store):
    run(app)
    n1 = count(app)
    r2 = run(app)  # 同じ日にもう一度 → 新しい営業日が無いので何も取らない
    assert r2["inserted"] == 0 and count(app) == n1
    r3 = run_collection(app.conn, app.registry, app.provider_factory, today=date(2026, 9, 7), sleep=lambda s: None)
    assert r3["dates_ok"] == 2 and r3["inserted"] == 64  # 9/6, 9/7 の差分だけ
    r4 = run(app, mode="range", start=date(2026, 9, 2), end=date(2026, 9, 7))
    assert r4["inserted"] == 0 and r4["unchanged"] == 6 * 32 and count(app) == n1 + 64


def test_source_correction_updates_only_changed_rows(app, tmp_path):
    fx = tmp_path / "fx"
    shutil.copytree(FIXTURES / "demo_store", fx / "demo_store")
    sid = create_store(app.conn, "店", "fixture", "fixture://demo_store")
    fac = lambda s, st: FixtureProvider(fx)  # noqa: E731
    run(app, fac, mode="range", start=date(2026, 9, 1), end=date(2026, 9, 1))
    p = fx / "demo_store" / "2026-09-01.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["records"][0]["games"] += 100
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    r = run(app, fac, mode="range", start=date(2026, 9, 1), end=date(2026, 9, 1))
    assert r["updated"] == 1 and r["unchanged"] == 31
    # 生データは2版とも残っている（出所の追跡）
    assert count(app, "SELECT COUNT(*) FROM raw_records WHERE unit_no=? AND store_id=?", (str(doc["records"][0]["unit_no"]), sid)) == 2


def test_retry_then_success_and_missing_recovery(app, demo_store):
    app.conn.execute("UPDATE settings SET value='1' WHERE key='collect.max_retries'")
    prov = FixtureProvider(FIXTURES, fail_dates={"2026-09-03": 1, "2026-09-04": 5})
    sleeps = []
    r = run_collection(app.conn, app.registry, lambda s, st: prov, today=TODAY, sleep=sleeps.append)
    assert r["status"] == "partial" and r["dates_failed"] == 1   # 9/3 は再試行で成功、9/4 は失敗
    assert len(sleeps) == 2
    st = app.conn.execute("SELECT status FROM fetch_status WHERE business_date='2026-09-04'").fetchone()[0]
    assert st == "failed"
    errs = count(app, "SELECT COUNT(*) FROM collect_logs WHERE level='error'")
    assert errs == 1
    # 欠損の再取得で復旧
    prov.fail_dates.clear()
    r2 = run_collection(app.conn, app.registry, lambda s, st: prov, mode="missing", today=TODAY, sleep=lambda s: None)
    assert r2["dates_ok"] == 1 and r2["inserted"] == 32
    assert app.conn.execute("SELECT status FROM fetch_status WHERE business_date='2026-09-04'").fetchone()[0] == "ok"


def test_not_published_is_not_an_error(app, demo_store):
    r = run_collection(app.conn, app.registry, app.provider_factory, today=date(2026, 11, 2), sleep=lambda s: None)
    # 10/30 以降はファイルが無い → 未公開扱い。エラーにはしない
    assert r["dates_failed"] == 0
    assert count(app, "SELECT COUNT(*) FROM collect_logs WHERE level='error'") == 0


def test_target_models_and_disabled_store(app, demo_store):
    update_store(app.conn, demo_store["id"], target_models=["aim_juggler"])
    r = run(app, mode="range", start=date(2026, 9, 1), end=date(2026, 9, 1))
    assert r["inserted"] == 8 and count(app, "SELECT COUNT(DISTINCT model_id) FROM unit_days") == 1
    update_store(app.conn, demo_store["id"], enabled=False)
    r = run(app)
    assert r["dates_ok"] == 0


def test_fetch_period_is_respected(app, demo_store):
    update_store(app.conn, demo_store["id"], fetch_start_date="2026-09-04")
    r = run(app)
    assert r["dates_ok"] == 2  # 9/4, 9/5 のみ


def test_minrepo_is_not_accessed_without_permission(app):
    create_store(app.conn, "み", "minrepo", "https://min-repo.com/example", "https://min-repo.com/example/{date}")
    r = run(app)
    assert r["status"] == "failed"
    msg = app.conn.execute("SELECT message FROM collect_logs WHERE level='error'").fetchone()[0]
    assert "未確認" in msg


def test_inbox_import(app):
    from openpyxl import Workbook
    sid = create_store(app.conn, "フォルダ店", "inbox")
    d = app.inbox_dir / str(sid)
    d.mkdir(parents=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "マイジャグ"
    ws.append(["日付", "台番", "差枚", "G数", "出率", "BB", "RB"])
    ws.append(["2026/09/11", 354, 3395, 7585, "114.90%", 40, 25])
    wb.save(d / "a.xlsx")
    r = run(app)
    assert r["inserted"] == 1
    assert not (d / "a.xlsx").exists() and len(list((d / "done").iterdir())) == 1
    assert get_store(app.conn, sid)["name"] == "フォルダ店"
