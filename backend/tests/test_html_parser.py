"""汎用HTML表パーサのテスト。HTMLはテスト用に作ったもの（みんレポの実ページではない）。"""
from jugglerboard.providers.base import parse_rate_denom, parse_int
from jugglerboard.providers.html_table import parse_unit_tables

HTML = """<html><head><title>テスト店 2026/10/01</title></head><body>
<h3>マイジャグラーV</h3>
<table><tr><th>台番</th><th>G数</th><th>差枚</th><th>BB</th><th>RB</th><th>合成</th><th>BB率</th><th>RB率</th></tr>
<tr><td>101</td><td>7,585</td><td>+3,395</td><td>40</td><td>25</td><td>1/116.7</td><td>1/189.6</td><td>1/303.4</td></tr>
<tr><td>102</td><td>6,132</td><td>-2,373</td><td>15</td><td>15</td><td>1/204.4</td><td>1/408.8</td><td>1/408.8</td></tr>
<tr><td>平均</td><td>6,858</td><td>511</td><td>27</td><td>20</td><td></td><td></td><td></td></tr>
</table>
<h3>アイムジャグラーEX</h3>
<table><tr><th>台番号</th><th>総回転数</th><th>BIG</th><th>REG</th><th>差枚数</th></tr>
<tr><td>201</td><td>5000</td><td>20</td><td>14</td><td>-</td></tr></table>
<table><tr><th>お知らせ</th></tr><tr><td>本日は通常営業</td></tr></table>
</body></html>"""


def test_parse_tables_with_heading_model_names():
    recs, info = parse_unit_tables(HTML, "2026-10-01")
    assert info["tables_used"] == 2 and info["title"].startswith("テスト店")
    assert [r.unit_no for r in recs] == [101, 102, 201]  # 平均行は除外
    r = recs[0]
    assert (r.model_name, r.games, r.diff, r.big, r.reg) == ("マイジャグラーV", 7585, 3395, 40, 25)
    assert (r.combined_rate, r.big_rate, r.reg_rate) == (116.7, 189.6, 303.4)
    assert recs[1].diff == -2373
    assert recs[2].model_name == "アイムジャグラーEX"
    assert recs[2].diff is None  # 取得元が「-」→ 推測で埋めず NULL
    assert recs[2].big_rate is None


def test_value_parsers():
    assert parse_rate_denom("1/245.3") == 245.3
    assert parse_rate_denom("245") == 245.0
    assert parse_rate_denom("-") is None
    assert parse_int("▲1,200枚") == -1200
    assert parse_int("１２３４Ｇ") == 1234
    assert parse_int("") is None
