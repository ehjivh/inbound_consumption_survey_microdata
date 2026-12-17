"""変数リストxlsxパーサー（Phase 0実物確認に基づく）。

- 第1シートはシート名で特定しない（B1 10-12月期は「集計後（②欠測値補完後）」）。
  列見出し「変数名」を持つシートを変数リストと判定する。
- 選択肢は変数行の下に縦持ちで続く。欠測値は不明-98／非該当-99。
- B1の `_pref_X` は47列、`_dist_X` は10列、`WEIGHT_PH2_X` は47列に展開される。
  末尾注記のNo.は期により古いため使わず、変数名パターンで判定する。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import openpyxl

from .missing import MissingSpec

PREF_COUNT = 47
DIST_COUNT = 10


@dataclass
class Variable:
    no: int | None
    name: str
    label: str
    var_type: str | None
    choices: dict[str, str] = field(default_factory=dict)
    missing: MissingSpec = field(default_factory=MissingSpec)
    expanded_names: list[str] = field(default_factory=list)  # CSV実列名（展開後）

    def to_dict(self) -> dict:
        d = asdict(self)
        d["missing"] = self.missing.to_dict()
        return d


@dataclass
class VariableList:
    variables: list[Variable]
    places: list[dict]           # 訪問地リスト
    prefectures: list[dict]      # 都道府県リスト（B1のみ）
    sheet_names: list[str]
    imputation_note: str | None  # 補完済みシート名等の手がかり（付記2-4）

    @property
    def by_name(self) -> dict[str, Variable]:
        return {v.name: v for v in self.variables}

    @property
    def expected_columns(self) -> list[str]:
        cols: list[str] = []
        for v in self.variables:
            cols.extend(v.expanded_names or [v.name])
        return cols

    def missing_specs(self) -> dict[str, MissingSpec]:
        """CSV実列名→欠損定義。展開列にも元の定義を引き継ぐ。"""
        out: dict[str, MissingSpec] = {}
        for v in self.variables:
            for c in v.expanded_names or [v.name]:
                out[c] = v.missing
        return out

    def to_dict(self) -> dict:
        return {
            "variables": [v.to_dict() for v in self.variables],
            "places": self.places,
            "prefectures": self.prefectures,
            "sheet_names": self.sheet_names,
            "imputation_note": self.imputation_note,
            "expected_column_count": len(self.expected_columns),
        }


def expand_name(name: str) -> list[str]:
    if name == "WEIGHT_PH2_X":
        return [f"WEIGHT_PH2_{i}" for i in range(1, PREF_COUNT + 1)]
    if "_pref_X" in name:
        return [name.replace("_pref_X", f"_pref_{i}") for i in range(1, PREF_COUNT + 1)]
    if "_dist_X" in name:
        return [name.replace("_dist_X", f"_dist_{i}") for i in range(1, DIST_COUNT + 1)]
    return [name]


def _num(v) -> int | None:
    try:
        return int(float(v)) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def parse_variable_list(path: str | Path) -> VariableList:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    variables: list[Variable] = []
    places: list[dict] = []
    prefectures: list[dict] = []
    imputation_note = None
    for sheet in wb.sheetnames:
        if "補完" in sheet:
            imputation_note = f"変数リストのシート名「{sheet}」が欠測値補完後のデータであることを示す"
        rows = list(wb[sheet].iter_rows(values_only=True))
        if not rows:
            continue
        header = [str(c).replace("\n", "") if c is not None else "" for c in rows[0]]
        if "変数名" in header:
            variables = _parse_variables(rows)
        elif any("訪問地コード" in h for h in header):
            for r in rows[1:]:
                if r[0] is None:
                    continue
                places.append({"prefecture_no": _num(r[0]), "prefecture": r[1],
                               "place_code": str(r[2]) if r[2] is not None else None,
                               "place_name": r[3]})
        elif header[:2] == ["番号", "都道府県"]:
            for r in rows[1:]:
                if r[0] is None:
                    continue
                prefectures.append({"no": _num(r[0]), "name": r[1]})
    if not variables:
        raise ValueError("変数リストシート（列見出し「変数名」）が見つからない")
    return VariableList(variables, places, prefectures, list(wb.sheetnames), imputation_note)


def _parse_variables(rows: list[tuple]) -> list[Variable]:
    out: list[Variable] = []
    current: Variable | None = None
    for r in rows[2:]:  # 1行目見出し、2行目「不明/非該当」小見出し
        name = r[1]
        if name and not str(name).startswith("※"):
            current = Variable(
                no=_num(r[0]), name=str(name).strip(),
                label=str(r[2]) if r[2] is not None else "",
                var_type=str(r[3]) if r[3] is not None else None,
                missing=MissingSpec(unknown=_num(r[6]), not_applicable=_num(r[7])),
            )
            current.expanded_names = expand_name(current.name)
            out.append(current)
            # 変数行自体に選択肢参照（※訪問地リスト参照等）が入る場合がある
            if r[4] is not None and not str(r[4]).startswith("※"):
                current.choices[str(r[4])] = str(r[5]) if r[5] is not None else ""
        elif current is not None and r[4] is not None and not str(r[4]).startswith("※"):
            current.choices[str(r[4])] = str(r[5]) if r[5] is not None else ""
    return out
