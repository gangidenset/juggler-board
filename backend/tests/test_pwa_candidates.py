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
              "({prev: a.prevDay.candidates.map(g => g.machine), week: a.lowDiffWindows.w1.agg.length,"
              " html: renderCandidateSectionsHtml(a), breakdown: renderMachineBreakdownHtml(a)})", data=data)
    assert (got["prev"], got["week"]) == ([1, 2], 0)
    assert "台1<" in got["html"] and "台1<" in got["breakdown"]


def test_main_candidates_are_rendered_first(pwa):
    data = [row(PREV, 1, -300), row(TARGET, 1, 1234)]
    html = pwa(f"renderCandidateSectionsHtml(computeCandidateAnalysis('{TARGET}'))", data=data)
    heads = re.findall(r"<h3>(.*?)　", html)
    assert heads == ["前日の差枚が低い候補", "参考: 差枚数が低い候補"]
    first = html.split("<h3>")[1]
    for text in ("マイジャグラー", "-300", "G数7000", "BB26", "RB20", "設定4以上", "+1234"):
        assert text in first


# ---- 検証画面・答え合わせ・AI相談用テキスト ----

WALK = """(async () => {
  document.getElementById('wfStart').value = '%s'; document.getElementById('wfEnd').value = '%s';
  let ctx; const orig = renderWalkForwardHtml; renderWalkForwardHtml = c => { ctx = c; return orig(c); };
  runWalkForward();
  const out = document.getElementById('wfResult');
  while(!ctx && !out.innerHTML.includes('エラー')) await new Promise(r => setTimeout(r, 5));
  if(!ctx) throw new Error(out.innerHTML);
  const st = k => ({days: ctx[k].days, picks: ctx[k].picks, sum: ctx[k].sumDiff, plus: ctx[k].plus, excess: ctx[k].excess});
  return {prev: st('prev'), low: st('low'), all: st('all'), noPrev: ctx.noPrev, html: out.innerHTML,
    perDay: ctx.perDay.map(d => [d.date, d.pv.map(p => p.m)]),
    lowPicks: ctx.perDay.map(d => d.lo.map(p => p.m))};
})()"""


def test_walk_forward_counts_prev_day_independently(pwa):
    data = [row("2026-03-01", 1, -100), row("2026-03-01", 2, -200),
            row("2026-03-02", 1, 900), row("2026-03-02", 2, -300),
            row("2026-03-04", 1, 50), row("2026-03-04", 2, 60)]
    # 最低G数で「差枚が低い」候補が全滅しても、前日候補は集計される
    got = pwa("document.getElementById('minGamesFilter').value = '9999999';" + WALK % ("2026-03-01", "2026-03-04"), data=data)
    assert got["perDay"] == [["2026-03-01", []], ["2026-03-02", [2, 1]], ["2026-03-04", []]]
    assert got["prev"] == {"days": 1, "picks": 2, "sum": 600, "plus": 1, "excess": [0]}
    assert (got["low"]["days"], got["all"]["days"], got["noPrev"]) == (0, 3, 2)
    assert "前日差枚が低い 上位3台" in got["html"]


def test_actual_summary_and_ai_text_include_prev_day(pwa):
    data = [row(PREV, 1, -300), row(PREV, 2, -700), row(TARGET, 1, 1000), row(TARGET, 2, -400)]
    got = pwa(f"const a = computeCandidateAnalysis('{TARGET}'); [renderActualSummaryHtml(a), buildAiConsultText(a)]", data=data)
    first = got[0].split("<tbody>")[1].split("</tr>")[0]
    assert "前日差枚が低い 上位3台" in first and "2/2台" in first and "+600" in first
    text = got[1]
    assert "【1】メイン: 前日の差枚が低い候補" in text and "1位: マイジャグラー 台2（前日差枚-700" in text
    assert "【2】参考" in text


SECTIONS = r"^【(\d)】"


def test_ai_text_follows_current_method(pwa):
    # 台1: 推定設定は高いが差枚はプラス。台2・台3: 差枚マイナス。一覧は推定設定ではなく差枚の低い順
    data = [row(PREV, 1, 3000, big=35, reg=35), row(PREV, 2, -700, reg=10), row(PREV, 3, -200),
            row(PREV, 1, -50, "aim_juggler")]
    text = pwa(f"buildAiConsultText(computeCandidateAnalysis('{TARGET}'))", data=data)
    assert re.findall(SECTIONS, text, re.M) == ["1", "2", "3", "4", "5"]
    week = text.split("\n【4】")[1].split("\n【5】")[0]
    assert re.findall(r"^(\S+) / 台(\d+) / (\S+) /", week, re.M) == [
        ("マイジャグラー", "2", "-700"), ("マイジャグラー", "3", "-200"),
        ("アイムジャグラー", "1", "-50"), ("マイジャグラー", "1", "+3000")]
    by_type = text.split("\n【3】")[1].split("\n【4】")[0]
    assert "前日の差枚が低い: 台2(-700)、台3(-200)\n" in by_type and "前日の差枚が低い: 台1(-50)\n" in by_type


