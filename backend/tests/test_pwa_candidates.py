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
