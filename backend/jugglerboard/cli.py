"""コマンドライン。

  python -m jugglerboard init                         DB を作成（既存DBはそのまま。スキーマ追加のみ）
  python -m jugglerboard serve [--host H --port P]    管理画面＋API＋毎日の自動収集
  python -m jugglerboard collect [--mode new|range|missing] [--store ID] [--start D --end D]
                                                      収集を1回実行（cron / タスクスケジューラ用）
  python -m jugglerboard add-store NAME --provider P [--url U] [--day-url-template T]
  python -m jugglerboard import-excel STORE_ID FILE   既存アプリ形式の Excel/CSV を取り込む
  python -m jugglerboard ranking STORE_ID [--date D]  高設定候補ランキングを表示
  python -m jugglerboard export-pwa STORE_ID OUT.json 既存アプリ用 JSON バックアップ形式で書き出し
  python -m jugglerboard backtest [--model ID]        疑似データでの推測性能確認
  python -m jugglerboard backup                       DB のバックアップ
  python -m jugglerboard minrepo-check URL --date D   みんレポの1ページだけ取得して読み取り結果を確認

データの保存場所は --data-dir または環境変数 JB_DATA_DIR（既定: ./jb_data）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import db
from .app import App


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1, default=str))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="jugglerboard", description="ジャグラー設定推測ボード バックエンド")
    ap.add_argument("--data-dir")
    ap.add_argument("--fixture-dir", help="テストデータ（fixture 取得元）のフォルダ")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sp = sub.add_parser("serve")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--no-scheduler", action="store_true")
    sp.add_argument("--insecure", action="store_true", help="トークンなしで外部公開（非推奨・LAN内テスト用）")
    sp = sub.add_parser("collect")
    sp.add_argument("--mode", default="new", choices=["new", "range", "missing"])
    sp.add_argument("--store", type=int, action="append")
    sp.add_argument("--start")
    sp.add_argument("--end")
    sp = sub.add_parser("add-store")
    sp.add_argument("name")
    sp.add_argument("--provider", default="manual", choices=["manual", "inbox", "minrepo", "fixture"])
    sp.add_argument("--url")
    sp.add_argument("--day-url-template")
    sp.add_argument("--models", help="対象機種ID（カンマ区切り）。省略時はジャグラー全機種")
    sp = sub.add_parser("import-excel")
    sp.add_argument("store_id", type=int)
    sp.add_argument("file")
    sp.add_argument("--default-model", help="シート名が機種名でない場合（Sheet1 など）に使う機種ID")
    sp = sub.add_parser("ranking")
    sp.add_argument("store_id", type=int)
    sp.add_argument("--date")
    sp.add_argument("--model")
    sp = sub.add_parser("export-pwa")
    sp.add_argument("store_id", type=int)
    sp.add_argument("out")
    sp = sub.add_parser("backtest")
    sp.add_argument("--model", default="my_juggler")
    sp.add_argument("--trials", type=int, default=2000)
    sp.add_argument("--store", type=int)
    sub.add_parser("backup")
    sp = sub.add_parser("minrepo-check", help="みんレポの営業日ページを1ページだけ取得して読み取り結果を確認")
    sp.add_argument("url")
    sp.add_argument("--date", required=True)
    sp.add_argument("--out", default="minrepo_check")
    sp.add_argument("--user-agent", default="")
    a = ap.parse_args(argv)

    if a.cmd == "minrepo-check":  # DB を使わない
        from .minrepo_check import DEFAULT_UA, minrepo_check
        date.fromisoformat(a.date)
        res = minrepo_check(a.url, a.date, a.out, a.user_agent or DEFAULT_UA)
        print(Path(a.out, "summary.md").read_text(encoding="utf-8"))
        return 0 if res["ok"] else 1

    app = App.open(a.data_dir, a.fixture_dir)
    c, reg = app.conn, app.registry
    if a.cmd == "init":
        print(f"DB: {app.db_path}  機種マスタ: {len(reg.models)}機種  取り込みフォルダ: {app.inbox_dir}")
    elif a.cmd == "serve":
        from .server import serve
        serve(app, a.host, a.port, with_scheduler=not a.no_scheduler, insecure=a.insecure)
    elif a.cmd == "collect":
        from .collector import run_collection
        res = run_collection(c, reg, app.provider_factory, mode=a.mode, store_ids=a.store,
                             start=date.fromisoformat(a.start) if a.start else None,
                             end=date.fromisoformat(a.end) if a.end else None, trigger="cli", inbox_dir=app.inbox_dir)
        _print(res)
        for r in c.execute("SELECT level, message FROM collect_logs WHERE run_id=? ORDER BY id", (res["run_id"],)):
            print(f"[{r['level']}] {r['message']}")
        return 0 if res["status"] != "failed" else 2
    elif a.cmd == "add-store":
        from .store import create_store
        sid = create_store(c, a.name, a.provider, a.url, a.day_url_template,
                           target_models=a.models.split(",") if a.models else None)
        print(f"店舗ID {sid} を登録しました")
        if a.provider == "inbox":
            print(f"Excel/CSV を {app.inbox_dir / str(sid)} に置くと、次回の収集で取り込みます")
    elif a.cmd == "import-excel":
        from .providers.files import read_workbook
        from .store import get_store, save_records
        st = get_store(c, a.store_id)
        if not st:
            print("店舗が見つかりません", file=sys.stderr)
            return 1
        p = Path(a.file)
        recs, msgs = read_workbook(p.read_bytes(), p.name)
        res = save_records(c, reg, st, recs, source="excel", source_url=f"file:{p.name}", default_model_id=a.default_model,
                           log=lambda lv, m, d=None: print(f"[{lv}] {m}"))
        for m in msgs:
            print(m)
        from .collector import _set_status
        for ds in sorted({r.business_date for r in recs}):
            _set_status(c, a.store_id, ds, "ok", 1, sum(1 for r in recs if r.business_date == ds), None, f"file:{p.name}")
        _print({"rows": len(recs), **res.to_dict()})
    elif a.cmd == "ranking":
        from .ranking import ranking
        d = a.date or c.execute("SELECT MAX(business_date) FROM unit_days WHERE store_id=?", (a.store_id,)).fetchone()[0]
        if not d:
            print("データがありません")
            return 1
        r = ranking(c, reg, a.store_id, d, a.model)
        print(f"{r['store_name']} {d}  並び順: {r['metric_label']}")
        print("順位 台番 機種               G数   BB  RB  差枚    P(4以上) 最有力 信頼度")
        for x in r["ranked"]:
            print(f"{x['rank']:>3} {x['unit_no']:>5} {x['model_name'][:10]:<12} {x['games']:>6} {x['big']:>3} {x['reg']:>3} "
                  f"{(x['diff'] if x['diff'] is not None else '-'):>6} {x['p_high']*100:7.1f}% 設定{x['best']} {x['reliability']}")
        if r["insufficient"]:
            print(f"-- データ不足（{r['min_games']}G未満）: " + ", ".join(f"{x['unit_no']}({x['games']}G)" for x in r["insufficient"]))
        if r["not_estimable"]:
            print("-- 推測不可: " + ", ".join(f"{x['unit_no']}:{x['reason']}" for x in r["not_estimable"]))
    elif a.cmd == "export-pwa":
        from .export import to_pwa_backup
        doc = to_pwa_backup(c, reg, a.store_id)
        Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(doc['data'])}件を書き出しました（除外: {doc['_source']['skipped']}）")
    elif a.cmd == "backtest":
        from .backtest import predictive_check, simulate
        m = reg.get(a.model)
        if not m:
            print(f"機種 {a.model} がありません", file=sys.stderr)
            return 1
        _print(simulate(m, trials=a.trials))
        if a.store:
            _print(predictive_check(c, reg, a.store, int(db.get_setting(c, "estimate.min_games"))))
    elif a.cmd == "backup":
        print(db.backup_db(c, app.backup_dir))
    return 0
