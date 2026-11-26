"""行儀のよい HTTP 取得（robots.txt 遵守・待ち時間・アクセス制限検知）。

- robots.txt で禁止されている URL は取得しない（ProviderNotPermitted）
- 同じホストへのリクエストは最低 interval 秒あける
- 403 / 429 / CAPTCHA らしき応答を検知したら AccessBlocked を送出し、その実行を止める
  （User-Agent の偽装・プロキシ切替・CAPTCHA 突破などの回避策は一切実装しない）
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import urlsplit

from .base import AccessBlocked, FetchError, NotPublishedYet, ProviderNotPermitted

CAPTCHA_MARKERS = ("captcha", "g-recaptcha", "h-captcha", "cf-challenge", "challenge-platform", "アクセスが制限")


class PoliteFetcher:
    def __init__(self, user_agent: str, interval_sec: float = 10.0, timeout: float = 30.0,
                 opener=None, sleep=time.sleep, clock=time.monotonic):
        if not user_agent:
            raise ProviderNotPermitted("User-Agent（連絡先を含む識別可能な名前）が未設定です。")
        self.user_agent = user_agent
        self.interval = max(1.0, float(interval_sec))
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self.request_count = 0

    def _wait(self, host: str):
        last = self._last.get(host)
        if last is not None:
            remain = self.interval - (self._clock() - last)
            if remain > 0:
                self._sleep(remain)
        self._last[host] = self._clock()

    def _raw_get(self, url: str) -> tuple[int, str]:
        host = urlsplit(url).netloc
        self._wait(host)
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent, "Accept-Language": "ja"})
        self.request_count += 1
        try:
            with self._open(req, timeout=self.timeout) as res:
                body = res.read()
                charset = res.headers.get_content_charset() or "utf-8"
                return res.status, body.decode(charset, errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, ""
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FetchError(f"通信エラー: {e}") from e

    def robots_allows(self, url: str) -> bool:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        rp = self._robots.get(base)
        if rp is None:
            rp = urllib.robotparser.RobotFileParser()
            status, text = self._raw_get(base + "/robots.txt")
            if status in (401, 403):
                rp.disallow_all = True       # robots.txt 自体が拒否されている → 取得しない
            elif status >= 400 or not text:
                rp.allow_all = True          # robots.txt が無い（404）→ 制限なし（RFC 9309）
            else:
                rp.parse(text.splitlines())
            self._robots[base] = rp
        return rp.can_fetch(self.user_agent, url)

    def get(self, url: str) -> str:
        if not self.robots_allows(url):
            raise ProviderNotPermitted(f"robots.txt により取得が禁止されています: {url}")
        status, text = self._raw_get(url)
        if status in (403, 429, 503):
            raise AccessBlocked(f"アクセス制限を検知しました（HTTP {status}）。回避はせず収集を停止します: {url}")
        if status == 404:
            raise NotPublishedYet(f"ページがありません（404）: {url}")
        if status >= 400:
            raise FetchError(f"HTTP {status}: {url}")
        low = text.lower()
        if any(m in low for m in CAPTCHA_MARKERS):
            raise AccessBlocked(f"CAPTCHA／アクセス確認画面を検知しました。回避はせず収集を停止します: {url}")
        return text
