import base64
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from jugglerboard.server import make_handler
from test_excel_and_export import sample_xlsx_bytes


@pytest.fixture
def server(app):
    def start(token=None):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app, token))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return f"http://127.0.0.1:{httpd.server_address[1]}"
    servers = []
    yield start
    for s in servers:
        s.shutdown()


def call(base, path, method="GET", body=None, token=None):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **({"X-Admin-Token": token} if token else {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_full_flow_via_api(server):
    b = server()
    st, s = call(b, "/api/stores", "POST", {"name": "デモ", "provider": "fixture", "source_url": "fixture://demo_store"})
    assert st == 200
    st, dup = call(b, "/api/stores", "POST", {"name": "デモ2", "provider": "fixture", "source_url": "fixture://demo_store"})
    assert st == 400 and "既に登録" in dup["error"]
    st, r = call(b, "/api/collect", "POST", {"mode": "range", "start": "2026-09-01", "end": "2026-09-07"})
    assert st == 200 and r["dates_ok"] == 7 and r["inserted"] == 7 * 32
    st, rk = call(b, f"/api/ranking?store_id={s['id']}&date=2026-09-05")
    assert st == 200 and rk["ranked"]
    st, d = call(b, "/api/dashboard")
    assert d["stores"] == 1 and d["unit_days"] == 224 and d["latest"][0]["business_date"] == "2026-09-07"
    st, an = call(b, f"/api/analysis?store_id={s['id']}&kind=weekday")
    assert st == 200 and an["total"]["n"] == 224
    st, runs = call(b, "/api/collect/runs")
    assert runs[0]["inserted"] == 224
    st, x = call(b, "/api/settings", "POST", {"collect.request_interval_sec": 1})
    assert st == 400
    st, x = call(b, "/api/settings", "POST", {"schedule.enabled": True, "schedule.time": "11:05"})
    assert x["schedule.enabled"] is True
    st, imp = call(b, "/api/import", "POST", {"store_id": s["id"], "filename": "s.xlsx",
                                             "content_base64": base64.b64encode(sample_xlsx_bytes()).decode()})
    assert st == 200 and imp["inserted"] == 8
    st, exp = call(b, f"/api/export/pwa?store_id={s['id']}")
    assert exp["_type"] == "juggler_app_backup" and len(exp["data"]) > 200
    st, x = call(b, f"/api/stores/{s['id']}", "DELETE")
    assert st == 200
    st, d = call(b, "/api/dashboard")
    assert d["stores"] == 0 and d["unit_days"] == 232  # 店舗削除でも台データは残る
    st, x = call(b, "/api/backup", "POST", {})
    assert st == 200


def test_token_required_when_set(server):
    b = server(token="secret-token-xyz")
    assert call(b, "/api/dashboard")[0] == 401
    assert call(b, "/api/dashboard", token="wrong")[0] == 401
    assert call(b, "/api/dashboard", token="secret-token-xyz")[0] == 200
    with urllib.request.urlopen(b + "/") as r:  # 画面自体はトークンなしで開ける（API はトークン必須）
        assert r.status == 200


def test_refuses_public_bind_without_token(app, monkeypatch):
    from jugglerboard.server import serve
    monkeypatch.delenv("JB_ADMIN_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        serve(app, host="0.0.0.0", port=0, with_scheduler=False)


def test_scheduler_runs_once_per_day(app, demo_store):
    from datetime import datetime
    from jugglerboard import db
    from jugglerboard.scheduler import DailyScheduler
    sch = DailyScheduler(app)
    assert sch.tick(datetime(2026, 9, 5, 12, 0)) is None  # OFF のときは動かない
    db.set_setting(app.conn, "schedule.enabled", True)
    db.set_setting(app.conn, "schedule.time", "10:30")
    assert sch.tick(datetime(2026, 9, 5, 10, 0)) is None
    assert sch.tick(datetime(2026, 9, 5, 10, 31)) is not None
    assert sch.tick(datetime(2026, 9, 5, 11, 0)) is None  # 同じ日は1回だけ
    assert sch.next_at == datetime(2026, 9, 6, 10, 30)
