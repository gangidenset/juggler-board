"""汎用 HTML 表パーサ（標準ライブラリの html.parser のみ使用）。

ページ内の <table> のうち「台番」と「G数/BB/RB」などの見出しを持つ表を台データとして読む。
表の直前の見出し（h1〜h4 / caption）に機種名が書かれている形式（機種ごとに表が分かれている）にも対応する。

※ みんレポの実ページ構造は、このリポジトリの作業環境からは確認できていない。
  ここは見出し名ベースの汎用実装で、実ページに合わせた調整は利用許可・構造確認の後に行う。
"""
from __future__ import annotations

from html.parser import HTMLParser

from .base import UnitRecord
from .columns import map_headers, row_to_record


class _TableCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[dict] = []
        self._stack: list[dict] = []
        self._cell: list[str] | None = None
        self._row: list[str] | None = None
        self._heading: list[str] | None = None
        self.last_heading: str | None = None
        self.title: str | None = None
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._stack.append({"rows": [], "context": self.last_heading, "caption": None})
        elif tag == "tr" and self._stack:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in ("h1", "h2", "h3", "h4", "caption"):
            self._heading = []
        elif tag == "title":
            self._in_title = True
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._stack:
            if self._row:
                self._stack[-1]["rows"].append(self._row)
            self._row = None
        elif tag == "table" and self._stack:
            self.tables.append(self._stack.pop())
        elif tag in ("h1", "h2", "h3", "h4", "caption") and self._heading is not None:
            text = " ".join("".join(self._heading).split())
            if tag == "caption" and self._stack:
                self._stack[-1]["caption"] = text
            else:
                self.last_heading = text
            self._heading = None
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        if self._heading is not None:
            self._heading.append(data)
        if self._in_title:
            self.title = (self.title or "") + data


REQUIRED_ANY = {"games", "big", "reg", "diff"}


def parse_unit_tables(html: str, business_date: str, model_hint: str | None = None) -> tuple[list[UnitRecord], dict]:
    """HTML から台データを抜き出す。戻り値: (records, info)。info には読んだ表の数・見出しなどを入れる。"""
    p = _TableCollector()
    p.feed(html)
    p.close()
    records: list[UnitRecord] = []
    info = {"title": (p.title or "").strip() or None, "tables_total": len(p.tables), "tables_used": 0, "headers": []}
    seen_units = set()
    for t in p.tables:
        rows = t["rows"]
        if len(rows) < 2:
            continue
        colmap = map_headers(rows[0])
        fields = set(colmap.values())
        if "unit_no" not in fields or not (fields & REQUIRED_ANY):
            continue
        info["tables_used"] += 1
        info["headers"].append(rows[0])
        table_model = t.get("caption") or t.get("context") or model_hint
        for r in rows[1:]:
            values = {f: (r[i] if i < len(r) else None) for i, f in colmap.items()}
            raw = {rows[0][i]: (r[i] if i < len(r) else None) for i in range(len(rows[0]))}
            rec = row_to_record(values, business_date, raw, default_model=table_model)
            if rec is None:
                continue
            if rec.unit_no in seen_units:  # 同じページに同じ台が2回出る（まとめ表と機種別表など）場合は最初を採用
                continue
            seen_units.add(rec.unit_no)
            records.append(rec)
    return records, info
