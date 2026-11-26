"""ファイル系の取得元。

- read_workbook(): 既存アプリと同じ形式の Excel / CSV（シート名 = 機種名、列 = 日付・台番・差枚・G数・BB・RB …）
- InboxProvider: 店舗ごとのフォルダ（inbox/<店舗ID>/）に置かれた Excel/CSV を定期的に取り込む「代替データ入力」
- FixtureProvider: テスト・デモ用の JSON データ（fixtures/<店舗キー>/<YYYY-MM-DD>.json）
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime
from pathlib import Path

from .base import DayResult, NotPublishedYet, PermanentFetchError, Provider, UnitRecord, parse_int
from .columns import map_headers, row_to_record


def excel_date_to_str(v) -> str | None:
    """既存アプリの excelDateToStr と同じ解釈（Excelのシリアル値 / 2026/09/11 / 2026-09-11 / 2026年9月11日）。"""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if v <= 0:
            return None
        base = datetime(1899, 12, 30)
        from datetime import timedelta
        return (base + timedelta(days=int(v))).date().isoformat()
    if isinstance(v, str):
        import re
        m = re.match(r"^\s*(\d{4})[/\-年](\d{1,2})[/\-月](\d{1,2})", v)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return None


def _rows_to_records(rows: list[list], sheet_name: str, log: list[str]) -> list[UnitRecord]:
    if not rows:
        return []
    header = [("" if h is None else str(h)) for h in rows[0]]
    colmap = map_headers(header)
    if "unit_no" not in colmap.values():
        log.append(f"[{sheet_name}] 台番の列が見つからないためスキップ")
        return []
    out = []
    for i, r in enumerate(rows[1:], start=2):
        values = {f: (r[c] if c < len(r) else None) for c, f in colmap.items()}
        d = excel_date_to_str(values.get("date"))
        raw_unit = "" if values.get("unit_no") is None else str(values.get("unit_no")).strip()
        if raw_unit in ("", "平均"):
            continue
        if not d:
            log.append(f"[{sheet_name}] 行{i}: 日付が不正です")
            continue
        raw = {header[c]: (r[c] if c < len(r) else None) for c in range(len(header)) if header[c]}
        rec = row_to_record(values, d, raw, default_model=sheet_name)
        if rec is None:
            log.append(f"[{sheet_name}] 行{i}: 台番号 {raw_unit} が数値として認識できません")
            continue
        out.append(rec)
    return out


def read_workbook(content: bytes, filename: str) -> tuple[list[UnitRecord], list[str]]:
    """Excel(.xlsx)/CSV を読み、シートごとに「シート名＝機種名」として UnitRecord にする。"""
    log: list[str] = []
    name = filename.lower()
    if name.endswith(".csv"):
        text = None
        for enc in ("utf-8-sig", "cp932"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise PermanentFetchError("CSV の文字コードを判別できません（UTF-8 か Shift_JIS で保存してください）")
        rows = list(csv.reader(io.StringIO(text)))
        sheet = Path(filename).stem
        return _rows_to_records(rows, sheet, log), log
    if name.endswith((".xlsx", ".xlsm")):
        try:
            import openpyxl
        except ImportError as e:  # pragma: no cover
            raise PermanentFetchError("Excel 読み込みには openpyxl が必要です（pip install openpyxl）") from e
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        recs = []
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            recs.extend(_rows_to_records(rows, ws.title, log))
        return recs, log
    raise PermanentFetchError("対応していない形式です（.xlsx / .csv）")


class InboxProvider(Provider):
    """inbox/<店舗ID>/ に置いた Excel/CSV を取り込む。取り込んだファイルは done/ へ移す。"""
    name = "inbox"

    def __init__(self, inbox_dir: str | Path):
        self.root = Path(inbox_dir)

    def store_dir(self, store: dict) -> Path:
        return self.root / str(store["id"])

    def pending_files(self, store: dict) -> list[Path]:
        d = self.store_dir(store)
        if not d.exists():
            return []
        return sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in (".xlsx", ".xlsm", ".csv"))

    def read_all(self, store: dict) -> list[tuple[Path, list[UnitRecord], list[str]]]:
        out = []
        for p in self.pending_files(store):
            recs, log = read_workbook(p.read_bytes(), p.name)
            out.append((p, recs, log))
        return out

    def mark_done(self, path: Path):
        done = path.parent / "done"
        done.mkdir(exist_ok=True)
        path.rename(done / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{path.name}")

    def fetch_day(self, store, business_date):  # 日付単位ではなくファイル単位で取り込むため未使用
        raise PermanentFetchError("InboxProvider はファイル単位で取り込みます（collector.import_inbox を使用）")


class FixtureProvider(Provider):
    """テスト・デモ用。fixtures/<store.source_url の末尾>/<YYYY-MM-DD>.json を「取得元」とみなす。

    JSON 形式: {"store_name": "...", "records": [{"unit_no":..,"model_name":..,"games":..,...}, ...]}
    ファイルが無い日は「未公開」として扱う（実サイトの公開前と同じ挙動の確認用）。
    fail_dates に入れた日は一時エラーを発生させる（リトライ・復旧のテスト用）。
    """
    name = "fixture"

    def __init__(self, root: str | Path, fail_dates: dict[str, int] | None = None):
        self.root = Path(root)
        self.fail_dates = dict(fail_dates or {})
        self.calls: list[str] = []

    def _dir(self, store):
        key = (store.get("source_url") or "").rstrip("/").split("/")[-1]
        if not key:
            raise PermanentFetchError("fixture 店舗の source_url が未設定です（例: fixture://demo_store）")
        return self.root / key

    def available_dates(self, store, start, end):
        d = self._dir(store)
        if not d.exists():
            return []
        out = []
        for p in d.glob("*.json"):
            try:
                x = date.fromisoformat(p.stem)
            except ValueError:
                continue
            if start <= x <= end:
                out.append(x)
        return sorted(out)

    def fetch_day(self, store, business_date):
        from .base import FetchError
        ds = business_date.isoformat()
        self.calls.append(ds)
        if self.fail_dates.get(ds, 0) > 0:
            self.fail_dates[ds] -= 1
            raise FetchError(f"テスト用の一時エラー: {ds}")
        p = self._dir(store) / f"{ds}.json"
        if not p.exists():
            raise NotPublishedYet(f"{ds} のデータはまだありません")
        doc = json.loads(p.read_text(encoding="utf-8"))
        recs = []
        for r in doc["records"]:
            recs.append(UnitRecord(
                business_date=ds, unit_no=parse_int(r["unit_no"]), model_name=r.get("model_name"),
                games=r.get("games"), big=r.get("big"), reg=r.get("reg"),
                big_rate=r.get("big_rate"), reg_rate=r.get("reg_rate"), combined_rate=r.get("combined_rate"),
                diff=r.get("diff"), payout_rate=r.get("payout_rate"), raw=dict(r)))
        return DayResult(ds, recs, source=self.name, source_url=f"{store.get('source_url')}/{ds}", store_name=doc.get("store_name"))
