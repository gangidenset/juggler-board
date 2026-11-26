"""機種マスタ（ジャグラーシリーズ）の読み込みと、機種名の表記揺れ対応。

- マスタは data/machines.json（JSON）で管理する。新機種はJSONに追加するだけでよい。
- DB の machine_models テーブルにも同期し、利用者が追加した機種（source='user'）はDB側に残る。
- 取得元の機種名は normalize_model_name() で正規化してから照合する。
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

DATA_FILE = Path(__file__).parent / "data" / "machines.json"
SETTINGS = (1, 2, 3, 4, 5, 6)


@dataclass
class MachineModel:
    id: str
    name: str
    spec: dict[int, dict]  # {1: {"big": 273.1, "reg": 409.6, "payout": 97.0}, ...}
    aliases: list[str] = field(default_factory=list)
    maker: str | None = None
    type: str | None = None
    series: str = "juggler"
    other_factors: dict = field(default_factory=dict)
    source: str | None = None
    source_url: str | None = None
    verified: bool = False
    verified_at: str | None = None
    version: int = 1
    note: str | None = None

    @property
    def spec_version(self) -> str:
        return f"{self.id}@v{self.version}"

    def combined(self, s: int) -> float:
        """合成確率の分母（BIG・REGから計算。マスタに別途登録しない）。"""
        t = self.spec[s]
        return 1.0 / (1.0 / t["big"] + 1.0 / t["reg"])

    def has_valid_spec(self) -> bool:
        try:
            return all(self.spec[s]["big"] > 0 and self.spec[s]["reg"] > 0 for s in SETTINGS)
        except (KeyError, TypeError):
            return False

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "maker": self.maker, "type": self.type,
            "series": self.series, "aliases": self.aliases,
            "spec": {str(s): {**self.spec[s], "combined": round(self.combined(s), 1)} for s in SETTINGS}
            if self.has_valid_spec() else {},
            "other_factors": self.other_factors, "source": self.source, "source_url": self.source_url,
            "verified": self.verified, "verified_at": self.verified_at, "version": self.version,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MachineModel":
        spec = {int(k): {"big": float(v["big"]), "reg": float(v["reg"]),
                         "payout": (None if v.get("payout") is None else float(v["payout"]))}
                for k, v in (d.get("spec") or {}).items()}
        return cls(
            id=d["id"], name=d["name"], spec=spec, aliases=list(d.get("aliases") or []),
            maker=d.get("maker"), type=d.get("type"), series=d.get("series") or "juggler",
            other_factors=d.get("other_factors") or {}, source=d.get("source"),
            source_url=d.get("source_url"), verified=bool(d.get("verified")),
            verified_at=d.get("verified_at"), version=int(d.get("version") or 1), note=d.get("note"),
        )


# ---------------------------------------------------------------- 正規化
_STRIP_CHARS = re.compile(r"[\s　・･\-‐－ー―~〜＿_()（）\[\]【】「」『』<>＜＞!！?？☆★♪]+")
_ROMAN = {"Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III", "Ⅳ": "IV", "Ⅴ": "V", "Ⅵ": "VI"}


def normalize_model_name(s: str | None) -> str:
    """機種名の比較用キー。全角半角・大文字小文字・空白・記号・長音の揺れを吸収する。

    長音「ー」も除くので「ジャグラー」と「ジャグラ」は同じキーになる。
    """
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    for k, v in _ROMAN.items():
        s = s.replace(k, v)
    s = s.lower()
    return _STRIP_CHARS.sub("", s)


@dataclass
class ModelMatch:
    model: MachineModel | None
    is_juggler: bool
    method: str  # exact / partial / keyword / none

    @property
    def model_id(self) -> str | None:
        return self.model.id if self.model else None


class ModelRegistry:
    def __init__(self, models: Iterable[MachineModel], juggler_keywords: Iterable[str] = ("ジャグラー", "juggler")):
        self.models: dict[str, MachineModel] = {m.id: m for m in models}
        self.juggler_keywords = [normalize_model_name(k) for k in juggler_keywords if k]
        self._rebuild()

    def _rebuild(self):
        self._exact: dict[str, MachineModel] = {}
        self._partial: list[tuple[str, MachineModel]] = []
        for m in self.models.values():
            keys = {normalize_model_name(m.name), normalize_model_name(m.id)}
            keys |= {normalize_model_name(a) for a in m.aliases}
            for k in keys:
                if k:
                    self._exact[k] = m  # 後から追加・修正された機種（利用者の手入力）を優先
                    if len(k) >= 4:  # 「アイム」程度の短い別名は部分一致に使わない（誤判定防止）
                        self._partial.append((k, m))
        # 長い別名から順に部分一致させる（より具体的な機種名を優先）
        self._partial.sort(key=lambda x: -len(x[0]))

    def add(self, m: MachineModel):
        self.models[m.id] = m
        self._rebuild()

    def get(self, model_id: str | None) -> MachineModel | None:
        return self.models.get(model_id) if model_id else None

    def is_juggler_name(self, raw_name: str | None) -> bool:
        n = normalize_model_name(raw_name)
        return bool(n) and any(k and k in n for k in self.juggler_keywords)

    def match(self, raw_name: str | None) -> ModelMatch:
        """取得元の機種名 → 機種マスタ。

        exact: 正規化後の完全一致（別名含む）
        partial: 別名を含む（例: 「SマイジャグラーV KD」→ マイジャグラー）。世代違いを誤認しうるので結果に method を残す
        keyword: ジャグラーシリーズだがマスタ未登録（スペック不明のため推測対象外）
        """
        n = normalize_model_name(raw_name)
        if not n:
            return ModelMatch(None, False, "none")
        if n in self._exact:
            return ModelMatch(self._exact[n], True, "exact")
        for k, m in self._partial:
            if k in n:
                return ModelMatch(m, True, "partial")
        if self.is_juggler_name(raw_name):
            return ModelMatch(None, True, "keyword")
        return ModelMatch(None, False, "none")


def load_master_file(path: Path = DATA_FILE) -> tuple[list[MachineModel], list[str]]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    return [MachineModel.from_dict(d) for d in doc["models"]], doc.get("juggler_keywords") or ["ジャグラー"]


def default_registry() -> ModelRegistry:
    models, kws = load_master_file()
    return ModelRegistry(models, kws)


# ---------------------------------------------------------------- 手入力・取り込み
def _num(v, name, lo, hi, allow_none=False):
    if v in (None, "") and allow_none:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} を数値で入力してください")
    if not (lo <= x <= hi):
        raise ValueError(f"{name} は {lo}〜{hi} の範囲で入力してください（入力値: {v}）")
    return x


def model_from_input(d: dict, existing: "MachineModel | None" = None) -> "MachineModel":
    """画面・既存アプリから入力された機種を検証して MachineModel にする。

    確率は「1/x の x（分母）」で受け取る。機械割は空欄可。
    既存の機種を直した場合は version を1つ上げる（推測結果を新しいスペックで作り直すため）。
    """
    name = str(d.get("name") or "").strip()
    if not name:
        raise ValueError("機種名を入力してください")
    spec_in = d.get("spec") or d.get("table") or {}
    spec = {}
    for s in SETTINGS:
        row = spec_in.get(s) or spec_in.get(str(s)) or {}
        spec[s] = {"big": _num(row.get("big"), f"設定{s}のBIG確率", 50, 2000),
                   "reg": _num(row.get("reg"), f"設定{s}のREG確率", 50, 3000),
                   "payout": _num(row.get("payout"), f"設定{s}の機械割", 50, 150, allow_none=True)}
    aliases = d.get("aliases") or []
    if isinstance(aliases, str):
        aliases = [a.strip() for a in aliases.split(",")]
    aliases = [str(a).strip() for a in aliases if str(a).strip()]
    mid = str(d.get("id") or "").strip() or (existing.id if existing else None)
    if not mid:
        import time
        mid = f"user_{int(time.time() * 1000)}"
    m = MachineModel(
        id=mid, name=name, spec=spec, aliases=aliases,
        maker=d.get("maker") or (existing.maker if existing else "北電子"),
        type=d.get("type") or (existing.type if existing else "Aタイプ（ノーマル）"),
        series="juggler", other_factors=(existing.other_factors if existing else {}),
        source=d.get("source") or "手入力", source_url=None, verified=False, verified_at=None,
        version=(existing.version if existing else 0) + 1, note=None)
    if existing and existing.spec == m.spec and existing.name == m.name and existing.aliases == m.aliases:
        m.version = existing.version  # 何も変わっていなければ版を上げない
    return m
