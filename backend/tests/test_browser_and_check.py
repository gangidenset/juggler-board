"""ブラウザ版の入口（Bridge）と、みんレポ1ページ取得テスト（偽の応答で検証・実サイトにはアクセスしない）。"""
import json
import zipfile

from jugglerboard.browser import Bridge
from jugglerboard.minrepo_check import minrepo_check
from jugglerboard.providers.http import PoliteFetcher

from conftest import FIXTURES
from test_http import opener


def test_bridge_runs_same_api(tmp_path):
    b = Bridge(str(tmp_path / "d"), str(FIXTURES))
    r = json.loads(b.call("POST", "stores", json.dumps({"name": "デモ", "provider": "fixture", "source_url": "fixture://demo_store"})))
    assert r["status"] == 200
    sid = r["body"]["id"]
    r = json.loads(b.call("POST", "collect", json.dumps({"mode": "range", "start": "2026-09-01", "end": "2026-09-03", "store_ids": [sid]})))
    assert r["body"]["inserted"] == 96
    r = json.loads(b.call("GET", f"ranking?store_id={sid}&date=2026-09-02", None))
    assert r["status"] == 200 and r["body"]["ranked"]
    assert json.loads(b.call("GET", "nothing", None))["status"] == 404
    # みんレポはブラウザ版では取得しない（分かりやすいエラー）
    json.loads(b.call("POST", "stores", json.dumps({"name": "み", "provider": "minrepo", "source_url": "https://min-repo.com/x"})))
    r = json.loads(b.call("POST", "collect", json.dumps({"mode": "new"})))
    logs = json.loads(b.call("GET", "collect/logs?level=error", None))["body"]
    assert any("ブラウザ版では" in x["message"] for x in logs)


HTML = ("<title>テスト店</title><h2>マイジャグラーV</h2><table><tr><th>台番</th><th>G数</th><th>差枚</th><th>BB</th><th>RB</th></tr>"
        "<tr><td>5</td><td>8000</td><td>+1,500</td><td>35</td><td>34</td></tr></table>"
        "<h2>スマスロ北斗</h2><table><tr><th>台番</th><th>G数</th><th>差枚</th></tr><tr><td>9</td><td>3000</td><td>-200</td></tr></table>")


def test_minrepo_check_outputs(tmp_path):
    op, calls = opener({"https://min-repo.com/robots.txt": (404, ""), "https://min-repo.com/s/1": (200, HTML)})
    f = PoliteFetcher("t", 10, opener=op, sleep=lambda s: None)
    res = minrepo_check("https://min-repo.com/s/1", "2026-11-25", tmp_path, fetcher=f)
    assert res == {"ok": True, "records": 2, "juggler": 1}
    md = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "| 5 | マイジャグラーV | 一致 | 8000 | 35 | 34 | 1500 |" in md
    assert "ジャグラー 1台 / それ以外 1台" in md
    assert (tmp_path / "page.html").exists() and json.loads((tmp_path / "records.json").read_text())["juggler"][0]["p_high"] > 0.5
    assert calls == ["https://min-repo.com/robots.txt", "https://min-repo.com/s/1"]  # 取得は1ページだけ


def test_minrepo_check_refuses_other_hosts_and_reports_block(tmp_path):
    res = minrepo_check("https://example.com/x", "2026-11-25", tmp_path / "a")
    assert not res["ok"]
    op, _ = opener({"https://min-repo.com/robots.txt": (404, ""), "https://min-repo.com/s/2": (429, "")})
    res = minrepo_check("https://min-repo.com/s/2", "2026-11-25", tmp_path / "b",
                        fetcher=PoliteFetcher("t", 10, opener=op, sleep=lambda s: None))
    assert not res["ok"] and "アクセス制限" in (tmp_path / "b" / "summary.md").read_text(encoding="utf-8")


def test_build_web_demo(tmp_path):
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, str(root / "tools" / "build_web_demo.py"), str(tmp_path)], check=True, capture_output=True)
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "window.JB_LOCAL_MODE = true" in html and "local-runtime.js?v=" in html
    names = zipfile.ZipFile(tmp_path / "jugglerboard.zip").namelist()
    assert "jugglerboard/browser.py" in names and "jugglerboard/data/machines.json" in names
    assert "fixtures/demo_store/2026-09-01.json" in names and not any("__pycache__" in n for n in names)
    assert "openpyxl/__init__.py" in zipfile.ZipFile(tmp_path / "openpyxl.zip").namelist()
