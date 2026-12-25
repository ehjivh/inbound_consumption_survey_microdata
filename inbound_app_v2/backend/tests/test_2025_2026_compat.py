"""2025年・2026年期データ対応の回帰テスト。

すべて合成データと変数リスト構造のみを使用し、個票データ・実集計値は含めない。
"""
from __future__ import annotations

import csv
from pathlib import Path

import openpyxl
import polars as pl
import pytest

from app.aggregate.core import AggregateSettings
from app.aggregate.indicators import DatasetContext, compute_indicators
from app.aggregate.service import aggregate_indicators
from app.ingest.naming import Identity
from app.ingest.registry import DatasetRegistry
from app.ingest.variable_list import Variable, VariableList, parse_variable_list
from app.ingest.weights import resolve_all, resolve_weight
from app.people.segments import (PeopleError, analyze_person, axis_catalog,
                                 compare_people)
from app.regions.compare import compare_region
from app.timeseries.service import analyze_timeseries

NAT_2024_2025 = {
    "1": "韓国",
    "2": "台湾",
    "20": "オーストラリア",
    "21": "その他",
    "-98": "不明",
}
NAT_2026 = {
    "1": "韓国",
    "2": "台湾",
    "20": "メキシコ",
    "21": "オーストラリア",
    "22": "北欧",
    "23": "中東",
    "24": "その他",
    "-98": "不明",
}


def _write_xlsx(
    path: Path,
    variables: list[str],
    choices_map: dict[str, dict[str, str]],
    str_cols: set[str] | None = None,
) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "変数リスト"
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号",
               "選択肢ラベル", "欠測値", ""])
    ws.append(["", "", "", "", "", "", "不明", "非該当"])
    str_set = str_cols or {"FS1", "A2_2"}
    for idx, name in enumerate(variables, start=1):
        vtype = "文字列" if name in str_set or name.endswith("_code") else "数値"
        ws.append([idx, name, name, vtype, None, None, -98, -99])
        for code, label in choices_map.get(name, {}).items():
            ws.append([None, None, None, None, code, label, None, None])
    wb.save(path)


def _ingest_a1_year(
    registry: DatasetRegistry,
    tmp_path: Path,
    year: int,
    quarter: int,
    rows: list[dict],
    *,
    schema_style: str = "2025",
    include_income: bool = True,
    nat_choices: dict[str, str] | None = None,
) -> str:
    """schema_style: '2024' / '2025' / '2026'."""
    if nat_choices is None:
        nat_choices = NAT_2026 if schema_style == "2026" else NAT_2024_2025

    common_vars = [
        "国籍･地域_c", "居住国･地域_c", "性年代", "C4", "C1", "C2", "E1",
        "FS1", "A2_2", "泊数", "滞在日数",
        "F_g_P", "F_g", "F_a_P", "F_a", "H1", "H2",
        "D1_1_code", "D1_1_pref", "D1_pref_13", "D1_pref_27",
        "WEIGHT", "WEIGHT_H", "WEIGHT_J1_2",
    ]
    choices_map: dict[str, dict[str, str]] = {
        "国籍･地域_c": nat_choices,
        "居住国･地域_c": nat_choices,
        "性年代": {"1": "男性20代", "2": "女性20代"},
        "C4": {"1": "観光・レジャー", "2": "商用"},
        "C1": {"1": "自分ひとり", "2": "家族・親族"},
        "C2": {"1": "初めて", "2": "2回目"},
        "E1": {"1": "団体ツアー", "2": "個人手配"},
        "FS1": {"KIX": "関西国際空港", "NRT": "成田国際空港"},
        "A2_2": {"KIX": "関西国際空港", "NRT": "成田国際空港"},
        "H1": {"1": "大変満足", "2": "満足", "4": "普通"},
        "H2": {"1": "必ず来たい", "2": "来たい"},
    }
    income_choices = {"1": "低", "2": "中", "3": "高", "-98": "不明"}
    asset_choices = {"1": "少", "2": "多", "-98": "不明"}

    if schema_style == "2024":
        j_vars = ["J1_1", "J3_1", "J4_1_1", "J5_1", "J5_2", "WEIGHT_J3_5"]
        choices_map["J5_1"] = {"1": "自然体験", "2": "食文化", "-98": "不明"}
        choices_map["J5_2"] = {"1": "温泉", "2": "買い物", "-98": "不明"}
        if include_income:
            j_vars += ["J6_1", "J6_2"]
            choices_map["J6_1"] = income_choices
            choices_map["J6_2"] = asset_choices
    else:
        j_vars = ["J1_1", "J2_1", "J3_1", "J4_1", "WEIGHT_J3_4"]
        if include_income:
            j_vars += ["J5_1", "J5_2"]
            choices_map["J5_1"] = income_choices
            choices_map["J5_2"] = asset_choices

    variables = common_vars + j_vars
    tag = f"A1_{year}Q{quarter}"
    xlsx = tmp_path / f"{tag}_{schema_style}.xlsx"
    csv_path = tmp_path / f"{tag}_{schema_style}.csv"
    _write_xlsx(xlsx, variables, choices_map)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(variables)
        for r in rows:
            w.writerow([r.get(c, "") for c in variables])

    registry.ingest(
        csv_path, xlsx,
        Identity(
            survey="A1", year=year, quarter=quarter,
            period_label=None, release="1次速報" if year == 2026 else "確報",
            evidence=[],
        ),
    )
    return tag


