"""データ取得元（プロバイダ）の共通インターフェースと、共通データ形式。

Excel・CSV・みんレポ・テストデータのどこから来たデータも UnitRecord に変換してから
保存・推測する。値が取得元に存在しない項目は None（DB では NULL）のまま扱い、推測で埋めない。
"""
from __future__ import annotations

import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import date


@dataclass
class UnitRecord:
    business_date: str            # YYYY-MM-DD
    unit_no: int
    model_name: str | None = None
    games: int | None = None
    big: int | None = None
    reg: int | None = None
    big_rate: float | None = None       # 取得元に表示された BIG 確率の分母
    reg_rate: float | None = None
    combined_rate: float | None = None
    diff: int | None = None
    payout_rate: float | None = None    # 出率（%）
    raw: dict = field(default_factory=dict)  # 取得元の値（文字列のまま）

    def to_dict(self):
        return asdict(self)


@dataclass
class DayResult:
    business_date: str
    records: list[UnitRecord]
    source: str
    source_url: str | None = None
    store_name: str | None = None   # 取得元ページに表示されていた店舗名（照合用）


class FetchError(Exception):
    """取得失敗（リトライしてよい）。"""


class PermanentFetchError(FetchError):
    """設定不備・ページ構造不一致など、リトライしても直らない失敗。"""


class NotPublishedYet(FetchError):
    """その営業日のデータがまだ公開されていない（エラーではない）。"""


class ProviderNotPermitted(PermanentFetchError):
    """利用条件が確認できていない／robots.txt で禁止されているため取得しない。"""


class AccessBlocked(PermanentFetchError):
    """403/429・CAPTCHA 等のアクセス制限を検知した。回避は行わず、その実行を中止する。"""


class Provider(ABC):
    name: str = "base"

    @abstractmethod
    def fetch_day(self, store: dict, business_date: date) -> DayResult:
        """店舗×営業日の台データを取得する。公開前なら NotPublishedYet を送出する。"""

    def available_dates(self, store: dict, start: date, end: date) -> list[date] | None:
        """取得可能な営業日の一覧。分からないプロバイダは None（期間内を順に試す）。"""
        return None

    def close(self):
        pass


# ---------------------------------------------------------------- 値の解析
_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")


def _clean(s) -> str:
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s)).strip()
    return s.replace(",", "").replace("枚", "").replace("G", "").replace("回", "").strip()


def parse_int(s) -> int | None:
    if isinstance(s, bool):
        return None
    if isinstance(s, int):
        return s
    if isinstance(s, float):
        return int(round(s)) if s == s else None
    c = _clean(s)
    if c in ("", "-", "--", "―", "−", "ー", "*", "不明"):
        return None
    c = c.replace("−", "-").replace("▲", "-").replace("△", "-")
    m = _NUM.search(c)
    if not m:
        return None
    try:
        return int(round(float(m.group(0))))
    except ValueError:
        return None


def parse_float(s) -> float | None:
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s)
    c = _clean(s).replace("%", "")
    if c in ("", "-", "--", "―"):
        return None
    m = _NUM.search(c)
    return float(m.group(0)) if m else None


def parse_rate_denom(s) -> float | None:
    """'1/245.3' / '245.3' / '1/245' → 245.3。'-' や空は None。"""
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s) if s > 0 else None
    c = _clean(s)
    if not c or c in ("-", "--", "―"):
        return None
    if "/" in c:
        a, _, b = c.partition("/")
        num = parse_float(a) or 1.0
        den = parse_float(b)
        if den is None or num == 0:
            return None
        return round(den / num, 1)
    v = parse_float(c)
    return v if v and v > 0 else None


def parse_percent(s) -> float | None:
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s) * 100 if 0 < s < 3 else float(s)  # Excel で 1.149 のように比率で入っている場合
    return parse_float(s)
