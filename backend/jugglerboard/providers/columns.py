"""表の列名（見出し）→ 共通項目 の対応表。Excel・CSV・HTML 表で共通に使う。

既存アプリの Excel 列名（日付/台番/差枚/G数/出率/BB/RB/合成/BB率/RB率）を含む。
"""
from __future__ import annotations

import unicodedata

from .base import UnitRecord, parse_int, parse_percent, parse_rate_denom

HEADER_ALIASES: dict[str, list[str]] = {
    "date": ["日付", "営業日", "date"],
    "unit_no": ["台番", "台番号", "台no", "台", "no", "番号"],
    "model_name": ["機種", "機種名", "model"],
    "games": ["g数", "ゲーム数", "総回転", "総回転数", "回転数", "総g数", "累計スタート", "総ゲーム数", "games"],
    "big": ["bb", "big", "big回数", "bb回数", "ビッグ"],
    "reg": ["rb", "reg", "reg回数", "rb回数", "レギュラー"],
    "big_rate": ["bb率", "bb確率", "big確率", "big率", "ビッグ確率"],
    "reg_rate": ["rb率", "rb確率", "reg確率", "reg率", "レギュラー確率"],
    "combined_rate": ["合成", "合成確率", "ボーナス合成", "bonus合成"],
    "diff": ["差枚", "差枚数", "差玉", "推定差枚"],
    "payout_rate": ["出率", "機械割", "payout"],
}


def norm_header(h) -> str:
    return unicodedata.normalize("NFKC", str(h or "")).strip().lower().replace(" ", "").replace("　", "")


_LOOKUP = {}
for field_name, names in HEADER_ALIASES.items():
    for n in names:
        _LOOKUP[norm_header(n)] = field_name


def map_headers(headers: list) -> dict[int, str]:
    """列番号 → 項目名。最初に一致した列を採用する。"""
    out, used = {}, set()
    for i, h in enumerate(headers):
        f = _LOOKUP.get(norm_header(h))
        if f and f not in used:
            out[i] = f
            used.add(f)
    return out


def row_to_record(values: dict[str, object], business_date: str, raw: dict, default_model: str | None = None) -> UnitRecord | None:
    """項目名→値 の辞書から UnitRecord を作る。台番号が数値でなければ None（平均行・合計行など）。"""
    unit_no = parse_int(values.get("unit_no"))
    if unit_no is None:
        return None
    s = str(values.get("unit_no") or "").strip()
    if s in ("平均", "合計", "計"):
        return None
    return UnitRecord(
        business_date=business_date,
        unit_no=unit_no,
        model_name=(str(values["model_name"]).strip() if values.get("model_name") not in (None, "") else default_model),
        games=parse_int(values.get("games")),
        big=parse_int(values.get("big")),
        reg=parse_int(values.get("reg")),
        big_rate=parse_rate_denom(values.get("big_rate")),
        reg_rate=parse_rate_denom(values.get("reg_rate")),
        combined_rate=parse_rate_denom(values.get("combined_rate")),
        diff=parse_int(values.get("diff")),
        payout_rate=parse_percent(values.get("payout_rate")),
        raw={k: (v if isinstance(v, (int, float)) or v is None else str(v)) for k, v in raw.items()},
    )
