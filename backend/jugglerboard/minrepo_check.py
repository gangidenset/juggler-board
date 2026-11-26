"""みんレポの営業日ページを1ページだけ取得して、読み取り結果を確認する（GitHub Actions の手動実行用）。

- robots.txt を確認し、禁止されていれば取得しない
- 取得するのは指定した1ページだけ（＋ robots.txt）
- 403/429・CAPTCHA を検知したら回避せずに終了
- ページ本文（page.html）・読み取り結果（records.json）・確認用の表（summary.md）を出力する
"""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from .estimator import estimate
from .models import default_registry
from .providers.base import FetchError
from .providers.http import PoliteFetcher
from .providers.minrepo import ALLOWED_HOSTS, parse_day_page

DEFAULT_UA = "juggler-board-check/0.1"


def _r(v):
    return "-" if v is None else str(v)


def minrepo_check(url: str, business_date: str, out_dir: str | Path, user_agent: str = DEFAULT_UA,
                  fetcher: PoliteFetcher | None = None) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"# みんレポ取得テスト {business_date}", "", f"- URL: {url}"]
    host = urlsplit(url).hostname
    if host not in ALLOWED_HOSTS:
        lines.append(f"- **中止**: みんレポ以外のURLです（{host}）")
        (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"ok": False, "error": "not minrepo"}
    fetcher = fetcher or PoliteFetcher(user_agent or DEFAULT_UA, interval_sec=10)
    try:
        html = fetcher.get(url)
    except FetchError as e:
        lines.append(f"- **取得できませんでした**: {e}")
        (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"ok": False, "error": str(e)}
    (out / "page.html").write_text(html, encoding="utf-8")
    records, info = parse_day_page(html, business_date)
    reg = default_registry()
    rows, non_j = [], 0
    for r in records:
        m = reg.match(r.model_name)
        if not m.is_juggler:
            non_j += 1
            continue
        est = estimate(m.model, r.games, r.big, r.reg, min_games=3000) if m.model else None
        rows.append({**r.to_dict(), "model_id": m.model_id, "match": m.method,
                     "p_high": round(est.p_high, 3) if est else None, "best": est.best if est else None})
    (out / "records.json").write_text(json.dumps({"info": info, "juggler": rows, "all": [r.to_dict() for r in records]},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    lines += [f"- ページタイトル: {info.get('title') or '-'}",
              f"- 台データの表: {info['tables_used']}個（ページ内の表 {info['tables_total']}個）",
              f"- 読み取った台: {len(records)}台（ジャグラー {len(rows)}台 / それ以外 {non_j}台）",
              f"- 機種マスタ未登録のジャグラー: {sum(1 for x in rows if x['model_id'] is None)}台", ""]
    if info["headers"]:
        lines += ["読み取った表の見出し: " + " / ".join("｜".join(h) for h in info["headers"][:5]), ""]
    if not records:
        lines.append("**台データを読み取れませんでした。** page.html（成果物）を確認し、読み取り部分の調整が必要です。")
    else:
        lines += ["公開ページの表示と、台番・機種・G数・BB・RB・差枚が一致するか確認してください。", "",
                  "| 台番 | 機種（ページの表記） | 判定 | G数 | BB | RB | 差枚 | 設定4以上 |",
                  "|---:|---|---|---:|---:|---:|---:|---:|"]
        for x in rows[:300]:
            match = {"exact": "一致", "partial": "部分一致", "keyword": "未登録"}.get(x["match"], x["match"])
            ph = f"{x['p_high'] * 100:.1f}%" if x["p_high"] is not None else "-"
            lines.append(f"| {x['unit_no']} | {x['model_name'] or '-'} | {match} | {_r(x['games'])} | {_r(x['big'])} | "
                         f"{_r(x['reg'])} | {_r(x['diff'])} | {ph} |")
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"ok": bool(records), "records": len(records), "juggler": len(rows)}