def _ingest_b1_year(
    registry: DatasetRegistry,
    tmp_path: Path,
    year: int,
    quarter: int,
    rows: list[dict],
    *,
    nat_choices: dict[str, str],
) -> str:
    base_vars = [
        "国籍･地域_c", "性年代", "E7", "E5", "E6", "B1", "FS1",
        "泊数", "滞在日数", "F1_c", "F2_c",
        "WEIGHT_PH1_CALIB", "WEIGHT_PH2_RATIO_a", "WEIGHT_F1", "WEIGHT_F2",
    ]
    templates = ["C1_pref_X", "C3_pref_X", "C4総額_pref_X", "C4a_pref_X", "WEIGHT_PH2_X"]
    expanded = []
    for t in templates:
        expanded += [
            t.replace("_pref_X", f"_pref_{i}") if "_pref_X" in t else f"WEIGHT_PH2_{i}"
            for i in range(1, 48)
        ]
    choices_map = {
        "国籍･地域_c": nat_choices,
        "性年代": {"1": "男性20代", "2": "女性20代"},
        "E7": {"1": "観光・レジャー", "2": "商用"},
        "E5": {"1": "自分ひとり", "2": "家族・親族"},
        "E6": {"1": "初めて", "2": "2回目"},
        "B1": {"1": "団体ツアー", "2": "個人手配"},
        "FS1": {"KIX": "関西国際空港", "NRT": "成田国際空港"},
    }
    tag = f"B1_{year}Q{quarter}"
    xlsx = tmp_path / f"{tag}.xlsx"
    csv_path = tmp_path / f"{tag}.csv"
    _write_xlsx(xlsx, base_vars + templates, choices_map)
    columns = base_vars + expanded
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for r in rows:
            out = {c: 0 for c in columns}
            out.update(r)
            w.writerow([out[c] for c in columns])

    registry.ingest(
        csv_path, xlsx,
        Identity(
            survey="B1", year=year, quarter=quarter,
            period_label=None, release="1次速報" if year == 2026 else "確報",
            evidence=[],
        ),
    )
    return tag


def _a1_row(**overrides) -> dict:
    row = {
        "国籍･地域_c": 1, "居住国･地域_c": 1, "性年代": 1, "C4": 1, "C1": 2,
        "C2": 2, "E1": 2, "FS1": "KIX", "A2_2": "KIX", "泊数": 5, "滞在日数": 6,
        "F_g_P": 100000, "F_g": 90000, "F_a_P": 30000, "F_a": 25000,
        "H1": 1, "H2": 1, "D1_1_code": "2710028", "D1_1_pref": 27,
        "D1_pref_13": 0, "D1_pref_27": 1,
        "WEIGHT": 1.0, "WEIGHT_H": 1.0, "WEIGHT_J1_2": 1.0,
        "WEIGHT_J3_5": 1.0, "WEIGHT_J3_4": 1.0,
    }
    row.update(overrides)
    return row


