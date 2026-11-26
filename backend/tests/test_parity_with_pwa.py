"""既存アプリ（index.html）の estimateSetting / emFit と、バックエンドの計算が一致することを確認する。

index.html から関数のソースをそのまま切り出して Node で実行する（既存コードは変更しない）。
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from jugglerboard.estimator import DEFAULT_PRIOR, em_setting_mix, estimate
from jugglerboard.models import default_registry

INDEX = Path(__file__).resolve().parents[2] / "01_公開用_スマホ" / "index.html"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node が必要")


def _extract(src, name):
    m = re.search(r"\n(function " + name + r"\(.*?\n\})", src, re.S)
    assert m, name
    return m.group(1)


def _js_block(src, start_pat):
    i = src.index(start_pat)
    depth, j = 0, src.index("[", i)
    for k in range(j, len(src)):
        if src[k] == "[":
            depth += 1
        elif src[k] == "]":
            depth -= 1
            if depth == 0:
                return src[i:k + 1] + ";"


CASES = [(8000, 35, 30), (3000, 10, 6), (6500, 25, 25), (12000, 50, 28), (1500, 3, 9), (7000, 31, 17)]


def test_estimate_setting_matches_pwa(tmp_path):
    src = INDEX.read_text(encoding="utf-8")
    js = "\n".join([
        _js_block(src, "const DEFAULT_MACHINES = "),
        "const DEFAULT_PRIOR = {1:0.65, 2:0.15, 3:0.05, 4:0.05, 5:0.05, 6:0.05};",
        "const MACHINES = DEFAULT_MACHINES;",
        "function machineById(id){ return MACHINES.find(m => m.id === id); }",
        "function priorFor(){ return DEFAULT_PRIOR; }",
        "const _logFactCache = [0, 0];",
        _extract(src, "logFactorial"), _extract(src, "logPoisson"), _extract(src, "estimateSetting"),
        "const recordKey = r => r.date+'_'+r.machineType+'_'+r.machine; var LIK_CACHE = new Map();",
        _extract(src, "recordLik"), "const UNIFORM_PI = [1/6,1/6,1/6,1/6,1/6,1/6];", _extract(src, "emFit"),
        f"const cases = {json.dumps(CASES)};",
        "const out = {};",
        "for(const m of MACHINES){ out[m.id] = cases.map(([g,b,r]) => estimateSetting(m.id,g,b,r).probs); }",
        "const items = cases.map(([g,b,r],i) => ({date:'d'+i, machineType:'my_juggler', machine:i, games:g, big:b, reg:r}));",
        "out.__em = emFit(items, {init:[0.5,0.2,0.1,0.07,0.07,0.06], tol:1e-9, maxIter:2000}).pi;",
        "console.log(JSON.stringify(out));",
    ])
    f = tmp_path / "parity.js"
    f.write_text(js, encoding="utf-8")
    out = json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, check=True).stdout)
    reg = default_registry()
    for mid, rows in out.items():
        if mid == "__em":
            continue
        m = reg.get(mid)
        for (g, b, r), js_probs in zip(CASES, rows):
            py = estimate(m, g, b, r, prior=DEFAULT_PRIOR, min_games=0).probs
            for s in range(1, 7):
                assert py[s] == pytest.approx(js_probs[str(s)], abs=1e-9), (mid, g, b, r, s)
    my = reg.get("my_juggler")
    fit = em_setting_mix([(my, g, b, r) for g, b, r in CASES], tol=1e-9, max_iter=2000)
    for s in range(6):
        assert fit["pi"][s + 1] == pytest.approx(out["__em"][s], abs=1e-6)
