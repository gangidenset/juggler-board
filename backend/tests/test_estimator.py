import pytest

from jugglerboard.estimator import UNIFORM_PRIOR, estimate, em_setting_mix
from jugglerboard.models import default_registry

REG = default_registry()
MY = REG.get("my_juggler")


def test_posterior_is_normalized_and_has_evidence():
    e = estimate(MY, 8000, 35, 30, diff=1500)
    assert sum(e.probs.values()) == pytest.approx(1.0)
    assert e.p_high == pytest.approx(e.probs[4] + e.probs[5] + e.probs[6])
    ev = e.evidence
    assert ev["observed"]["reg_rate"] == round(8000 / 30, 1)
    assert len(ev["per_setting"]) == 6 and "expected_diff" in ev["per_setting"][0]
    assert any("REG" in n for n in ev["notes"])


def test_strong_data_points_to_correct_side():
    # 設定6の理論値ちょうど（20000G）→ 高設定側
    hi = estimate(MY, 20000, round(20000 / 229.1), round(20000 / 229.1), prior=UNIFORM_PRIOR)
    assert hi.p_high > 0.9 and hi.reliability == "高"
    lo = estimate(MY, 20000, round(20000 / 273.1), round(20000 / 409.6), prior=UNIFORM_PRIOR)
    assert lo.p_high < 0.1


def test_low_games_marked_insufficient_and_uncertain():
    e = estimate(MY, 800, 4, 4, min_games=3000)
    assert e.insufficient and e.reliability == "データ不足"
    assert max(e.probs.values()) < 0.8


def test_more_games_more_certain():
    a = estimate(MY, 2000, round(2000 / 229.1), round(2000 / 229.1), prior=UNIFORM_PRIOR)
    b = estimate(MY, 16000, round(16000 / 229.1), round(16000 / 229.1), prior=UNIFORM_PRIOR)
    assert b.p_high > a.p_high


def test_diff_does_not_change_probabilities():
    a = estimate(MY, 6000, 25, 20, diff=-3000)
    b = estimate(MY, 6000, 25, 20, diff=+5000)
    assert a.probs == b.probs


def test_missing_values_return_none():
    assert estimate(MY, None, 10, 10) is None
    assert estimate(MY, 5000, None, 10) is None
    assert estimate(MY, 0, 0, 0) is None


def test_em_recovers_mixture():
    import random
    rng = random.Random(3)
    items = []
    for _ in range(3000):
        s = 6 if rng.random() < 0.3 else 1
        g = 8000
        big = sum(1 for _ in range(g) if rng.random() < 1 / MY.spec[s]["big"])
        reg = sum(1 for _ in range(g) if rng.random() < 1 / MY.spec[s]["reg"])
        items.append((MY, g, big, reg))
    fit = em_setting_mix(items)
    assert fit["pi"][4] + fit["pi"][5] + fit["pi"][6] == pytest.approx(0.3, abs=0.08)
