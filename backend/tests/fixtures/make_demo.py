"""テスト・デモ用の疑似データを作る（実在店舗・実データではない）。

設定は乱数で割り当て、BIG/REG は機種スペックのポアソン乱数で作る。
「台番 1001〜1006 は毎週土曜に設定6」のように、分析機能で傾向が見えるかを確認するための仕掛けを入れている。
"""
import json
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from jugglerboard.models import default_registry  # noqa: E402

UNITS = ([(n, "マイジャグラーV") for n in range(1001, 1013)]
         + [(n, "アイムジャグラーEX") for n in range(1013, 1021)]
         + [(n, "ファンキージャグラー2") for n in range(1021, 1025)]
         + [(n, "ミスタージャグラー") for n in range(1025, 1029)]
         + [(n, "ウルトラミラクルジャグラー") for n in range(1029, 1031)]
         + [(n, "未登録ジャグラーテスト機") for n in range(1031, 1033)]   # ジャグラーだがマスタ未登録
         + [(n, "テスト用ARTタイプ機") for n in range(2001, 2005)])       # ジャグラー以外


def pois(rng, lam):
    return max(0, int(round(rng.gauss(lam, math.sqrt(lam))))) if lam > 50 else _knuth(rng, lam)


def _knuth(rng, lam):
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


def main(out_dir, start=date(2026, 9, 1), days=60, seed=20260901):
    reg = default_registry()
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    truth = {}
    for i in range(days):
        d = start + timedelta(days=i)
        recs = []
        for unit, name in UNITS:
            m = reg.match(name).model
            if d.weekday() == 5 and 1001 <= unit <= 1006:
                s = 6
            else:
                s = rng.choices([1, 2, 3, 4, 5, 6], weights=[60, 18, 8, 6, 4, 4])[0]
            games = int(rng.uniform(1500, 8500))
            if m is not None:
                big = pois(rng, games / m.spec[s]["big"])
                rg = pois(rng, games / m.spec[s]["reg"])
            else:
                big = pois(rng, games / 260)
                rg = pois(rng, games / 330)
            pay = (m.spec[s]["payout"] if m is not None and m.spec[s]["payout"] else 100.0)
            diff = int(games * 3 * (pay - 100) / 100 + rng.gauss(0, 700))
            r = {"unit_no": unit, "model_name": name, "games": games, "big": big, "reg": rg, "diff": diff,
                 "big_rate": round(games / big, 1) if big else None, "reg_rate": round(games / rg, 1) if rg else None}
            if unit == 1030:
                r["diff"] = None  # 差枚が取得元に無いケース
            recs.append(r)
            truth[f"{d.isoformat()}_{unit}"] = s
        (out / f"{d.isoformat()}.json").write_text(
            json.dumps({"store_name": "デモ店舗（疑似データ）", "records": recs}, ensure_ascii=False), encoding="utf-8")
    (out.parent / "demo_store_truth.json").write_text(json.dumps(truth), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "demo_store")
