"""公開用アプリ（index.html）の翌日候補まわりのテスト。

index.html のスクリプトを Node で起動し、架空のデータで関数を実行する（実店舗のデータは使わない）。
"""
import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

INDEX = Path(__file__).resolve().parents[2] / "01_公開用_スマホ" / "index.html"
HARNESS = Path(__file__).with_name("pwa_harness.js")
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node が必要")


@pytest.fixture
def pwa(tmp_path):
    def run(script, data=None, machines=None, config=None, storage_full=False):
        storage = {}
        if data is not None:
            storage["juggler_data_v2"] = data
        if machines is not None:
            storage["juggler_machines_v2"] = machines
        if config is not None:
            storage["juggler_config_v2"] = config
        f = tmp_path / "scenario.json"
        f.write_text(json.dumps({"storage": storage, "script": script, "storageFull": storage_full}), encoding="utf-8")
        p = subprocess.run(["node", str(HARNESS), str(INDEX), str(f)], capture_output=True, text=True, encoding="utf-8")
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)
    return run


def row(date, machine, diff, mtype="my_juggler", games=7000, big=26, reg=20):
    return {"date": date, "machineType": mtype, "machine": machine, "diff": diff, "games": games, "big": big, "reg": reg}


# ---- 機種名の一致と、保存済み機種設定の移行 ----

MATCH = "(matchMachineBySheet('ネオアイムジャグラー') || {}).id"


@pytest.fixture
def old_machines(pwa):
    """別名「ネオアイムジャグラー」がなかった頃に保存された機種設定。"""
    ms = pwa("DEFAULT_MACHINES")
    aim = next(m for m in ms if m["id"] == "aim_juggler")
    aim["aliases"] = [a for a in aim["aliases"] if a != "ネオアイムジャグラー"]
    return ms


def test_neo_aim_matches_by_default(pwa):
    assert pwa(MATCH) == "aim_juggler"


def test_saved_machines_get_alias(pwa, old_machines):
    got = pwa(f"({{id: {MATCH}, saved: saved('juggler_machines_v2')}})", machines=old_machines)
    assert got["id"] == "aim_juggler"
    aim = next(m for m in got["saved"] if m["id"] == "aim_juggler")
    assert aim["aliases"].count("ネオアイムジャグラー") == 1


@pytest.mark.parametrize("field", ["name", "aliases"])
def test_alias_registered_to_other_machine_is_kept(pwa, old_machines, field):
    mine = copy.deepcopy(old_machines[0])
    mine.update(id="machine_1", name="自分の機種", aliases=[])
    mine[field] = "ネオアイムジャグラー" if field == "name" else ["ネオアイムジャグラー"]
    before = old_machines + [mine]
    got = pwa(f"({{id: {MATCH}, machines: MACHINES}})", machines=before)
    assert got == {"id": "machine_1", "machines": before}


def test_startup_survives_full_storage(pwa, old_machines):
    assert pwa(MATCH, machines=old_machines, storage_full=True) == "aim_juggler"


def test_restoring_old_backup_migrates_machines(pwa, old_machines):
    backup = {"_type": "juggler_app_backup", "machines": old_machines, "data": []}
    got = pwa(f"importJsonBackupFile({{text: {json.dumps(json.dumps(backup))}}});"
              f"({{id: {MATCH}, saved: saved('juggler_machines_v2')}})")
    assert got["id"] == "aim_juggler"
    assert "ネオアイムジャグラー" in next(m for m in got["saved"] if m["id"] == "aim_juggler")["aliases"]


# ---- 前日の差枚が低い候補 ----

TARGET = "2026-03-10"
PREV = "2026-03-09"


def prev_day(target=TARGET, setup=""):
    return (f"{setup}; (() => {{ const p = computeCandidateAnalysis('{target}').prevDay;"
            "return {...p, ranked: p.ranked.map(g => [g.machine, g.diff]), candidates: p.candidates.map(g => g.machine),"
            " notices: prevDayNotices(p)}; })()")


