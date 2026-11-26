"""自動収集ジョブ。

モード:
  new     : 最後に取得できた営業日の翌日〜今日（初回は lookback_days 日前から）を差分取得
  range   : 指定期間を取り直す（過去データの再取得。値が変わった台だけ更新される）
  missing : 取得済み期間内で、未取得・失敗・未公開のままの営業日だけ取り直す（欠損の再取得）

失敗時:
  FetchError（通信エラー等）      → collect.max_retries 回まで待って再試行。それでも駄目なら failed として記録し、
                                     次回の new / missing で再取得対象になる
  NotPublishedYet                 → not_published（エラーではない）
  PermanentFetchError             → 再試行しない（設定不備など）
  AccessBlocked / ProviderNotPermitted → その店舗の収集を即中止（回避策は取らない）
"""
from __future__ import annotations

import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from . import db
from .db import now_iso
from .providers.base import (AccessBlocked, FetchError, NotPublishedYet, PermanentFetchError, Provider,
                             ProviderNotPermitted)
from .providers.files import InboxProvider
from .ranking import ranking
from .store import SaveResult, list_stores, save_day, save_records


class RunLogger:
    def __init__(self, conn, run_id):
        self.conn, self.run_id = conn, run_id

    def __call__(self, level, message, business_date=None, store_id=None):
        self.conn.execute(
            "INSERT INTO collect_logs(run_id,store_id,business_date,level,message,created_at) VALUES(?,?,?,?,?,?)",
            (self.run_id, store_id, business_date, level, message, now_iso()))
        self.conn.commit()


def _set_status(conn, store_id, d, status, attempts, count=0, err=None, url=None):
    conn.execute(
        """INSERT INTO fetch_status(store_id,business_date,status,attempts,record_count,last_error,source_url,last_attempt_at)
           VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(store_id,business_date) DO UPDATE SET status=excluded.status,
           attempts=fetch_status.attempts+excluded.attempts, record_count=excluded.record_count,
           last_error=excluded.last_error, source_url=COALESCE(excluded.source_url, fetch_status.source_url),
           last_attempt_at=excluded.last_attempt_at""",
        (store_id, d, status, attempts, count, err, url, now_iso()))
    conn.commit()


def _clip(store, start: date, end: date) -> tuple[date, date]:
    if store.get("fetch_start_date"):
        start = max(start, date.fromisoformat(store["fetch_start_date"]))
    if store.get("fetch_end_date"):
        end = min(end, date.fromisoformat(store["fetch_end_date"]))
    return start, end


def plan_dates(conn, store: dict, mode: str, today: date, settings: dict,
               start: date | None = None, end: date | None = None) -> list[date]:
    sid = store["id"]
    if mode == "range":
        if not start or not end:
            raise ValueError("range モードには開始日と終了日が必要です")
        s, e = _clip(store, start, end)
        return [s + timedelta(days=i) for i in range((e - s).days + 1)] if s <= e else []
    if mode == "missing":
        r = conn.execute("SELECT MIN(business_date) a, MAX(business_date) b FROM fetch_status WHERE store_id=? AND status='ok'",
                         (sid,)).fetchone()
        if not r["a"]:
            return []
        s, e = _clip(store, date.fromisoformat(r["a"]), date.fromisoformat(r["b"]))
        ok = {x[0] for x in conn.execute("SELECT business_date FROM fetch_status WHERE store_id=? AND status IN ('ok','empty')", (sid,))}
        return [s + timedelta(days=i) for i in range((e - s).days + 1) if (s + timedelta(days=i)).isoformat() not in ok]
    # new
    last = conn.execute("SELECT MAX(business_date) FROM fetch_status WHERE store_id=? AND status IN ('ok','empty')",
                        (sid,)).fetchone()[0]
    lookback = int(settings.get("collect.lookback_days") or 3)
    s = date.fromisoformat(last) + timedelta(days=1) if last else today - timedelta(days=lookback)
    s, e = _clip(store, s, today)
    days = [s + timedelta(days=i) for i in range((e - s).days + 1)] if s <= e else []
    # 直近の失敗日も再挑戦対象に含める
    failed = [date.fromisoformat(x[0]) for x in conn.execute(
        "SELECT business_date FROM fetch_status WHERE store_id=? AND status IN ('failed','not_published') AND business_date>=?",
        (sid, (today - timedelta(days=lookback)).isoformat()))]
    days = sorted(set(days) | set(failed))
    return days[-int(settings.get("collect.max_dates_per_run") or 7):]


