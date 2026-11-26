"""PoliteFetcher / MinRepoProvider（実サイトにはアクセスしない。偽の応答で検証）。"""
import io
from datetime import date

import pytest

from jugglerboard.providers.base import AccessBlocked, NotPublishedYet, PermanentFetchError, ProviderNotPermitted
from jugglerboard.providers.http import PoliteFetcher
from jugglerboard.providers.minrepo import MinRepoProvider, build_day_url


class FakeRes(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(body.encode())
        self.status = status

        class H:
            def get_content_charset(self):
                return "utf-8"
        self.headers = H()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def opener(pages):
    calls = []

    def _open(req, timeout=None):
        url = req.full_url
        calls.append(url)
        st, body = pages.get(url, (404, ""))
        if st >= 400:
            import urllib.error
            raise urllib.error.HTTPError(url, st, "x", {}, None)
        return FakeRes(st, body)
    return _open, calls


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_robots_disallow_blocks():
    op, calls = opener({"https://ex.com/robots.txt": (200, "User-agent: *\nDisallow: /data/\n")})
    f = PoliteFetcher("test-agent", 10, opener=op, sleep=lambda s: None)
    with pytest.raises(ProviderNotPermitted):
        f.get("https://ex.com/data/1")
    assert calls == ["https://ex.com/robots.txt"]


def test_rate_limit_and_block_detection():
    clk = Clock()
    op, calls = opener({"https://ex.com/robots.txt": (200, "User-agent: *\nAllow: /\n"),
                        "https://ex.com/a": (200, "<table></table>"),
                        "https://ex.com/b": (429, ""),
                        "https://ex.com/c": (200, "<div class='g-recaptcha'></div>")})
    slept = []
    f = PoliteFetcher("test-agent", 10, opener=op, sleep=lambda s: (slept.append(s), clk.sleep(s)), clock=clk)
    f.get("https://ex.com/a")
    with pytest.raises(AccessBlocked):
        f.get("https://ex.com/b")
    with pytest.raises(AccessBlocked):
        f.get("https://ex.com/c")
    with pytest.raises(NotPublishedYet):
        f.get("https://ex.com/zzz")
    assert all(s == pytest.approx(10) for s in slept) and len(slept) == 4  # 毎回10秒あけている


def test_user_agent_required():
    with pytest.raises(ProviderNotPermitted):
        PoliteFetcher("")


def test_minrepo_gate():
    with pytest.raises(ProviderNotPermitted):
        MinRepoProvider({"minrepo.permission_confirmed": False})
    with pytest.raises(ProviderNotPermitted):
        MinRepoProvider({"minrepo.permission_confirmed": True, "minrepo.permission_note": ""})


def test_minrepo_with_permission_uses_fetcher_and_parser():
    html = "<h2>マイジャグラーV</h2><table><tr><th>台番</th><th>G数</th><th>BB</th><th>RB</th></tr><tr><td>5</td><td>3000</td><td>12</td><td>9</td></tr></table>"
    op, calls = opener({"https://min-repo.com/robots.txt": (404, ""),
                        "https://min-repo.com/s/2026-10-01": (200, html)})
    f = PoliteFetcher("test-agent", 10, opener=op, sleep=lambda s: None)
    p = MinRepoProvider({"minrepo.permission_confirmed": True, "minrepo.permission_note": "テスト"}, fetcher=f)
    day = p.fetch_day({"day_url_template": "https://min-repo.com/s/{date}"}, date(2026, 10, 1))
    assert [(r.unit_no, r.games, r.big, r.reg, r.model_name) for r in day.records] == [(5, 3000, 12, 9, "マイジャグラーV")]
    with pytest.raises(PermanentFetchError):
        p.fetch_day({"day_url_template": "https://other.example/{date}"}, date(2026, 10, 1))
    with pytest.raises(NotPublishedYet):  # 表が無いページを「0件取得成功」にしない
        op2, _ = opener({"https://min-repo.com/robots.txt": (404, ""), "https://min-repo.com/s/2026-10-02": (200, "<p>準備中</p>")})
        p.fetcher = PoliteFetcher("test-agent", 10, opener=op2, sleep=lambda s: None)
        p.fetch_day({"day_url_template": "https://min-repo.com/s/{date}"}, date(2026, 10, 2))


def test_build_day_url():
    assert build_day_url("https://min-repo.com/x/{yyyymmdd}/", date(2026, 1, 2)) == "https://min-repo.com/x/20260102/"
