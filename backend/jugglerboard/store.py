"""店舗・台データの保存（重複防止・差分更新・出所の記録）。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from .db import now_iso
from .models import ModelRegistry
from .providers.base import DayResult, UnitRecord

VALUE_FIELDS = ("model_name_raw", "model_id", "model_match", "is_juggler", "games", "big", "reg",
                "big_rate", "reg_rate", "combined_rate", "diff", "payout_rate")


# ---------------------------------------------------------------- 店舗
def store_row_to_dict(r) -> dict:
    d = dict(r)
    d["enabled"] = bool(d["enabled"])
    d["target_models"] = json.loads(d["target_models"]) if d.get("target_models") else None
    return d


def create_store(conn, name: str, provider: str = "manual", source_url: str | None = None,
                 day_url_template: str | None = None, enabled: bool = True, target_models: list | None = None,
                 fetch_start_date: str | None = None, fetch_end_date: str | None = None, notes: str | None = None) -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("店舗名を入力してください")
    if provider not in ("manual", "inbox", "minrepo", "fixture"):
        raise ValueError(f"未知の取得方法: {provider}")
    if source_url:
        dup = conn.execute("SELECT id FROM stores WHERE source_url=? AND deleted_at IS NULL", (source_url,)).fetchone()
        if dup:
            raise ValueError(f"同じURLの店舗が既に登録されています（ID {dup['id']}）")
    ts = now_iso()
    cur = conn.execute(
        """INSERT INTO stores(name, provider, source_url, day_url_template, enabled, target_models,
           fetch_start_date, fetch_end_date, notes, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (name, provider, source_url, day_url_template, int(enabled),
         json.dumps(target_models) if target_models else None, fetch_start_date, fetch_end_date, notes, ts, ts))
    conn.commit()
    return cur.lastrowid


def update_store(conn, store_id: int, **fields) -> None:
    allowed = {"name", "provider", "source_url", "day_url_template", "enabled", "target_models",
               "fetch_start_date", "fetch_end_date", "notes"}
    sets, vals = [], []
    for k, v in fields.items():
        if k not in allowed:
            continue
        if k == "enabled":
            v = int(bool(v))
        if k == "target_models":
            v = json.dumps(v) if v else None
        if k in ("fetch_start_date", "fetch_end_date", "source_url", "day_url_template") and v == "":
            v = None
        sets.append(f"{k}=?")
        vals.append(v)
    if not sets:
        return
    vals += [now_iso(), store_id]
    conn.execute(f"UPDATE stores SET {', '.join(sets)}, updated_at=? WHERE id=?", vals)
    conn.commit()


def delete_store(conn, store_id: int) -> None:
    """論理削除（蓄積した台データは残す。同じ店舗を再登録した場合に備える）。"""
    conn.execute("UPDATE stores SET deleted_at=?, enabled=0 WHERE id=?", (now_iso(), store_id))
    conn.commit()


def list_stores(conn, include_deleted=False) -> list[dict]:
    q = "SELECT * FROM stores" + ("" if include_deleted else " WHERE deleted_at IS NULL") + " ORDER BY id"
    return [store_row_to_dict(r) for r in conn.execute(q)]


