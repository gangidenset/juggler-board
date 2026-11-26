from jugglerboard.models import default_registry, normalize_model_name


def test_normalize_absorbs_width_case_space_and_long_vowel():
    assert normalize_model_name("ﾏｲｼﾞｬｸﾞﾗｰ Ｖ") == normalize_model_name("マイジャグラーv")
    assert normalize_model_name("アイム ジャグラー EX") == normalize_model_name("アイムジャグラーex")


def test_match_variants():
    reg = default_registry()
    cases = {
        "マイジャグラーV": ("my_juggler", "exact"),
        "ﾏｲｼﾞｬｸﾞﾗｰ": ("my_juggler", "exact"),
        "SアイムジャグラーEX-KT": ("aim_juggler", "partial"),
        "ネオアイムジャグラーEX": ("aim_juggler", "partial"),
        "ファンキージャグラー2": ("funky_juggler", "partial"),
        "ゴーゴージャグラー3": ("gogo_juggler", "partial"),
        "ハッピージャグラーVIII": ("happy_juggler", "partial"),
        "ミスタージャグラー": ("mister_juggler", "exact"),
        "ウルトラミラクルジャグラー": ("ultra_miracle_juggler", "exact"),
        "ジャグラーガールズSS": ("juggler_girls", "partial"),
    }
    for name, (mid, method) in cases.items():
        m = reg.match(name)
        assert (m.model_id, m.method) == (mid, method), name


def test_unknown_juggler_and_non_juggler():
    reg = default_registry()
    m = reg.match("新作ジャグラー（未登録）")
    assert m.is_juggler and m.model is None and m.method == "keyword"
    m = reg.match("スマスロ北斗の拳")
    assert not m.is_juggler and m.model is None


def test_master_spec_is_unchanged_from_pwa_and_flagged_unverified():
    reg = default_registry()
    my = reg.get("my_juggler")
    assert my.spec[6] == {"big": 229.1, "reg": 229.1, "payout": 109.4}
    assert all(not m.verified for m in reg.models.values())
    assert round(my.combined(1), 1) == round(1 / (1 / 273.1 + 1 / 409.6), 1)