def test_ai_text_without_prev_day(pwa):
    text = pwa(f"buildAiConsultText(computeCandidateAnalysis('{TARGET}'))", data=[row("2026-03-01", 1, -100)])
    assert "メイン候補は出せません" in text


def test_ai_text_hides_actual_unless_checked(pwa):
    data = [row(PREV, 1, -300), row(TARGET, 1, 8765)]
    got = pwa("const v = () => document.getElementById('aiPromptText').value;"
              "const box = document.getElementById('aiIncludeActual');"
              f"openAiPromptForDate('{TARGET}'); const off = v(); box.checked = true; refreshAiPromptText(); const on = v();"
              f"openAiPromptForDate('{TARGET}'); ({{off, on, again: v(), hidden: document.getElementById('aiActualRow').hidden}})", data=data)
    assert "8765" not in got["off"] and "【6】" not in got["off"] and "狙い台（最大3台" in got["off"]
    assert "+8765" in got["on"] and re.findall(SECTIONS, got["on"], re.M)[-1] == "6"
    assert got["again"] == got["off"] and got["hidden"] is False


# ---- 狙い目の日・事前確率の既定値 ----

def test_hot_day_label(pwa):
    label = "狙い目の日（5・7・8のつく日）"
    days = ["2026-03-05", "2026-03-17", "2026-03-28", "2026-03-10", "2026-03-31"]
    assert pwa(f"{json.dumps(days)}.map(hotDayLabel)") == [label, label, label, "", ""]
    shown = pwa("['2026-03-15', '2026-03-16'].map(d => { document.getElementById('verifyDate').value = d;"
                " renderVerifyTab(); return document.getElementById('tabVerify').innerHTML; })", data=[row(PREV, 1, -1)])
    assert label in shown[0] and label not in shown[1]


@pytest.mark.parametrize("saved,expected", [(None, "auto"), ({}, "auto"), ({"priorMode": "auto"}, "auto"),
                                            ({"priorMode": "manual"}, "manual")])
def test_prior_mode_default(pwa, saved, expected):
    config = None if saved is None else {"hall": "テスト店", "hallId": "TEST", "targets": [1], **saved}
    assert pwa("priorMode()", config=config) == expected


def test_actual_summary_without_prev_day_candidates(pwa):
    html = pwa(f"renderActualSummaryHtml(computeCandidateAnalysis('{TARGET}'))", data=[row(TARGET, 1, 1000)])
    assert "候補なし" in html.split("<tbody>")[1].split("</tr>")[0]


def test_walk_forward_low_diff_matches_screen(pwa):
    data = [row(f"2026-03-{d:02d}", m, (m * 37 + d * 101) % 900 - 450) for d in range(1, 13) for m in range(1, 21)]
    got = pwa("(async () => { const wf = await " + WALK % ("2026-03-09", "2026-03-12") + ";"
              "const pick = f => wf.perDay.map(([d]) => f(computeCandidateAnalysis(d)).map(g => g.machine));"
              "return {wf, prev: pick(a => a.prevDay.candidates), low: pick(a => a.lowDiffWindows.w1.lowCandidates)}; })()",
              data=data)
    assert [m for _, m in got["wf"]["perDay"]] == got["prev"]
    assert got["wf"]["lowPicks"] == got["low"]


# ---- 重い計算は必要になるまで行わない ----

def test_conditional_dist_is_computed_only_when_opened(pwa):
    data = [row(f"2026-03-{d:02d}", m, m * 10 - 95) for d in range(1, 10) for m in range(1, 21)]
    got = pwa("let n = 0; const orig = computeTrendAnalysis; computeTrendAnalysis = d => { n++; return orig(d); };"
              f"document.getElementById('verifyDate').value = '{TARGET}'; renderVerifyTab();"
              "const before = n; const body = {innerHTML: ''};"
              f"toggleConditionalDist({{open: true, lastElementChild: body}}, '{TARGET}');"
              "renderVerifyTab(); ({before, after: n, body: body.innerHTML,"
              " kept: document.getElementById('tabVerify').innerHTML.includes('台番号末尾')})", data=data)
    assert (got["before"], got["after"], got["kept"]) == (0, 1, True)
    assert "日付末尾" in got["body"]