def get_store(conn, store_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM stores WHERE id=?", (store_id,)).fetchone()
    return store_row_to_dict(r) if r else None


# ---------------------------------------------------------------- 台データ
@dataclass
class SaveResult:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_non_juggler: int = 0
    skipped_not_target: int = 0
    skipped_invalid: int = 0
    unknown_juggler: int = 0  # ジャグラーだが機種マスタ未登録

    def add(self, o: "SaveResult"):
        for k in self.__dict__:
            setattr(self, k, getattr(self, k) + getattr(o, k))

    def to_dict(self):
        return dict(self.__dict__)


def _hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def validate_record(rec: UnitRecord) -> str | None:
    if rec.unit_no is None or rec.unit_no < 0:
        return "台番号が不正"
    for f in ("games", "big", "reg"):
        v = getattr(rec, f)
        if v is not None and v < 0:
            return f"{f} が負の値"
    if rec.games is not None and rec.big is not None and rec.reg is not None and rec.games > 0:
        if (rec.big + rec.reg) > rec.games:
            return "ボーナス回数が総回転数を超えている"
    return None


def save_records(conn: sqlite3.Connection, registry: ModelRegistry, store: dict, records: list[UnitRecord],
                 source: str, source_url: str | None, juggler_only: bool = True,
                 default_model_id: str | None = None, log=None) -> SaveResult:
    """台データを保存する。

    重複防止: unit_days は (店舗, 営業日, 台番号) で一意。同じ値なら何もしない（unchanged）、
    値が変わっていれば更新（取得元が後から修正した場合）。生データは raw_records に値のハッシュ付きで残す。
    """
    res = SaveResult()
    targets = set(store.get("target_models") or [])
    ts = now_iso()
    for rec in records:
        err = validate_record(rec)
        if err:
            res.skipped_invalid += 1
            if log:
                log("warn", f"{rec.business_date} 台{rec.unit_no}: {err}のため保存しません", rec.business_date)
            continue
        m = registry.match(rec.model_name)
        model, method, is_j = m.model, m.method, m.is_juggler
        if model is None and default_model_id:
            model, method, is_j = registry.get(default_model_id), "default", True
        if juggler_only and not is_j:
            res.skipped_non_juggler += 1
            continue
        if targets and (model is None or model.id not in targets):
            res.skipped_not_target += 1
            continue
        if is_j and model is None:
            res.unknown_juggler += 1
        payload = rec.raw or rec.to_dict()
        h = _hash({"rec": rec.to_dict()})
        cur = conn.execute(
            """INSERT OR IGNORE INTO raw_records(store_id,business_date,unit_no,source,source_url,fetched_at,payload,payload_hash)
               VALUES(?,?,?,?,?,?,?,?)""",
            (store["id"], rec.business_date, str(rec.unit_no), source, source_url, ts,
             json.dumps(payload, ensure_ascii=False, default=str), h))
        raw_id = cur.lastrowid if cur.rowcount else conn.execute(
            "SELECT id FROM raw_records WHERE store_id=? AND business_date=? AND unit_no=? AND source=? AND payload_hash=?",
            (store["id"], rec.business_date, str(rec.unit_no), source, h)).fetchone()["id"]
        values = {
            "model_name_raw": rec.model_name, "model_id": model.id if model else None, "model_match": method,
            "is_juggler": int(is_j), "games": rec.games, "big": rec.big, "reg": rec.reg,
            "big_rate": rec.big_rate, "reg_rate": rec.reg_rate, "combined_rate": rec.combined_rate,
            "diff": rec.diff, "payout_rate": rec.payout_rate,
        }
        old = conn.execute("SELECT * FROM unit_days WHERE store_id=? AND business_date=? AND unit_no=?",
                           (store["id"], rec.business_date, rec.unit_no)).fetchone()
        if old is None:
            conn.execute(
                f"""INSERT INTO unit_days(store_id,business_date,unit_no,{','.join(VALUE_FIELDS)},source,source_url,
                    raw_record_id,fetched_at,updated_at) VALUES(?,?,?,{','.join('?' * len(VALUE_FIELDS))},?,?,?,?,?)""",
                (store["id"], rec.business_date, rec.unit_no, *[values[f] for f in VALUE_FIELDS],
                 source, source_url, raw_id, ts, ts))
            res.inserted += 1
        elif any(old[f] != values[f] for f in VALUE_FIELDS):
            conn.execute(
                f"""UPDATE unit_days SET {','.join(f + '=?' for f in VALUE_FIELDS)}, source=?, source_url=?,
                    raw_record_id=?, fetched_at=?, updated_at=? WHERE id=?""",
                (*[values[f] for f in VALUE_FIELDS], source, source_url, raw_id, ts, ts, old["id"]))
            conn.execute("DELETE FROM estimates WHERE unit_day_id=?", (old["id"],))
            res.updated += 1
        else:
            res.unchanged += 1
    conn.commit()
    return res


def save_day(conn, registry, store, day: DayResult, log=None) -> SaveResult:
    return save_records(conn, registry, store, day.records, day.source, day.source_url, log=log)


def unit_days(conn, store_id: int, business_date: str | None = None, model_id: str | None = None,
              start: str | None = None, end: str | None = None, juggler_only=True) -> list[dict]:
    q = "SELECT * FROM unit_days WHERE store_id=?"
    args: list = [store_id]
    if business_date:
        q += " AND business_date=?"
        args.append(business_date)
    if start:
        q += " AND business_date>=?"
        args.append(start)
    if end:
        q += " AND business_date<=?"
        args.append(end)
    if model_id:
        q += " AND model_id=?"
        args.append(model_id)
    if juggler_only:
        q += " AND is_juggler=1"
    q += " ORDER BY business_date, unit_no"
    return [dict(r) for r in conn.execute(q, args)]


def store_dates(conn, store_id: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT business_date FROM unit_days WHERE store_id=? ORDER BY business_date DESC", (store_id,))]
