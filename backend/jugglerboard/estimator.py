"""ジャグラー設定推測エンジン（ベイズ推定）。

モデル:
  設定 s のとき、総回転数 G で BIG 回数 ~ Poisson(G / bigDenom_s)、REG 回数 ~ Poisson(G / regDenom_s)（独立）。
  事後確率 P(s | BIG, REG, G) ∝ 事前確率 π_s × L_BIG(s) × L_REG(s)

これは既存アプリ（index.html の estimateSetting）と同じ式で、同じ入力・同じ事前確率なら
同じ確率になる（tests/test_parity_with_pwa.py で Node 実行の既存コードと突き合わせている）。

追加した点:
  - BIG / REG それぞれが判定にどれだけ効いたか（対数尤度の内訳）と、設定ごとの理論回数との比較を返す
  - 回転数が少ないときは「データ不足」と明示し、信頼度を下げる
  - 差枚・出率は尤度に入れない（差枚は小役・取りこぼし・打ち方で大きくぶれるため）。
    機種の機械割が登録されていれば「設定ごとの期待差枚」と並べて補助情報として表示するだけ
  - 店舗の過去データから設定配分（事前確率）を推定する混合EM（estimate_store_prior）
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .models import SETTINGS, MachineModel

DEFAULT_PRIOR = {1: 0.65, 2: 0.15, 3: 0.05, 4: 0.05, 5: 0.05, 6: 0.05}
UNIFORM_PRIOR = {s: 1 / 6 for s in SETTINGS}
COIN_IN_PER_GAME = 3  # 1G あたりの投入枚数（ジャグラーは3枚掛け）。出率の計算に使う


def normalize_prior(p: dict | None) -> dict[int, float]:
    if not p:
        return dict(DEFAULT_PRIOR)
    out = {s: max(0.0, float(p.get(s, p.get(str(s), 0)) or 0)) for s in SETTINGS}
    total = sum(out.values())
    if total <= 0:
        return dict(DEFAULT_PRIOR)
    return {s: v / total for s, v in out.items()}


def prior_key(p: dict[int, float]) -> str:
    return ",".join(f"{p[s]:.4f}" for s in SETTINGS)


def log_poisson(k: int, lam: float) -> float:
    if lam <= 0:
        lam = 1e-9
    return -lam + k * math.log(lam) - math.lgamma(k + 1)


@dataclass
class Estimate:
    model_id: str
    games: int
    big: int
    reg: int
    probs: dict[int, float]
    best: int
    best_p: float
    expected: float
    p_high: float           # 設定4以上の確率
    p_top: float            # 設定5・6の確率
    margin_confidence: str  # 既存アプリと同じ「1位と2位の差」による信頼度
    reliability: str        # 回転数も考慮した信頼度（高/中/低/データ不足）
    insufficient: bool
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "model_id": self.model_id, "games": self.games, "big": self.big, "reg": self.reg,
            "probs": {str(k): v for k, v in self.probs.items()}, "best": self.best, "best_p": self.best_p,
            "expected": self.expected, "p_high": self.p_high, "p_top": self.p_top,
            "margin_confidence": self.margin_confidence, "reliability": self.reliability,
            "insufficient": self.insufficient, "evidence": self.evidence,
        }


def _posterior(loglik: dict[int, float], prior: dict[int, float]) -> dict[int, float]:
    lp = {s: loglik[s] + math.log(prior[s] if prior[s] > 0 else 1e-12) for s in SETTINGS}
    mx = max(lp.values())
    w = {s: math.exp(v - mx) for s, v in lp.items()}
    tot = sum(w.values())
    return {s: v / tot for s, v in w.items()}


def margin_confidence(probs: dict[int, float]) -> str:
    sp = sorted(probs.values(), reverse=True)
    margin = sp[0] - sp[1]
    return "高" if margin > 0.15 else ("中" if margin > 0.07 else "低")


def reliability_label(games: int, p_high: float, min_games: int) -> str:
    """回転数と「高設定か低設定か」の偏りから信頼度を決める。

    ジャグラーは設定2と3、5と6のようにスペック差が小さい組があり、単独設定の的中は
    数千G程度ではほぼ不可能。そのため「設定4以上かどうか」の偏りで判定する。
    """
    if games < min_games:
        return "データ不足"
    lean = max(p_high, 1 - p_high)
    if games >= 6000 and lean >= 0.85:
        return "高"
    if lean >= 0.70:
        return "中"
    return "低"


def estimate(model: MachineModel, games: int | None, big: int | None, reg: int | None,
             prior: dict | None = None, diff: int | None = None, min_games: int = 3000) -> Estimate | None:
    """1台1日分（または合算）の設定推測。BIG/REG/G数のどれかが欠けていれば推測しない（None）。"""
    if games is None or big is None or reg is None or games <= 0 or not model.has_valid_spec():
        return None
    pri = normalize_prior(prior)
    ll_big, ll_reg, ll = {}, {}, {}
    for s in SETTINGS:
        t = model.spec[s]
        ll_big[s] = log_poisson(big, games / t["big"])
        ll_reg[s] = log_poisson(reg, games / t["reg"])
        ll[s] = ll_big[s] + ll_reg[s]
    probs = _posterior(ll, pri)
    best = max(SETTINGS, key=lambda s: probs[s])
    expected = sum(s * p for s, p in probs.items())
    p_high = probs[4] + probs[5] + probs[6]

    # --- 判定根拠 ---
    def rate(n):
        return round(games / n, 1) if n > 0 else None

    per_setting = []
    for s in SETTINGS:
        t = model.spec[s]
        exp_big = games / t["big"]
        exp_reg = games / t["reg"]
        row = {
            "setting": s, "big_denom": t["big"], "reg_denom": t["reg"],
            "combined_denom": round(model.combined(s), 1),
            "expected_big": round(exp_big, 1), "expected_reg": round(exp_reg, 1),
            # 観測値が理論値から標準偏差いくつ分ずれているか（ポアソンなので sd=√λ）
            "z_big": round((big - exp_big) / math.sqrt(exp_big), 2),
            "z_reg": round((reg - exp_reg) / math.sqrt(exp_reg), 2),
            "loglik_big": round(ll_big[s] - max(ll_big.values()), 3),
            "loglik_reg": round(ll_reg[s] - max(ll_reg.values()), 3),
            "prior": round(pri[s], 4), "posterior": probs[s],
        }
        if t.get("payout") is not None:
            row["expected_diff"] = round(games * COIN_IN_PER_GAME * (t["payout"] - 100) / 100)
        per_setting.append(row)
    # BIG と REG のどちらが「設定1 対 設定6」の判別に効いたか
    big_weight = ll_big[6] - ll_big[1]
    reg_weight = ll_reg[6] - ll_reg[1]
    observed = {
        "games": games, "big": big, "reg": reg,
        "big_rate": rate(big), "reg_rate": rate(reg), "combined_rate": rate(big + reg),
        "diff": diff,
        "payout_rate": round((diff + games * COIN_IN_PER_GAME) / (games * COIN_IN_PER_GAME) * 100, 1)
        if diff is not None else None,
    }
    notes = []
    insufficient = games < min_games
    if insufficient:
        notes.append(f"総回転数 {games}G は判定に必要な目安（{min_games}G）未満のため、結果は事前確率に強く引っ張られます。")
    notes.append(
        f"設定6寄りの根拠（対数尤度差 設定6−設定1）: BIG {big_weight:+.2f} / REG {reg_weight:+.2f}"
        "（正なら高設定寄り。ジャグラーは REG の設定差が大きい）")
    if diff is not None and any(model.spec[s].get("payout") is not None for s in SETTINGS):
        notes.append("差枚は補助情報です（推測の計算には使っていません）。設定ごとの期待差枚と比べて大きく外れていないかの確認用。")
    if not model.verified:
        notes.append("この機種のスペック値は公式資料での再確認待ちです（機種マスタ参照）。")

    return Estimate(
        model_id=model.id, games=games, big=big, reg=reg, probs=probs, best=best, best_p=probs[best],
        expected=expected, p_high=p_high, p_top=probs[5] + probs[6],
        margin_confidence=margin_confidence(probs),
        reliability=reliability_label(games, p_high, min_games),
        insufficient=insufficient,
        evidence={"observed": observed, "per_setting": per_setting, "prior": {str(k): v for k, v in pri.items()},
                  "spec_version": model.spec_version, "spec_verified": model.verified,
                  "likelihood": "Poisson(BIG)×Poisson(REG)", "notes": notes},
    )


# ------------------------------------------------------------ 店舗の設定配分（混合EM）
def _record_lik(model: MachineModel, games: int, big: int, reg: int) -> list[float]:
    ll = [log_poisson(big, games / model.spec[s]["big"]) + log_poisson(reg, games / model.spec[s]["reg"]) for s in SETTINGS]
    mx = max(ll)
    return [math.exp(v - mx) for v in ll]


def em_setting_mix(items: list[tuple[MachineModel, int, int, int]], init=None, base=None, alpha=0.0,
                   max_iter=300, tol=1e-6) -> dict | None:
    """台×日ごとに設定が違ってよいモデルで、設定1〜6の使用割合 π を推定する（既存アプリの emFit と同じ）。"""
    L = [_record_lik(m, g, b, r) for (m, g, b, r) in items if g and g > 0 and m.has_valid_spec()]
    if not L:
        return None
    base = base or [1 / 6] * 6
    pi = list(init or [0.5, 0.2, 0.1, 0.07, 0.07, 0.06])
    n = len(L)
    it = 0
    for it in range(max_iter):
        acc = [0.0] * 6
        for lk in L:
            den = sum(pi[s] * lk[s] for s in range(6))
            if den <= 0:
                continue
            for s in range(6):
                acc[s] += pi[s] * lk[s] / den
        nxt = [(acc[s] + alpha * base[s]) / (n + alpha) for s in range(6)]
        change = max(abs(nxt[s] - pi[s]) for s in range(6))
        pi = nxt
        if change < tol:
            break
    return {"pi": {s + 1: pi[s] for s in range(6)}, "n": n, "iter": it + 1}


EM_FLOOR = 0.005  # 既存アプリと同じ
EM_MIN_GAMES = 3000  # 事前確率推定に使う最低G数（既存アプリと同じ）


def floored(pi: dict[int, float]) -> dict[int, float]:
    f = {s: max(EM_FLOOR, v) for s, v in pi.items()}
    t = sum(f.values())
    return {s: v / t for s, v in f.items()}