def test_settings_save_keeps_working(pwa):
    # 廃止した設定（配合比・順位指標）が保存されていても、開いて保存できる
    config = {"hall": "テスト店", "hallId": "TEST", "targets": [1], "scoreWeights": {"week": 1}, "rankMetric": "high4", "tailHalfLife": 60}
    got = pwa("openSettings(); saveSettings(); [saved('juggler_config_v2').tailHalfLife, priorMode()]", config=config)
    assert got == [60, "auto"]


# ---- 機種ごとの候補の「当日差枚」 ----

def breakdown_tables(html):
    """機種ごとの表を [(見出し, [行のセル, ...]), ...] にする。セルは (class, 文字)。"""
    out = []
    for table in re.findall(r"<table.*?</table>", html, re.S):
        heads = re.findall(r"<th>(.*?)</th>", table)
        body = table.split("<tbody>")[1]
        rows = [[(a, t) for a, t in re.findall(r"<td([^>]*)>(.*?)</td>", tr, re.S)] for tr in re.findall(r"<tr>(.*?)</tr>", body, re.S)]
        out.append((heads, rows))
    return out


BREAKDOWN = f"renderMachineBreakdownHtml(computeCandidateAnalysis('{TARGET}'))"
FAINT = ' style="color:var(--text-faint);"'


def test_breakdown_shows_actual_diff(pwa):
    # 2機種に同じ台番 1〜3 を置き、当日の実績を機種ごとに変える（アイムの台3は実績なし）
    prev = [row(PREV, m, -100 * (4 - m), t) for t in ("my_juggler", "aim_juggler") for m in (1, 2, 3)]
    actual = [row(TARGET, 1, 1234), row(TARGET, 2, -567), row(TARGET, 3, 0),
              row(TARGET, 1, -89, "aim_juggler"), row(TARGET, 2, 4321, "aim_juggler")]
    tables = breakdown_tables(pwa(BREAKDOWN, data=prev + actual))
    my = [(' class="pos"', "+1234"), (' class="neg"', "-567"), ("", "0")]
    aim = [(' class="neg"', "-89"), (' class="pos"', "+4321"), (FAINT, "-")]
    assert len(tables) == 4  # 機種ごとに「前日の差枚が低い」「差枚数が低い」の2つ
    for (heads, rows), expected, base in zip(tables, (my, my, aim, aim), ("前日差枚", "差枚合計") * 2):
        assert heads.index("当日差枚") == heads.index(base) + 1
        assert [r[1][1] for r in rows] == ["台1", "台2", "台3"]
        assert [r[heads.index("当日差枚")] for r in rows] == expected
        assert all(len(r) == len(heads) for r in rows)


def test_breakdown_without_actuals_keeps_column_and_order(pwa):
    past = [row(f"2026-03-{d:02d}", m, (m * 37 + d * 101) % 900 - 600, t)
            for d in range(1, 10) for m in range(1, 11) for t in ("my_juggler", "aim_juggler")]
    actual = [row(TARGET, m, 5000 - m * 900, t) for m in range(1, 11) for t in ("my_juggler", "aim_juggler")]
    without, with_actual = (breakdown_tables(pwa(BREAKDOWN, data=d)) for d in (past, past + actual))
    assert len(without) == 4
    for (heads, rows), (heads2, rows2) in zip(without, with_actual):
        col = heads.index("当日差枚")
        assert heads == heads2 and len(rows) == 3
        assert [r[col] for r in rows] == [(FAINT, "-")] * 3
        assert all(r[col][1] != "-" for r in rows2)
        drop = lambda rs: [r[:col] + r[col + 1:] for r in rs]
        assert drop(rows) == drop(rows2)


def test_breakdown_empty_rows_span_all_columns(pwa):
    # 前日データなし（1つ目の表が空）と、最低G数で全台除外（2つ目の表が空）
    no_prev = breakdown_tables(pwa(BREAKDOWN, data=[row("2026-03-08", 1, -100)]))[0]
    no_low = breakdown_tables(pwa("document.getElementById('minGamesFilter').value = '10000';" + BREAKDOWN, data=[row(PREV, 1, -100)]))[1]
    for heads, rows in (no_prev, no_low):
        assert len(rows) == 1 and f'colspan="{len(heads)}"' in rows[0][0][0]