def run_collection(conn, registry, provider_factory: Callable[[dict, dict], Provider], *, mode: str = "new",
                   store_ids: list[int] | None = None, start: date | None = None, end: date | None = None,
                   trigger: str = "manual", today: date | None = None, sleep=time.sleep,
                   inbox_dir: str | Path | None = None) -> dict:
    settings = db.get_settings(conn)
    today = today or date.today()
    cur = conn.execute("INSERT INTO collect_runs(trigger,mode,started_at) VALUES(?,?,?)", (trigger, mode, now_iso()))
    run_id = cur.lastrowid
    conn.commit()
    log = RunLogger(conn, run_id)
    total = SaveResult()
    dates_ok = dates_failed = 0
    touched: set[tuple[int, str]] = set()
    stores = [s for s in list_stores(conn) if (store_ids is None and s["enabled"]) or (store_ids and s["id"] in store_ids)]
    if not stores:
        log("info", "収集対象の店舗がありません（店舗登録・自動取得ONを確認してください）")
    max_retries = int(settings.get("collect.max_retries") or 0)
    backoff = float(settings.get("collect.retry_backoff_sec") or 0)

    for store in stores:
        sid = store["id"]
        slog = lambda lv, msg, d=None, _sid=sid: log(lv, msg, d, _sid)  # noqa: E731
        if store["provider"] == "manual":
            slog("info", f"[{store['name']}] 手入力の店舗のため自動収集の対象外です")
            continue
        if store["provider"] == "inbox":
            if not inbox_dir:
                slog("error", f"[{store['name']}] 取り込みフォルダが設定されていません")
                continue
            r = import_inbox(conn, registry, store, InboxProvider(inbox_dir), slog)
            total.add(r["result"])
            dates_ok += len(r["dates"])
            touched |= {(sid, d) for d in r["dates"]}
            continue
        try:
            provider = provider_factory(store, settings)
        except (ProviderNotPermitted, PermanentFetchError) as e:
            slog("error", f"[{store['name']}] {e}")
            dates_failed += 1
            continue
        try:
            dates = plan_dates(conn, store, mode, today, settings, start, end)
            avail = provider.available_dates(store, min(dates), max(dates)) if dates else None
            if avail is not None:
                skipped = [d for d in dates if d not in set(avail)]
                for d in skipped:
                    _set_status(conn, sid, d.isoformat(), "not_published", 0)
                dates = [d for d in dates if d in set(avail)]
            slog("info", f"[{store['name']}] 取得対象 {len(dates)}日"
                 + (f"（{dates[0]}〜{dates[-1]}）" if dates else ""))
            for d in dates:
                ds = d.isoformat()
                attempt = 0
                while True:
                    attempt += 1
                    try:
                        day = provider.fetch_day(store, d)
                        r = save_day(conn, registry, store, day, log=slog)
                        total.add(r)
                        status = "ok" if day.records else "empty"
                        _set_status(conn, sid, ds, status, attempt, len(day.records), None, day.source_url)
                        slog("info", f"[{store['name']}] {ds}: {len(day.records)}台取得 / 新規{r.inserted} 更新{r.updated} "
                             f"変更なし{r.unchanged} ジャグラー以外{r.skipped_non_juggler} 対象外機種{r.skipped_not_target}"
                             + (f" 機種マスタ未登録のジャグラー{r.unknown_juggler}" if r.unknown_juggler else ""), ds)
                        dates_ok += 1
                        touched.add((sid, ds))
                        break
                    except NotPublishedYet as e:
                        _set_status(conn, sid, ds, "not_published", attempt, 0, str(e))
                        slog("info", f"[{store['name']}] {ds}: 未公開 ({e})", ds)
                        break
                    except (AccessBlocked, ProviderNotPermitted):
                        _set_status(conn, sid, ds, "failed", attempt, 0, "アクセス制限/取得不可")
                        raise
                    except PermanentFetchError as e:
                        _set_status(conn, sid, ds, "failed", attempt, 0, str(e))
                        slog("error", f"[{store['name']}] {ds}: {e}", ds)
                        dates_failed += 1
                        break
                    except FetchError as e:
                        if attempt <= max_retries:
                            slog("warn", f"[{store['name']}] {ds}: {e} → {backoff * attempt:.0f}秒後に再試行（{attempt}/{max_retries}）", ds)
                            sleep(backoff * attempt)
                            continue
                        _set_status(conn, sid, ds, "failed", attempt, 0, str(e))
                        slog("error", f"[{store['name']}] {ds}: 再試行しても取得できませんでした: {e}", ds)
                        dates_failed += 1
                        break
        except (AccessBlocked, ProviderNotPermitted) as e:
            slog("error", f"[{store['name']}] {e}（この店舗の収集を中止しました）")
            dates_failed += 1
        finally:
            provider.close()

    # 収集した日の設定推測を更新（データ収集から推測まで自動で完了させる）
    for sid, ds in sorted(touched):
        try:
            ranking(conn, registry, sid, ds, persist=True)
        except Exception as e:  # 推測の失敗で収集結果を失わない
            log("error", f"設定推測の更新に失敗: {e}", ds, sid)

    status = "ok" if dates_failed == 0 else ("partial" if dates_ok else "failed")
    conn.execute(
        """UPDATE collect_runs SET finished_at=?, status=?, dates_ok=?, dates_failed=?, inserted=?, updated=?,
           unchanged=?, skipped=? WHERE id=?""",
        (now_iso(), status, dates_ok, dates_failed, total.inserted, total.updated, total.unchanged,
         total.skipped_non_juggler + total.skipped_not_target + total.skipped_invalid, run_id))
    conn.commit()
    return {"run_id": run_id, "status": status, "dates_ok": dates_ok, "dates_failed": dates_failed, **total.to_dict()}


def import_inbox(conn, registry, store, inbox: InboxProvider, log) -> dict:
    total = SaveResult()
    dates: set[str] = set()
    for path, recs, msgs in inbox.read_all(store):
        for m in msgs:
            log("warn", f"[{path.name}] {m}")
        r = save_records(conn, registry, store, recs, source="inbox", source_url=f"file:{path.name}", log=log)
        total.add(r)
        by_date: dict[str, int] = {}
        for x in recs:
            by_date[x.business_date] = by_date.get(x.business_date, 0) + 1
        for d, n in by_date.items():
            _set_status(conn, store["id"], d, "ok", 1, n, None, f"file:{path.name}")
        dates |= set(by_date)
        log("info", f"[{store['name']}] {path.name}: {len(recs)}行 / 新規{r.inserted} 更新{r.updated} 変更なし{r.unchanged}")
        inbox.mark_done(path)
    return {"result": total, "dates": dates}
