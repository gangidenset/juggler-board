"""SQLite データベース（スキーマ・マイグレーション・バックアップ）。

テーブルの役割:
  stores            店舗マスタ（削除は論理削除。蓄積データは消さない）
  machine_models    機種マスタ（data/machines.json と同期 + 利用者追加分）
  raw_records       取得元の生データ（取得元URL・取得日時・元の値をそのまま JSON で保持）
  unit_days         加工済み台データ（店舗×営業日×台番号で一意。推測・分析はここを使う）
  estimates         設定推測結果（使用した事前確率・スペック版・根拠を含む）
  collect_runs      収集ジョブの実行履歴（件数）
  collect_logs      収集ログ・エラーログ
  fetch_status      店舗×営業日ごとの取得状態（欠損・失敗の再取得に使う）
  settings          自動収集設定などのキー/値
  event_days        特定日（利用者が確認できた情報だけを登録）
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS stores (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT 'manual',      -- minrepo / inbox / fixture / manual
  source_url TEXT,                              -- 店舗ページURL（取得元）
  day_url_template TEXT,                        -- 営業日ページURLのひな形（{date} {yyyymmdd} など）
  enabled INTEGER NOT NULL DEFAULT 1,           -- 自動収集 ON/OFF
  target_models TEXT,                           -- JSON 配列（機種ID）。NULL=ジャグラー全機種
  fetch_start_date TEXT,                        -- 取得対象期間（YYYY-MM-DD）
  fetch_end_date TEXT,
  notes TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT                               -- 論理削除
);

CREATE TABLE IF NOT EXISTS machine_models (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  maker TEXT, type TEXT, series TEXT,
  aliases TEXT NOT NULL DEFAULT '[]',
  spec TEXT NOT NULL,                           -- JSON {1:{big,reg,payout},...}
  other_factors TEXT NOT NULL DEFAULT '{}',
  source TEXT, source_url TEXT,
  verified INTEGER NOT NULL DEFAULT 0, verified_at TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  note TEXT,
  origin TEXT NOT NULL DEFAULT 'master',        -- master（JSON由来）/ user（画面・APIで追加）
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  store_id INTEGER NOT NULL REFERENCES stores(id),
  business_date TEXT NOT NULL,
  unit_no TEXT NOT NULL,
  source TEXT NOT NULL,                         -- minrepo / excel / csv / inbox / fixture / manual
  source_url TEXT,
  fetched_at TEXT NOT NULL,
  payload TEXT NOT NULL,                        -- 取得元の値そのまま（JSON）
  payload_hash TEXT NOT NULL,
  UNIQUE(store_id, business_date, unit_no, source, payload_hash)
);

CREATE TABLE IF NOT EXISTS unit_days (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  store_id INTEGER NOT NULL REFERENCES stores(id),
  business_date TEXT NOT NULL,
  unit_no INTEGER NOT NULL,
  model_name_raw TEXT,
  model_id TEXT,                                -- 機種マスタに一致しない場合 NULL
  model_match TEXT,                             -- exact / partial / keyword / none
  is_juggler INTEGER NOT NULL DEFAULT 0,
  games INTEGER, big INTEGER, reg INTEGER,      -- 取得元にない値は NULL（推測で補完しない）
  big_rate REAL, reg_rate REAL, combined_rate REAL,  -- 取得元に表示されていた確率の分母（なければ NULL）
  diff INTEGER, payout_rate REAL,               -- 差枚・出率（取得元にない場合 NULL）
  source TEXT NOT NULL,
  source_url TEXT,
  raw_record_id INTEGER REFERENCES raw_records(id),
  fetched_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(store_id, business_date, unit_no)
);
CREATE INDEX IF NOT EXISTS idx_unit_days_store_date ON unit_days(store_id, business_date);
CREATE INDEX IF NOT EXISTS idx_unit_days_model ON unit_days(store_id, model_id, business_date);

CREATE TABLE IF NOT EXISTS estimates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  unit_day_id INTEGER NOT NULL REFERENCES unit_days(id),
  model_id TEXT NOT NULL,
  spec_version TEXT NOT NULL,
  prior_key TEXT NOT NULL,
  prior TEXT NOT NULL,
  posterior TEXT NOT NULL,                      -- JSON {1:p1,...,6:p6}
  best INTEGER NOT NULL,
  p_high REAL NOT NULL,                         -- 設定4以上の確率
  expected REAL NOT NULL,
  confidence TEXT NOT NULL,
  evidence TEXT NOT NULL,                       -- 判定根拠（JSON）
  created_at TEXT NOT NULL,
  UNIQUE(unit_day_id, spec_version, prior_key)
);

CREATE TABLE IF NOT EXISTS collect_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  trigger TEXT NOT NULL,                        -- manual / schedule / cli
  mode TEXT NOT NULL,                           -- new / range / missing
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL DEFAULT 'running',       -- running / ok / partial / failed
  dates_ok INTEGER NOT NULL DEFAULT 0,
  dates_failed INTEGER NOT NULL DEFAULT 0,
  inserted INTEGER NOT NULL DEFAULT 0,
  updated INTEGER NOT NULL DEFAULT 0,
  unchanged INTEGER NOT NULL DEFAULT 0,
  skipped INTEGER NOT NULL DEFAULT 0,
  message TEXT
);

CREATE TABLE IF NOT EXISTS collect_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER REFERENCES collect_runs(id),
  store_id INTEGER,
  business_date TEXT,
  level TEXT NOT NULL,                          -- info / warn / error
  message TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_collect_logs_level ON collect_logs(level, created_at);

CREATE TABLE IF NOT EXISTS fetch_status (
  store_id INTEGER NOT NULL,
  business_date TEXT NOT NULL,
  status TEXT NOT NULL,                         -- ok / empty / failed / not_published
  attempts INTEGER NOT NULL DEFAULT 0,
  record_count INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  source_url TEXT,
  last_attempt_at TEXT NOT NULL,
  PRIMARY KEY(store_id, business_date)
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS event_days (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  store_id INTEGER NOT NULL,
  date TEXT NOT NULL,
  label TEXT NOT NULL,
  source TEXT,                                  -- 情報の出所（確認できたものだけ登録）
  UNIQUE(store_id, date, label)
);
"""