def _b1_row(**overrides) -> dict:
    row = {
        "国籍･地域_c": 1, "性年代": 1, "E7": 1, "E5": 2, "E6": 2, "B1": 2,
        "FS1": "KIX", "泊数": 4, "滞在日数": 5, "F1_c": 1, "F2_c": 1,
        "WEIGHT_PH1_CALIB": 1.0, "WEIGHT_PH2_RATIO_a": 1.0,
        "WEIGHT_F1": 1.0, "WEIGHT_F2": 1.0,
        "C1_pref_13": 0, "C1_pref_27": 1,
        "C3_pref_27": 3, "C4総額_pref_27": 50000, "C4a_pref_27": 15000,
        "WEIGHT_PH2_27": 1.0,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# 1. A1ウェイト解決（変数リスト駆動）
# ---------------------------------------------------------------------------

def test_a1_weight_resolution_2024_and_2025_variable_lists():
    def var(name: str) -> Variable:
        return Variable(no=None, name=name, label=name, var_type="数値")

    vlist_2024 = VariableList(
        variables=[
            var("F_g_P"), var("H1"), var("J1_1"), var("J2_2_1"),
            var("J3_1"), var("J4_1_1"), var("J5_1"), var("J5_2"),
            var("J6_1"), var("J6_2"),
            var("WEIGHT"), var("WEIGHT_H"), var("WEIGHT_J1_2"), var("WEIGHT_J3_5"),
        ],
        places=[], prefectures=[], sheet_names=[], imputation_note=None,
    )
    res_2024 = resolve_all("A1", vlist_2024)
    avail_2024 = {"WEIGHT", "WEIGHT_H", "WEIGHT_J1_2", "WEIGHT_J3_5"}
    for r in res_2024.values():
        assert all(w in avail_2024 for w in r.weight_columns)
    assert res_2024["J1_1"].weight_columns == ["WEIGHT_J1_2"]
    assert res_2024["J2_2_1"].weight_columns == ["WEIGHT_J1_2"]
    assert res_2024["J3_1"].weight_columns == ["WEIGHT_J3_5"]
    assert res_2024["J4_1_1"].weight_columns == ["WEIGHT_J3_5"]
    assert res_2024["J5_1"].weight_columns == ["WEIGHT_J3_5"]
    assert res_2024["J5_2"].weight_columns == ["WEIGHT_J3_5"]
    assert res_2024["J6_1"].weight_columns == ["WEIGHT"]
    assert res_2024["J6_2"].weight_columns == ["WEIGHT"]

    vlist_2025 = VariableList(
        variables=[
            var("F_g_P"), var("H1"), var("J1_1"), var("J2_1"),
            var("J3_1"), var("J4_1"), var("J5_1"), var("J5_2"),
            var("WEIGHT"), var("WEIGHT_H"), var("WEIGHT_J1_2"), var("WEIGHT_J3_4"),
        ],
        places=[], prefectures=[], sheet_names=[], imputation_note=None,
    )
    res_2025 = resolve_all("A1", vlist_2025)
    avail_2025 = {"WEIGHT", "WEIGHT_H", "WEIGHT_J1_2", "WEIGHT_J3_4"}
    for r in res_2025.values():
        assert all(w in avail_2025 for w in r.weight_columns)
    assert res_2025["J1_1"].weight_columns == ["WEIGHT_J1_2"]
    assert res_2025["J2_1"].weight_columns == ["WEIGHT_J1_2"]
    assert res_2025["J3_1"].weight_columns == ["WEIGHT_J3_4"]
    assert res_2025["J4_1"].weight_columns == ["WEIGHT_J3_4"]
    assert res_2025["J5_1"].weight_columns == ["WEIGHT"]
    assert res_2025["J5_2"].weight_columns == ["WEIGHT"]
    assert res_2025["J5_1"].phase == "既定"
    assert res_2025["J5_2"].phase == "既定"
    assert res_2025["WEIGHT_J3_4"].weight_columns == ["WEIGHT_J3_4"]


def test_a1_weight_resolution_missing_weight_fallback():
    var_j3 = Variable(no=None, name="J3_1", label="J3_1", var_type="数値")
    r_j3 = resolve_weight("A1", var_j3, available_weights={"WEIGHT"})
    assert r_j3.weight_columns == []
    assert r_j3.needs_confirmation is True

    var_j5 = Variable(no=None, name="J5_1", label="J5_1", var_type="数値")
    r_j5 = resolve_weight("A1", var_j5, available_weights={"WEIGHT_H"})
    assert r_j5.weight_columns == []
    assert r_j5.needs_confirmation is True


def test_a1_2025_ingest_and_stale_schema_defense(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    rows = [_a1_row(J5_1=2, J5_2=1, F_g_P=150000) for _ in range(35)]
    ds_id = _ingest_a1_year(reg, tmp_path, 2025, 2, rows, schema_style="2025")
    schema = reg.load_schema(ds_id)
    assert schema["weight_resolution"]["J3_1"]["weight_columns"] == ["WEIGHT_J3_4"]
    assert schema["weight_resolution"]["J4_1"]["weight_columns"] == ["WEIGHT_J3_4"]
    assert schema["weight_resolution"]["J5_1"]["weight_columns"] == ["WEIGHT"]
    assert schema["weight_resolution"]["J5_2"]["weight_columns"] == ["WEIGHT"]

    # 旧schema.jsonに非実在の WEIGHT_J3_5 が残っていても DatasetContext が再解決して守る
    stale_schema = dict(schema)
    stale_wr = dict(schema["weight_resolution"])
    stale_wr["J3_1"] = {
        "variable": "J3_1", "weight_columns": ["WEIGHT_J3_5"],
        "phase": "A1", "ratio_column": None, "needs_confirmation": False, "note": "",
    }
    stale_wr["J5_1"] = {
        "variable": "J5_1", "weight_columns": ["WEIGHT_J3_5"],
        "phase": "A1", "ratio_column": None, "needs_confirmation": False, "note": "",
    }
    stale_schema["weight_resolution"] = stale_wr
    ctx = DatasetContext("A1", stale_schema)
    assert ctx.weight_columns("J3_1")[0] == ["WEIGHT_J3_4"]
    assert ctx.weight_columns("J5_1")[0] == ["WEIGHT"]

    # 解決済みウェイト列で実DataFrameを集計しても例外が起きない
    from app.aggregate.core import weighted_mean
    df_2025 = reg.scan_dataset(ds_id).collect()
    j3_w, j3_flags = ctx.weight_columns("J3_1")
    j5_w, j5_flags = ctx.weight_columns("J5_1")
    assert j3_w == ["WEIGHT_J3_4"] and not j3_flags
    assert j5_w == ["WEIGHT"] and not j5_flags
    assert weighted_mean(df_2025, "J5_1", ctx.spec("J5_1"), j5_w, AggregateSettings()).value == pytest.approx(2.0)

    # aggregate_indicators の filters={"household_income": [2]} も例外なく動く
    agg = aggregate_indicators(reg, [ds_id], filters={"household_income": [2]})
    assert agg["groups"][0]["indicators"]["visitors"]["value"] == pytest.approx(35.0)
    assert agg["groups"][0]["indicators"]["spending_total_per_person"]["value"] == pytest.approx(150000.0)


# ---------------------------------------------------------------------------
# 2. 人ベース軸の変数名解決（世帯年収・純金融資産）
# ---------------------------------------------------------------------------

def test_people_income_assets_axis_2024_vs_2025_and_missing(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")

    # 2024年形式: J5_1=次回したいこと(1), J6_1=世帯年収(2), J6_2=純金融資産(1)
    rows_2024 = [
        _a1_row(J5_1=1, J5_2=1, J6_1=2, J6_2=1, F_g_P=100000) for _ in range(35)
    ] + [
        _a1_row(J5_1=2, J5_2=2, J6_1=1, J6_2=2, F_g_P=200000) for _ in range(35)
    ]
    _ingest_a1_year(reg, tmp_path, 2024, 2, rows_2024, schema_style="2024")

    # 2025年形式: J5_1=世帯年収, J5_2=純金融資産（J6_1/J6_2なし）
    rows_2025 = [
        _a1_row(J5_1=2, J5_2=1, F_g_P=130000) for _ in range(35)
    ] + [
        _a1_row(J5_1=3, J5_2=2, F_g_P=250000) for _ in range(35)
    ]
    _ingest_a1_year(reg, tmp_path, 2025, 2, rows_2025, schema_style="2025")

    # 年収・資産列が一切ない2025年形式
    _ingest_a1_year(
        reg, tmp_path, 2025, 4, [_a1_row() for _ in range(35)],
        schema_style="2025", include_income=False,
    )

    axes_2024 = {a["key"]: a for a in axis_catalog(reg, dataset_id="A1_2024Q2")["axes"]}
    assert axes_2024["household_income"]["available"] is True
    assert axes_2024["household_income"]["variable"] == "J6_1"
    assert axes_2024["net_financial_assets"]["variable"] == "J6_2"

    # 2024年: household_income=2 は J6_1=2（10万円側）を選び、J5_1=2（20万円側）を誤採用しない
    prof_2024 = analyze_person(reg, ["A1_2024Q2"], segment={"household_income": [2]})
    assert prof_2024["counts"]["n_segment"] == 35
    assert prof_2024["indicators"]["spending_total_per_person"]["value"] == pytest.approx(100000.0)

    # 2025年: J5_1 / J5_2 を選ぶ
    axes_2025 = {a["key"]: a for a in axis_catalog(reg, dataset_id="A1_2025Q2")["axes"]}
    assert axes_2025["household_income"]["available"] is True
    assert axes_2025["household_income"]["variable"] == "J5_1"
    assert axes_2025["net_financial_assets"]["variable"] == "J5_2"

    prof_2025 = analyze_person(reg, ["A1_2025Q2"], segment={"household_income": [2]})
    assert prof_2025["counts"]["n_segment"] == 35
    assert prof_2025["indicators"]["spending_total_per_person"]["value"] == pytest.approx(130000.0)

    cmp_2025 = compare_people(
        reg, ["A1_2025Q2"],
        segment_a={"household_income": [3]},
        segment_b={"household_income": [2]},
    )
    spend_row = next(r for r in cmp_2025["contrast"] if r["key"] == "spending_total_per_person")
    assert spend_row["diff"] == pytest.approx(120000.0)

    # 2024(J6_1) + 2025(J5_1) 複数期合算でも household_income=2 が両期から正しく抽出される
    combined = analyze_person(
        reg, ["A1_2024Q2", "A1_2025Q2"], segment={"household_income": [2]},
    )
    assert combined["counts"]["n_segment"] == 70
    assert combined["indicators"]["spending_total_per_person"]["value"] == pytest.approx(115000.0)

    # 列がない場合は算出不能を明示
    axes_missing = {a["key"]: a for a in axis_catalog(reg, dataset_id="A1_2025Q4")["axes"]}
    assert axes_missing["household_income"]["available"] is False
    assert "J6_1" in axes_missing["household_income"]["unavailable_reason"]
    assert "J5_1" in axes_missing["household_income"]["unavailable_reason"]
    assert axes_missing["net_financial_assets"]["available"] is False
    with pytest.raises(PeopleError):
        analyze_person(reg, ["A1_2025Q4"], segment={"household_income": [2]})


# ---------------------------------------------------------------------------
# 3. 国籍・地域区分の年次差（A1・B1共通: 2025年21区分 vs 2026年24区分）
# ---------------------------------------------------------------------------

def _build_nat_shift_rows(row_fn, is_2026: bool) -> list[dict]:
    if not is_2026:
        # 100人: 韓国40, オーストラリア(20)40, その他(21)20
        return (
            [row_fn(**{"国籍･地域_c": 1}) for _ in range(40)]
            + [row_fn(**{"国籍･地域_c": 20}) for _ in range(40)]
            + [row_fn(**{"国籍･地域_c": 21}) for _ in range(20)]
        )
    # 100人: 韓国20, メキシコ(20)10, オーストラリア(21)30, 北欧(22)10, 中東(23)10, その他(24)20
    return (
        [row_fn(**{"国籍･地域_c": 1}) for _ in range(20)]
        + [row_fn(**{"国籍･地域_c": 20}) for _ in range(10)]
        + [row_fn(**{"国籍･地域_c": 21}) for _ in range(30)]
        + [row_fn(**{"国籍･地域_c": 22}) for _ in range(10)]
        + [row_fn(**{"国籍･地域_c": 23}) for _ in range(10)]
        + [row_fn(**{"国籍･地域_c": 24}) for _ in range(20)]
    )


@pytest.mark.parametrize("survey", ["A1", "B1"])
def test_nationality_timeseries_label_matching_and_notes(tmp_path, survey):
    reg = DatasetRegistry(tmp_path / "data_local")
    if survey == "A1":
        _ingest_a1_year(reg, tmp_path, 2025, 2, _build_nat_shift_rows(_a1_row, False), schema_style="2025")
        _ingest_a1_year(reg, tmp_path, 2026, 2, _build_nat_shift_rows(_a1_row, True), schema_style="2026")
        ds_2025, ds_2026 = "A1_2025Q2", "A1_2026Q2"
    else:
        _ingest_b1_year(reg, tmp_path, 2025, 2, _build_nat_shift_rows(_b1_row, False), nat_choices=NAT_2024_2025)
        _ingest_b1_year(reg, tmp_path, 2026, 2, _build_nat_shift_rows(_b1_row, True), nat_choices=NAT_2026)
        ds_2025, ds_2026 = "B1_2025Q2", "B1_2026Q2"

    res = analyze_timeseries(
        reg, [ds_2025, ds_2026],
        metrics=["visitors"],
        composition_axis="nationality",
    )
    comp = res["composition_series"]
    assert comp["calculable"] is True

    cat_by_label = {c["label"]: c for c in comp["categories"]}
    assert "オーストラリア" in cat_by_label
    assert "その他" in cat_by_label
    assert "メキシコ" not in cat_by_label
    assert "北欧" not in cat_by_label
    assert "中東" not in cat_by_label

    # オーストラリア: 2025年 40/100=0.40, 2026年 30/100=0.30 → 前年差 -10pt（メキシコ10/100と混ざらない）
    aus_pts = {p["dataset_id"]: p for p in cat_by_label["オーストラリア"]["points"]}
    assert aus_pts[ds_2025]["cell"]["value"] == pytest.approx(0.40)
    assert aus_pts[ds_2026]["cell"]["value"] == pytest.approx(0.30)
    assert aus_pts[ds_2026]["yoy"]["share_diff_points"] == pytest.approx(-10.0)
    assert cat_by_label["オーストラリア"]["codes_by_period"] == {
        "2025年4-6月期": "20",
        "2026年4-6月期": "21",
    }

    # その他: ラベル対応付けされつつ中身変化フラグ・注記が付く
    other = cat_by_label["その他"]
    assert other.get("scope_changed") is True
    assert other["codes_by_period"] == {"2025年4-6月期": "21", "2026年4-6月期": "24"}

    excluded_labels = {e["label"] for e in comp["excluded_categories"]}
    assert excluded_labels == {"メキシコ", "北欧", "中東"}

    notes_text = "\n".join(res["category_change_notes"])
    assert "共通しない" in notes_text
    assert "ラベルで対応付けた" in notes_text
    assert "その他" in notes_text and "範囲" in notes_text


def test_nationality_filter_code_and_label_across_2025_2026(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    _ingest_a1_year(reg, tmp_path, 2025, 2, _build_nat_shift_rows(_a1_row, False), schema_style="2025")
    _ingest_a1_year(reg, tmp_path, 2026, 2, _build_nat_shift_rows(_a1_row, True), schema_style="2026")

    # 2025基準のコード"20"（オーストラリア）→ 2025はcode20(40人)、2026はcode21(30人)を抽出
    ts_code = analyze_timeseries(
        reg, ["A1_2025Q2", "A1_2026Q2"],
        metrics=["visitors"],
        segment={"nationality": ["20"]},
    )
    pts_code = {p["dataset_id"]: p["cell"]["value"] for p in ts_code["series"][0]["points"]}
    assert pts_code == {"A1_2025Q2": pytest.approx(40.0), "A1_2026Q2": pytest.approx(30.0)}

    # ラベル"オーストラリア"指定でも同じ結果
    ts_lbl = analyze_timeseries(
        reg, ["A1_2025Q2", "A1_2026Q2"],
        metrics=["visitors"],
        segment={"nationality": ["オーストラリア"]},
    )
    pts_lbl = {p["dataset_id"]: p["cell"]["value"] for p in ts_lbl["series"][0]["points"]}
    assert pts_lbl == {"A1_2025Q2": pytest.approx(40.0), "A1_2026Q2": pytest.approx(30.0)}

    # 2026新設ラベル"メキシコ"指定 → 2025は0人（無フィルタにならない）、2026は10人
    ts_mx = analyze_timeseries(
        reg, ["A1_2025Q2", "A1_2026Q2"],
        metrics=["visitors"],
        segment={"nationality": ["メキシコ"]},
    )
    pts_mx = {p["dataset_id"]: p["cell"]["value"] for p in ts_mx["series"][0]["points"]}
    assert pts_mx == {"A1_2025Q2": pytest.approx(0.0), "A1_2026Q2": pytest.approx(10.0)}
    assert any("メキシコ" in n and "0件" in n for n in ts_mx["category_change_notes"])


@pytest.mark.parametrize("survey", ["A1", "B1"])
def test_nationality_multi_period_concat_people_and_regions(tmp_path, survey):
    reg = DatasetRegistry(tmp_path / "data_local")
    if survey == "A1":
        _ingest_a1_year(reg, tmp_path, 2025, 2, _build_nat_shift_rows(_a1_row, False), schema_style="2025")
        _ingest_a1_year(reg, tmp_path, 2026, 2, _build_nat_shift_rows(_a1_row, True), schema_style="2026")
        ds_ids = ["A1_2025Q2", "A1_2026Q2"]
    else:
        _ingest_b1_year(reg, tmp_path, 2025, 2, _build_nat_shift_rows(_b1_row, False), nat_choices=NAT_2024_2025)
        _ingest_b1_year(reg, tmp_path, 2026, 2, _build_nat_shift_rows(_b1_row, True), nat_choices=NAT_2026)
        ds_ids = ["B1_2025Q2", "B1_2026Q2"]

    prof = analyze_person(reg, ds_ids)
    # 推計母数はメキシコ・北欧・中東の行も保持するため全200人
    assert prof["indicators"]["visitors"]["value"] == pytest.approx(200.0)
    comp = prof["indicators"]["composition_nationality"]
    by_label = {it["label"]: it for it in comp["items"]}
    # オーストラリア: (40 + 30) / 200 = 0.35
    assert by_label["オーストラリア"]["cell"]["value"] == pytest.approx(0.35)
    assert "メキシコ" not in by_label
    assert "北欧" not in by_label
    assert "中東" not in by_label
    assert by_label["その他"].get("scope_changed") is True
    assert {e["label"] for e in comp["excluded_categories"]} == {"メキシコ", "北欧", "中東"}
    notes_text = "\n".join(prof["notes"])
    assert "ラベルで対応付けた" in notes_text
    assert "その他" in notes_text

    # compare_people でもオーストラリア合算(70人)が正しく比較される
    pcmp = compare_people(
        reg, ds_ids,
        segment_a={"nationality": ["オーストラリア"]},
        segment_b={"nationality": ["韓国"]},
    )
    assert pcmp["counts"]["n_target"] == 70
    assert pcmp["counts"]["n_comparison"] == 60

    # compare_region（複数期合算）でも正規化と注記が行われる
    osaka = {
        "id": "custom:osaka_test", "name": "大阪府",
        "prefecture_nos": [27], "places": [],
        "airport_codes": [], "exclude_place_codes": [],
    }
    rcmp = compare_region(reg, ds_ids, osaka, comparison_mode="nationwide")
    assert rcmp["target_indicators"]["visitors"]["value"] == pytest.approx(200.0)
    rcomp = rcmp["target_indicators"]["composition_nationality"]
    r_by_label = {it["label"]: it for it in rcomp["items"]}
    assert r_by_label["オーストラリア"]["cell"]["value"] == pytest.approx(0.35)
    assert any("ラベルで対応付けた" in n for n in rcmp["notes"])


def test_timeseries_calendar_year_uses_year_own_context(tmp_path):
    """2025年Q1-Q4 + 2026年Q1 のとき、2025年暦年集計が2026年のスキーマを使わないこと。"""
    reg = DatasetRegistry(tmp_path / "data_local")
    ds_ids = []
    for q in (1, 2, 3, 4):
        rows_2025 = (
            [_a1_row(**{"国籍･地域_c": 20}) for _ in range(20)]  # オーストラリア(20)
            + [_a1_row(**{"国籍･地域_c": 21}) for _ in range(20)]  # その他(21)
        )
        ds_ids.append(_ingest_a1_year(reg, tmp_path, 2025, q, rows_2025, schema_style="2025"))
    rows_2026 = (
        [_a1_row(**{"国籍･地域_c": 20}) for _ in range(20)]  # メキシコ(20)
        + [_a1_row(**{"国籍･地域_c": 21}) for _ in range(20)]  # オーストラリア(21)
    )
    ds_ids.append(_ingest_a1_year(reg, tmp_path, 2026, 1, rows_2026, schema_style="2026"))

    res = analyze_timeseries(reg, ds_ids, metrics=["visitors"])
    cy_map = {c["year"]: c for c in res["calendar_years"]}
    assert cy_map[2025]["status"] == "complete"
    assert cy_map[2025]["metrics"]["visitors"]["value"] == pytest.approx(160.0)
    assert cy_map[2026]["status"] == "partial"