def test_prev_day_order_and_exclusion(pwa):
    data = [row(PREV, 5, -500), row(PREV, 12, -1500), row(PREV, 9, -1500, "aim_juggler"), row(PREV, 2, 0),
            row(PREV, 1, 800), row(PREV, 7, -100), row("2026-03-08", 3, -9000)]
    got = pwa(prev_day(), data=data)
    assert got["ranked"] == [[9, -1500], [12, -1500], [5, -500], [7, -100]]
    assert got["candidates"] == [9, 12, 5]
    assert (got["status"], got["notices"]) == ("ok", [])


def test_missing_prev_day_is_not_substituted(pwa):
    got = pwa(prev_day(), data=[row("2026-03-08", 1, -3000), row(TARGET, 1, -3000)])
    assert (got["status"], got["ranked"], got["candidates"]) == ("noData", [], [])
    assert got["notices"] == [f"前日（{PREV}）のデータが未登録です。取り込むと候補を表示します"]


def test_no_minus_machine(pwa):
    got = pwa(prev_day(), data=[row(PREV, 1, 0), row(PREV, 2, 10)])
    assert (got["status"], got["candidates"], got["notices"]) == ("noMinus", [], ["前日マイナスの台がありません"])


@pytest.mark.parametrize("count,max_date,warned", [
    (7, "2026-02-08", True),    # 前日を含む30日間の初日
    (8, "2026-02-08", False),   # ちょうど80%は警告しない
    (7, "2026-02-07", False),   # 31日前は見ない
    (7, TARGET, False),         # 対象日以降は見ない
])
def test_partial_prev_day_warning(pwa, count, max_date, warned):
    data = [row(PREV, i, -100 - i) for i in range(count)] + [row(max_date, i, 0) for i in range(10)]
    got = pwa(prev_day(), data=data)
    assert got["notices"] == ([f"前日データは {count}台／10台分です"] if warned else [])
    assert len(got["candidates"]) == 3


def test_target_day_and_future_do_not_change_candidates(pwa):
    past = [row(f"2026-03-{d:02d}", m, (m * 37 + d * 101) % 900 - 600) for d in range(1, 10) for m in range(1, 41)]
    future = [row(f"2026-03-{d}", m, -5000 + m, big=40, reg=40) for d in range(10, 13) for m in range(1, 61)]
    script = f"computeCandidateAnalysis('{TARGET}').prevDay"
    base = pwa(script, data=past)
    assert len(base["candidates"]) == 3
    assert pwa(script, data=past + future) == base


def test_min_games_filter_is_not_applied(pwa):
    data = [row(PREV, 1, -300), row(PREV, 2, -200)]
    setup = "document.getElementById('minGamesFilter').value = '10000'"
    got = pwa(f"{setup}; const a = computeCandidateAnalysis('{TARGET}');"
              "({prev: a.prevDay.candidates.map(g => g.machine), week: a.weekAgg.length,"
              " html: renderCandidateSectionsHtml(a), breakdown: renderMachineBreakdownHtml(a)})", data=data)
    assert (got["prev"], got["week"]) == ([1, 2], 0)
    assert "台1<" in got["html"] and "台1<" in got["breakdown"]


def test_main_candidates_are_rendered_first(pwa):
    data = [row(PREV, 1, -300), row(TARGET, 1, 1234)]
    html = pwa(f"renderCandidateSectionsHtml(computeCandidateAnalysis('{TARGET}'))", data=data)
    heads = re.findall(r"<h3>(.*?)　", html)
    assert heads == ["前日の差枚が低い候補", "参考: 高設定が使われている可能性が高い候補", "差枚数が低い候補"]
    first = html.split("<h3>")[1]
    for text in ("マイジャグラー", "-300", "G数7000", "BB26", "RB20", "設定4以上", "+1234"):
        assert text in first
