"""管理画面＋JSON API サーバー（標準ライブラリのみ）。

セキュリティ:
  - 既定は 127.0.0.1 のみで待ち受け（同じPC内からだけ使える）
  - スマホなど他の端末から使う場合は --host 0.0.0.0 とし、環境変数 JB_ADMIN_TOKEN の設定を必須にする
    （トークンは画面で一度入力すると端末に保存され、X-Admin-Token ヘッダで送られる）
  - トークンはコードやリポジトリに書かない
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import traceback
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import analysis, db
from .collector import run_collection
from .export import to_pwa_backup
from .models import model_from_input
from .providers.base import PermanentFetchError
from .providers.files import read_workbook
from .ranking import RANK_METRICS, ranking
from .store import create_store, delete_store, get_store, list_stores, save_records, store_dates, update_store

WEB_DIR = Path(__file__).parent / "web"


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def dashboard(app) -> dict:
    c = app.conn
    last_run = c.execute("SELECT * FROM collect_runs ORDER BY id DESC LIMIT 1").fetchone()
    last_ok = c.execute("SELECT MAX(last_attempt_at) FROM fetch_status WHERE status='ok'").fetchone()[0]
    today = date.today().isoformat()
    today_runs = c.execute("SELECT COUNT(*), COALESCE(SUM(inserted),0), COALESCE(SUM(updated),0) FROM collect_runs "
                           "WHERE started_at>=?", (today,)).fetchone()
    errors_today = c.execute("SELECT COUNT(*) FROM collect_logs WHERE level='error' AND created_at>=?", (today,)).fetchone()[0]
    errors_7d = c.execute("SELECT COUNT(*) FROM collect_logs WHERE level='error' AND created_at>=date('now','-7 day')").fetchone()[0]
    latest = []
    for s in list_stores(c):
        d = c.execute("SELECT MAX(business_date) FROM unit_days WHERE store_id=?", (s["id"],)).fetchone()[0]
        if not d:
            continue
        r = ranking(c, app.registry, s["id"], d, persist=False)
        latest.append({"store_id": s["id"], "store_name": s["name"], "business_date": d,
                       "top": [{k: x[k] for k in ("rank", "unit_no", "model_name", "games", "big", "reg", "diff",
                                                  "p_high", "best", "reliability")} for x in r["ranked"][:3]],
                       "units": len(r["ranked"]) + len(r["insufficient"])})
    return {
        "last_fetch_at": last_ok,
        "last_run": dict(last_run) if last_run else None,
        "stores": c.execute("SELECT COUNT(*) FROM stores WHERE deleted_at IS NULL").fetchone()[0],
        "stores_enabled": c.execute("SELECT COUNT(*) FROM stores WHERE deleted_at IS NULL AND enabled=1").fetchone()[0],
        "unit_days": c.execute("SELECT COUNT(*) FROM unit_days").fetchone()[0],
        "dates": c.execute("SELECT COUNT(DISTINCT store_id||business_date) FROM unit_days").fetchone()[0],
        "today": {"runs": today_runs[0], "inserted": today_runs[1], "updated": today_runs[2], "errors": errors_today},
        "errors_7d": errors_7d,
        "schedule": {"enabled": db.get_setting(c, "schedule.enabled"), "time": db.get_setting(c, "schedule.time"),
                     "next_at": app.scheduler.next_at.isoformat() if getattr(app, "scheduler", None) and app.scheduler.next_at else None},
        "minrepo_permission_confirmed": db.get_setting(c, "minrepo.permission_confirmed"),
        "latest": latest,
    }


def _d(s, name):
    if s in (None, ""):
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ApiError(400, f"{name} は YYYY-MM-DD 形式で指定してください")


def route(app, method: str, path: str, q: dict, body: dict | None):
    c, reg = app.conn, app.registry
    parts = [p for p in path.split("/") if p][1:]  # 先頭の 'api' を除く
    one = lambda k, default=None: (q.get(k) or [default])[0]  # noqa: E731
    if parts == ["dashboard"]:
        return dashboard(app)
    if parts == ["models"]:
        if method == "GET":
            return [m.to_dict() for m in reg.models.values()]
        if method == "POST":
            b = body or {}
            try:
                m = model_from_input(b, reg.get(b.get("id")))
            except ValueError as e:
                raise ApiError(400, str(e))
            db.upsert_model(c, m, origin="user")
            c.commit()
            reg.add(m)
            return m.to_dict()
    if parts == ["models", "import_pwa"] and method == "POST":
        # 既存アプリの「JSONで完全バックアップ出力」のファイル（またはその machines 配列）から機種設定を取り込む
        b = body or {}
        machines = b.get("machines") if isinstance(b, dict) else None
        if not isinstance(machines, list) or not machines:
            raise ApiError(400, "既存アプリのバックアップJSON（machines を含むもの）を選んでください")
        out = {"added": [], "updated": [], "unchanged": [], "errors": []}
        for x in machines:
            try:
                existing = reg.get(x.get("id"))
                if existing is None:  # ID が違っても機種名（別名含む）が完全一致すれば同じ機種とみなす
                    mm = reg.match(x.get("name"))
                    existing = mm.model if mm.method == "exact" else None
                m = model_from_input({**x, "id": existing.id if existing else x.get("id"),
                                      "source": "手入力（既存アプリから取り込み）"}, existing)
            except ValueError as e:
                out["errors"].append(f"{x.get('name')}: {e}")
                continue
            key = "added" if existing is None else ("updated" if m.version != existing.version else "unchanged")
            if key != "unchanged":
                db.upsert_model(c, m, origin="user")
                reg.add(m)
            out[key].append(m.name)
        c.commit()
        return out
    if parts == ["stores"]:
        if method == "GET":
            out = list_stores(c)
            for s in out:
                r = c.execute("SELECT COUNT(*) n, MAX(business_date) last, MIN(business_date) first FROM unit_days WHERE store_id=?",
                              (s["id"],)).fetchone()
                s.update({"unit_days": r["n"], "last_date": r["last"], "first_date": r["first"]})
            return out
        if method == "POST":
            b = body or {}
            try:
                sid = create_store(c, b.get("name"), b.get("provider") or "manual", b.get("source_url") or None,
                                   b.get("day_url_template") or None, bool(b.get("enabled", True)),
                                   b.get("target_models") or None, b.get("fetch_start_date") or None,
                                   b.get("fetch_end_date") or None, b.get("notes"))
            except ValueError as e:
                raise ApiError(400, str(e))
            return get_store(c, sid)
    if len(parts) == 2 and parts[0] == "stores":
        sid = int(parts[1])
        if not get_store(c, sid):
            raise ApiError(404, "店舗が見つかりません")
        if method == "GET":
            return get_store(c, sid)
        if method in ("POST", "PATCH"):
            update_store(c, sid, **(body or {}))
            return get_store(c, sid)
        if method == "DELETE":
            delete_store(c, sid)
            return {"ok": True, "note": "店舗を削除しました（蓄積済みの台データは保持しています）"}
    if len(parts) == 3 and parts[0] == "stores" and parts[2] == "dates":
        return store_dates(c, int(parts[1]))
    if parts == ["collect"] and method == "POST":
        b = body or {}
        mode = b.get("mode") or "new"
        if mode not in ("new", "range", "missing"):
            raise ApiError(400, "mode は new / range / missing のいずれか")
        try:
            return run_collection(c, reg, app.provider_factory, mode=mode,
                                  store_ids=[int(x) for x in b["store_ids"]] if b.get("store_ids") else None,
                                  start=_d(b.get("start"), "start"), end=_d(b.get("end"), "end"),
                                  trigger="manual", inbox_dir=app.inbox_dir)
        except ValueError as e:
            raise ApiError(400, str(e))
    if parts == ["collect", "runs"]:
        return [dict(r) for r in c.execute("SELECT * FROM collect_runs ORDER BY id DESC LIMIT ?", (int(one("limit", 30)),))]
    if parts == ["collect", "logs"]:
        lv = one("level")
        sql = "SELECT l.*, s.name store_name FROM collect_logs l LEFT JOIN stores s ON s.id=l.store_id"
        args: list = []
        if lv:
            sql += " WHERE l.level=?"
            args.append(lv)
        if one("run_id"):
            sql += (" AND" if args else " WHERE") + " l.run_id=?"
            args.append(int(one("run_id")))
        sql += " ORDER BY l.id DESC LIMIT ?"
        args.append(int(one("limit", 100)))
        return [dict(r) for r in c.execute(sql, args)]
    if parts == ["collect", "status"]:
        sid = int(one("store_id"))
        return [dict(r) for r in c.execute(
            "SELECT * FROM fetch_status WHERE store_id=? AND status!='ok' ORDER BY business_date DESC LIMIT 200", (sid,))]
    if parts == ["settings"]:
        if method == "GET":
            return db.get_settings(c)
        if method == "POST":
            for k, v in (body or {}).items():
                if k == "schedule.time":
                    hh, mm = str(v).split(":")
                    if not (0 <= int(hh) < 24 and 0 <= int(mm) < 60):
                        raise ApiError(400, "時刻は HH:MM で指定してください")
                if k == "collect.request_interval_sec" and float(v) < 5:
                    raise ApiError(400, "サイトへの負荷を考慮し、待ち時間は5秒以上にしてください")
                try:
                    db.set_setting(c, k, v)
                except KeyError as e:
                    raise ApiError(400, str(e))
            return db.get_settings(c)
    if parts == ["ranking"]:
        sid = int(one("store_id"))
        d = one("date") or c.execute("SELECT MAX(business_date) FROM unit_days WHERE store_id=?", (sid,)).fetchone()[0]
        if not d:
            raise ApiError(404, "この店舗のデータがまだありません")
        metric = one("metric", "p_high")
        if metric not in RANK_METRICS:
            raise ApiError(400, "metric が不正です")
        return ranking(c, reg, sid, d, one("model_id") or None, metric=metric)
    if parts == ["analysis"]:
        try:
            return analysis.analyze(c, reg, int(one("store_id")), one("kind", "overview"), one("start") or None,
                                    one("end") or None, one("model_id") or None)
        except ValueError as e:
            raise ApiError(400, str(e))
    if parts == ["events"]:
        if method == "GET":
            return [dict(r) for r in c.execute("SELECT * FROM event_days WHERE store_id=? ORDER BY date DESC",
                                               (int(one("store_id")),))]
        if method == "POST":
            b = body or {}
            _d(b.get("date"), "date")
            if not b.get("label"):
                raise ApiError(400, "特定日の名前を入力してください")
            c.execute("INSERT OR IGNORE INTO event_days(store_id,date,label,source) VALUES(?,?,?,?)",
                      (int(b["store_id"]), b["date"], b["label"], b.get("source")))
            c.commit()
            return {"ok": True}
    if parts == ["import"] and method == "POST":
        b = body or {}
        sid = int(b.get("store_id") or 0)
        store = get_store(c, sid)
        if not store:
            raise ApiError(404, "店舗が見つかりません")
        try:
            content = base64.b64decode(b.get("content_base64") or "")
            recs, msgs = read_workbook(content, b.get("filename") or "upload.xlsx")
        except PermanentFetchError as e:
            raise ApiError(400, str(e))
        logs = []
        res = save_records(c, reg, store, recs, source="excel" if not str(b.get("filename", "")).lower().endswith(".csv") else "csv",
                           source_url=f"upload:{b.get('filename')}", default_model_id=b.get("default_model_id") or None,
                           log=lambda lv, m, d=None: logs.append(m))
        from .collector import _set_status
        for ds in sorted({r.business_date for r in recs}):
            _set_status(c, sid, ds, "ok", 1, sum(1 for r in recs if r.business_date == ds), None, f"upload:{b.get('filename')}")
        return {"rows": len(recs), **res.to_dict(), "messages": msgs + logs}
    if parts == ["export", "pwa"]:
        return to_pwa_backup(c, reg, int(one("store_id")), one("start") or None, one("end") or None)
    if parts == ["backup"] and method == "POST":
        p = db.backup_db(c, app.backup_dir)
        return {"ok": True, "file": p.name}
    raise ApiError(404, "API が見つかりません")


def make_handler(app, token: str | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "jugglerboard"

        def log_message(self, fmt, *args):  # アクセスログは標準出力に簡潔に
            if os.environ.get("JB_ACCESS_LOG"):
                super().log_message(fmt, *args)

        def _send(self, status, payload, ctype="application/json; charset=utf-8"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self):
            if not token:
                return True
            got = self.headers.get("X-Admin-Token") or ""
            return hmac.compare_digest(got.encode(), token.encode())

        def _handle(self, method):
            u = urlsplit(self.path)
            if not u.path.startswith("/api/"):
                if method != "GET":
                    return self._send(405, {"error": "method not allowed"})
                name = "index.html" if u.path in ("/", "/index.html") else None
                if name is None:
                    return self._send(404, {"error": "not found"})
                return self._send(200, (WEB_DIR / name).read_bytes(), "text/html; charset=utf-8")
            if not self._authorized():
                return self._send(401, {"error": "管理トークンが必要です"})
            body = None
            if method in ("POST", "PATCH", "PUT"):
                n = int(self.headers.get("Content-Length") or 0)
                if n > 30 * 1024 * 1024:
                    return self._send(413, {"error": "ファイルが大きすぎます"})
                raw = self.rfile.read(n) if n else b""
                try:
                    body = json.loads(raw or b"{}")
                except json.JSONDecodeError:
                    return self._send(400, {"error": "JSON が不正です"})
            try:
                with app.lock:
                    res = route(app, method, u.path, parse_qs(u.query), body)
                self._send(200, res)
            except ApiError as e:
                self._send(e.status, {"error": str(e)})
            except (TypeError, ValueError) as e:
                self._send(400, {"error": f"入力が不正です: {e}"})
            except Exception as e:  # pragma: no cover
                traceback.print_exc()
                self._send(500, {"error": f"内部エラー: {e}"})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PATCH(self):
            self._handle("PATCH")

        def do_DELETE(self):
            self._handle("DELETE")

    return Handler


def serve(app, host="127.0.0.1", port=8765, with_scheduler=True, insecure=False):
    token = os.environ.get("JB_ADMIN_TOKEN") or None
    if host not in ("127.0.0.1", "localhost", "::1") and not token and not insecure:
        raise SystemExit("他の端末から接続できるように公開する場合は、環境変数 JB_ADMIN_TOKEN（推測されにくい文字列）を設定してください。")
    if with_scheduler:
        from .scheduler import DailyScheduler
        app.scheduler = DailyScheduler(app)
        app.scheduler.start()
    httpd = ThreadingHTTPServer((host, port), make_handler(app, token))
    print(f"管理画面: http://{host}:{port}/  （データ: {app.data_dir}）  Ctrl+C で終了")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
