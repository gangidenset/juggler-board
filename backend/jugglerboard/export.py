"""既存アプリ（PWA）との連携。

蓄積した台データを、既存アプリの「JSONバックアップから復元」で読み込める形式
（_type: 'juggler_app_backup'）で書き出す。既存アプリの記録形式:
  {date, machineType(機種ID), machine(台番), diff, games, big, reg}
既存アプリはこれらが全て数値である前提なので、BIG/REG/G数/差枚のどれかが NULL の台・
機種マスタ未登録の台は書き出さず、件数を報告する（NULL を 0 で埋めることはしない）。
"""
from __future__ import annotations

from datetime import datetime


def to_pwa_backup(conn, registry, store_id: int, start: str | None = None, end: str | None = None) -> dict:
    q = "SELECT * FROM unit_days WHERE store_id=? AND is_juggler=1"
    a: list = [store_id]
    if start:
        q += " AND business_date>=?"
        a.append(start)
    if end:
        q += " AND business_date<=?"
        a.append(end)
    data, skipped = [], {"no_model": 0, "missing_values": 0}
    used_models = set()
    for r in conn.execute(q + " ORDER BY business_date, unit_no", a):
        if not r["model_id"] or registry.get(r["model_id"]) is None:
            skipped["no_model"] += 1
            continue
        if any(r[k] is None for k in ("games", "big", "reg", "diff")):
            skipped["missing_values"] += 1
            continue
        used_models.add(r["model_id"])
        data.append({"date": r["business_date"], "machineType": r["model_id"], "machine": r["unit_no"],
                     "diff": r["diff"], "games": r["games"], "big": r["big"], "reg": r["reg"]})
    store = conn.execute("SELECT name FROM stores WHERE id=?", (store_id,)).fetchone()
    machines = []
    for m in registry.models.values():
        if m.has_valid_spec():
            machines.append({"id": m.id, "name": m.name, "aliases": m.aliases,
                             "table": {str(s): {"big": m.spec[s]["big"], "reg": m.spec[s]["reg"],
                                                "payout": m.spec[s].get("payout")} for s in range(1, 7)}})
    return {
        "_type": "juggler_app_backup", "_version": 1, "exportedAt": datetime.now().isoformat(),
        "_source": {"from": "jugglerboard-backend", "store_id": store_id, "store_name": store["name"] if store else None,
                    "skipped": skipped},
        # config は入れない（既存アプリで「キャンセル（マージ）」を選べばデータだけ追加される）
        "machines": machines,
        "data": data,
    }
