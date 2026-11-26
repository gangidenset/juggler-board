"""みんレポ（https://min-repo.com/）取得プロバイダ。

【現状：実アクセスは保留（既定で無効）】
このリポジトリの作業環境からは min-repo.com に到達できず、利用規約・robots.txt・公開APIの有無を
確認できなかった。そのため、以下の条件がそろうまで1リクエストも送らない作りにしている。

  1. 設定 minrepo.permission_confirmed = true
     （利用規約を確認し、自動取得が許可されている／運営者の許可を得たことを利用者が記録する）
  2. 設定 minrepo.permission_note に「誰が・いつ・何を根拠に確認したか」を記入
  3. 設定 minrepo.user_agent に連絡先入りの識別可能な User-Agent を設定
  4. 店舗ごとに day_url_template（営業日ページURLのひな形）を登録
  5. 取得の都度 robots.txt を確認し、禁止されていれば取得しない

ページの読み取りは見出し名ベースの汎用表パーサ（html_table.py）で行う。
実ページで列名や構成が違った場合は、構造確認後に parse_day_page() を調整すること。
"""
from __future__ import annotations

from datetime import date

from .base import DayResult, NotPublishedYet, PermanentFetchError, Provider, ProviderNotPermitted
from .html_table import parse_unit_tables
from .http import PoliteFetcher

ALLOWED_HOSTS = ("min-repo.com", "www.min-repo.com")


def build_day_url(template: str, d: date) -> str:
    return (template.replace("{date}", d.isoformat())
            .replace("{yyyymmdd}", d.strftime("%Y%m%d"))
            .replace("{yyyy}", d.strftime("%Y")).replace("{mm}", d.strftime("%m")).replace("{dd}", d.strftime("%d"))
            .replace("{m}", str(d.month)).replace("{d}", str(d.day)))


def parse_day_page(html: str, business_date: str):
    records, info = parse_unit_tables(html, business_date)
    return records, info


class MinRepoProvider(Provider):
    name = "minrepo"

    def __init__(self, settings: dict, fetcher: PoliteFetcher | None = None):
        if not settings.get("minrepo.permission_confirmed"):
            raise ProviderNotPermitted(
                "みんレポの利用条件（自動取得の可否）が未確認のため、取得を行いません。"
                "利用規約の確認・運営者の許可取得後に、設定で permission_confirmed を有効にしてください。")
        if not str(settings.get("minrepo.permission_note") or "").strip():
            raise ProviderNotPermitted("許可の根拠（minrepo.permission_note）が未記入です。")
        self.fetcher = fetcher or PoliteFetcher(
            user_agent=str(settings.get("minrepo.user_agent") or ""),
            interval_sec=float(settings.get("collect.request_interval_sec") or 10))

    def fetch_day(self, store: dict, business_date: date) -> DayResult:
        tpl = store.get("day_url_template")
        if not tpl:
            raise PermanentFetchError("店舗に営業日ページURLのひな形（day_url_template）が登録されていません。")
        url = build_day_url(tpl, business_date)
        from urllib.parse import urlsplit
        if urlsplit(url).hostname not in ALLOWED_HOSTS:
            raise PermanentFetchError(f"みんレポ以外のURLは取得しません: {url}")
        html = self.fetcher.get(url)
        records, info = parse_day_page(html, business_date.isoformat())
        if info["tables_used"] == 0:
            # 表が無い＝未公開か、ページ構造が想定と違う。0件を「取得成功」とはしない
            raise NotPublishedYet(f"台データの表が見つかりません（未公開またはページ構造の相違）: {url}")
        return DayResult(business_date.isoformat(), records, source=self.name, source_url=url, store_name=info.get("title"))
