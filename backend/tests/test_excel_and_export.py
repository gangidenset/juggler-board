"""既存アプリと同じ形式の Excel/CSV の取り込みと、既存アプリ用 JSON への書き出し。"""
import io

from openpyxl import Workbook

from jugglerboard.export import to_pwa_backup
from jugglerboard.providers.files import read_workbook
from jugglerboard.store import create_store, get_store, save_records


def sample_xlsx_bytes():
    """index.html の buildSampleXlsx() と同じ内容のサンプルExcel。"""
    wb = Workbook()
    ws = wb.active
    ws.title = "ミスタージャグラー"
    for r in [['日付', '台番', '差枚', 'G数', '出率', 'BB', 'RB', '合成', 'BB率', 'RB率'],
              ['2026/09/11', 354, 3395, 7585, '114.90%', 40, 25, '1/117', '1/190', '1/303'],
              ['2026/09/11', 355, -2373, 6132, '87.10%', 15, 15, '1/204', '1/409', '1/409'],
              ['2026/09/11', 356, -1000, 8606, '96.10%', 26, 29, '1/156', '1/331', '1/297'],
              ['2026/09/10', 354, -361, 6049, '98.00%', 22, 19, '1/148', '1/275', '1/318'],
              ['2026/09/10', 355, 93, 6622, '100.50%', 26, 22, '1/138', '1/255', '1/301'],
              ['', '平均', '', '', '', '', '', '', '', '']]:
        ws.append(r)
    ws2 = wb.create_sheet("マイジャグ")
    for r in [['日付', '台番', '差枚', 'G数', '出率', 'BB', 'RB', '合成', 'BB率', 'RB率'],
              ['2026/09/11', 357, 4210, 7920, '118.40%', 44, 29, '1/108', '1/180', '1/273'],
              ['2026/09/11', 358, -1580, 7100, '92.60%', 20, 17, '1/192', '1/355', '1/418'],
              ['2026/09/10', 357, 880, 6890, '104.30%', 27, 21, '1/144', '1/255', '1/328']]:
        ws2.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_read_existing_sample_format():
    recs, log = read_workbook(sample_xlsx_bytes(), "daily_data_sample.xlsx")
    assert len(recs) == 8 and not log
    r = recs[0]
    assert (r.business_date, r.unit_no, r.model_name, r.diff, r.games, r.big, r.reg) == ("2026-09-11", 354, "ミスタージャグラー", 3395, 7585, 40, 25)
    assert (r.payout_rate, r.combined_rate, r.big_rate, r.reg_rate) == (114.9, 117.0, 190.0, 303.0)


def test_excel_and_collected_data_share_one_format(app):
    sid = create_store(app.conn, "店", "manual")
    st = get_store(app.conn, sid)
    recs, _ = read_workbook(sample_xlsx_bytes(), "x.xlsx")
    res = save_records(app.conn, app.registry, st, recs, "excel", "file:x.xlsx")
    assert res.inserted == 8
    assert {r[0] for r in app.conn.execute("SELECT model_id FROM unit_days")} == {"mister_juggler", "my_juggler"}
    res = save_records(app.conn, app.registry, st, recs, "excel", "file:x.xlsx")
    assert res.unchanged == 8 and res.inserted == 0  # 同じExcelをもう一度読んでも重複しない


def test_csv_shift_jis():
    csv = "日付,台番,差枚,G数,BB,RB\n2026/09/11,354,3395,7585,40,25\n".encode("cp932")
    recs, _ = read_workbook(csv, "マイジャグラー.csv")
    assert recs[0].model_name == "マイジャグラー" and recs[0].games == 7585 and recs[0].diff == 3395


def test_missing_columns_are_null_not_zero(app):
    csv = "日付,台番,G数,BB,RB\n2026/09/11,354,7585,40,25\n".encode()
    recs, _ = read_workbook(csv, "マイジャグラー.csv")
    assert recs[0].diff is None and recs[0].payout_rate is None


def test_export_to_pwa_backup(app):
    sid = create_store(app.conn, "店", "manual")
    recs, _ = read_workbook(sample_xlsx_bytes(), "x.xlsx")
    recs[0].diff = None
    save_records(app.conn, app.registry, get_store(app.conn, sid), recs, "excel", None)
    doc = to_pwa_backup(app.conn, app.registry, sid)
    assert doc["_type"] == "juggler_app_backup" and "config" not in doc
    assert len(doc["data"]) == 7 and doc["_source"]["skipped"]["missing_values"] == 1
    d = doc["data"][0]
    assert set(d) == {"date", "machineType", "machine", "diff", "games", "big", "reg"}
    assert all(isinstance(d[k], int) for k in ("machine", "diff", "games", "big", "reg"))
    my = next(m for m in doc["machines"] if m["id"] == "my_juggler")
    assert my["table"]["6"]["reg"] == 229.1
