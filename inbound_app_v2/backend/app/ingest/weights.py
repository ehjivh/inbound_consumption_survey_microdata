"""設問→ウェイト対応のスキーマ解決。

A1: 変数名接頭辞が設問記号に対応する（Phase 0検証済み）。
    設問記号を持たない派生変数の既定は WEIGHT（2026-12-18確定）。
B1: 変数リストに対応表がないため、手引きの集計ロジックを正本として規則実装する
    （2026-12-18確定）。第1相=WEIGHT_PH1_CALIB、都道府県別支出（第2相）=
    WEIGHT_PH2_{都道府県番号}×費目別比推定係数、F1/F2は専用ウェイト。
    比推定係数 WEIGHT_PH2_RATIO_域内交通 の適用費目は名称不整合のため未確定として
    明示し、交通費系へは係数なし＋要確認フラグで返す（推測で決めない）。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .variable_list import Variable, VariableList

# B1 C4費目記号→比推定係数（Phase 0: a宿泊 b飲食 i娯楽 j買物 kその他、交通は不整合）
_B1_RATIO = {"a": "WEIGHT_PH2_RATIO_a", "b": "WEIGHT_PH2_RATIO_b",
             "i": "WEIGHT_PH2_RATIO_i", "j": "WEIGHT_PH2_RATIO_j",
             "k": "WEIGHT_PH2_RATIO_k"}


@dataclass
class WeightResolution:
    variable: str
    weight_columns: list[str]     # 乗じるウェイト列（空=未確定）
    phase: str                    # A1 / B1第1相 / B1第2相 / 専用 / 既定
    ratio_column: str | None = None
    needs_confirmation: bool = False
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def resolve_weight(survey: str, var: Variable) -> WeightResolution:
    if survey == "A1":
        return _resolve_a1(var)
    if survey == "B1":
        return _resolve_b1(var)
    return WeightResolution(var.name, [], "未確定", needs_confirmation=True,
                            note="B2は第2段階（D-06）。変数リスト指定に従う")


def _resolve_a1(var: Variable) -> WeightResolution:
    name = var.name
    if name.startswith("WEIGHT"):
        return WeightResolution(name, [name], "ウェイト自体")
    # F_a・F_g_P 等の費目変数も設問Fとして分類する（数字または _ が続く場合）
    m = re.match(r"^([A-G])(\d|_)", name)
    if m:
        return WeightResolution(name, ["WEIGHT"], "A1", note="設問A〜G")
    if re.match(r"^H\d", name):
        return WeightResolution(name, ["WEIGHT_H"], "A1", note="設問H")
    if re.match(r"^J[12](\D|$)", name):
        return WeightResolution(name, ["WEIGHT_J1_2"], "A1", note="設問J1・J2")
    if re.match(r"^J[3-5](\D|$)", name):
        return WeightResolution(name, ["WEIGHT_J3_5"], "A1", note="設問J3〜J5")
    return WeightResolution(name, ["WEIGHT"], "既定",
                            note="設問記号を持たない派生変数。既定WEIGHT（2026-12-18確定）")


def _resolve_b1(var: Variable) -> WeightResolution:
    name = var.name
    if name.startswith("WEIGHT"):
        return WeightResolution(name, [name], "ウェイト自体")
    if re.match(r"^F1(\D|$)", name):
        return WeightResolution(name, ["WEIGHT_F1"], "専用", note="設問F1")
    if re.match(r"^F2(\D|$)", name):
        return WeightResolution(name, ["WEIGHT_F2"], "専用", note="設問F2")
    # C1_pref_X 等は都道府県訪問フラグ・訪問地（第1相）であり、第2相支出ではない
    if name.startswith("C1_"):
        return WeightResolution(name, ["WEIGHT_PH1_CALIB"], "B1第1相",
                                note="訪問地・都道府県訪問フラグ（第1相）")
    # 都道府県別支出・泊数（第2相）: *_pref_X 展開列（C1除く）
    if "_pref_X" in name:
        m = re.match(r"^C4([a-k])", name)
        ratio = _B1_RATIO.get(m.group(1)) if m else None
        # 交通費は C4域間交通_pref_X・C4域内交通_pref_X という名称でも現れる。
        # 比推定係数 WEIGHT_PH2_RATIO_域内交通 との対応が名称不整合のため未確定。
        is_transport = name.startswith(("C4域間交通", "C4域内交通")) \
            or (bool(m) and ratio is None)
        needs = is_transport
        if needs:
            note = "交通費の比推定係数は名称不整合のため未確定（Phase 0）"
        elif ratio:
            note = "都道府県別ウェイト×費目別比推定係数"
        else:
            note = "都道府県別ウェイト（比推定係数なし）"
        return WeightResolution(
            name, ["WEIGHT_PH2_{prefecture_no}"], "B1第2相", ratio_column=ratio,
            needs_confirmation=needs, note=note)
    if "_dist_X" in name:
        return WeightResolution(name, [], "B1第2相（運輸局）", needs_confirmation=True,
                                note="運輸局集約変数のウェイトは手引き確認が必要")
    return WeightResolution(name, ["WEIGHT_PH1_CALIB"], "B1第1相",
                            note="訪問者数・訪問率・平均泊数・決済方法等")


def resolve_all(survey: str, vlist: VariableList) -> dict[str, WeightResolution]:
    return {v.name: resolve_weight(survey, v) for v in vlist.variables}