DEFAULT_SETTINGS = {
    "schedule.enabled": False,
    "schedule.time": "10:30",            # 毎日この時刻（ローカル時刻）に新規データを確認
    "collect.request_interval_sec": 10,  # 1リクエストごとの待ち時間（サイト負荷への配慮）
    "collect.max_retries": 2,
    "collect.retry_backoff_sec": 30,
    "collect.max_dates_per_run": 7,      # 1回の実行で取りに行く最大日数（新規分）
    "collect.lookback_days": 3,          # 最新営業日の確認で遡る日数
    "estimate.prior": {"1": 0.65, "2": 0.15, "3": 0.05, "4": 0.05, "5": 0.05, "6": 0.05},
    "estimate.prior_mode": "manual",     # manual / store_em（店舗の過去データから推定）
    "estimate.min_games": 3000,          # これ未満は「データ不足」枠
    "minrepo.permission_confirmed": False,
    "minrepo.permission_note": "",
    "minrepo.user_agent": "",
}


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def connect(path: str | Path) -> sqlite3.Connection:
    path = str(path)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:" and sys.platform != "emscripten":  # ブラウザ版（Pyodide）では WAL を使わない
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn: sqlite3.Connection, registry=None) -> None:
    """スキーマ作成（既存テーブル・既存データには触れない CREATE IF NOT EXISTS のみ）。"""
    conn.executescript(SCHEMA)
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, json.dumps(v, ensure_ascii=False)))
    if registry is not None:
        sync_models(conn, registry)
    conn.commit()


def sync_models(conn: sqlite3.Connection, registry) -> None:
    """JSON マスタの機種を DB に反映し、DB にだけある利用者追加機種をレジストリに読み込む。

    マスタ側の version が DB より新しいときだけ上書きする（利用者がDBで直した値を勝手に戻さない）。
    """
    for m in list(registry.models.values()):
        cur = conn.execute("SELECT version, origin FROM machine_models WHERE id=?", (m.id,)).fetchone()
        if cur is None or (cur["origin"] == "master" and cur["version"] < m.version):
            upsert_model(conn, m, origin="master")
    for r in conn.execute("SELECT * FROM machine_models").fetchall():
        m = model_from_row(r)
        if m.id not in registry.models or r["origin"] == "user":
            registry.add(m)
        elif registry.models[m.id].version < m.version:
            registry.add(m)


def model_from_row(r):
    from .models import MachineModel
    return MachineModel.from_dict({
        "id": r["id"], "name": r["name"], "maker": r["maker"], "type": r["type"], "series": r["series"],
        "aliases": json.loads(r["aliases"]), "spec": json.loads(r["spec"]),
        "other_factors": json.loads(r["other_factors"]), "source": r["source"],
        "source_url": r["source_url"], "verified": bool(r["verified"]), "verified_at": r["verified_at"],
        "version": r["version"], "note": r["note"],
    })


def upsert_model(conn, m, origin="user"):
    conn.execute(
        """INSERT INTO machine_models(id,name,maker,type,series,aliases,spec,other_factors,source,source_url,
             verified,verified_at,version,note,origin,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET name=excluded.name, maker=excluded.maker, type=excluded.type,
             series=excluded.series, aliases=excluded.aliases, spec=excluded.spec,
             other_factors=excluded.other_factors, source=excluded.source, source_url=excluded.source_url,
             verified=excluded.verified, verified_at=excluded.verified_at, version=excluded.version,
             note=excluded.note, origin=excluded.origin, updated_at=excluded.updated_at""",
        (m.id, m.name, m.maker, m.type, m.series, json.dumps(m.aliases, ensure_ascii=False),
         json.dumps({str(k): v for k, v in m.spec.items()}), json.dumps(m.other_factors, ensure_ascii=False),
         m.source, m.source_url, int(m.verified), m.verified_at, m.version, m.note, origin, now_iso()),
    )


def get_setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if r is None:
        return DEFAULT_SETTINGS.get(key, default)
    return json.loads(r["value"])


def get_settings(conn) -> dict:
    out = dict(DEFAULT_SETTINGS)
    for r in conn.execute("SELECT key, value FROM settings"):
        out[r["key"]] = json.loads(r["value"])
    return out


def set_setting(conn, key, value):
    if key not in DEFAULT_SETTINGS:
        raise KeyError(f"未知の設定キー: {key}")
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value, ensure_ascii=False)))
    conn.commit()


def backup_db(conn: sqlite3.Connection, dest_dir: str | Path) -> Path:
    """オンラインバックアップ（SQLite backup API。実行中でも整合性のあるコピーを作る）。"""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"jugglerboard_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sqlite3"
    out = sqlite3.connect(str(dest))
    with out:
        conn.backup(out)
    out.close()
    return dest


def copy_file_backup(path: str | Path) -> Path | None:
    p = Path(path)
    if not p.exists():
        return None
    dest = p.with_name(p.stem + f".bak_{datetime.now().strftime('%Y%m%d_%H%M%S')}" + p.suffix)
    shutil.copy2(p, dest)
    return dest
