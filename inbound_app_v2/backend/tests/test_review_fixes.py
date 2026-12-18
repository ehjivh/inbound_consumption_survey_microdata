"""Antigravityレビュー対応の単体テスト。合成データのみ、個票実データは使わない。"""
import csv
from pathlib import Path

import openpyxl
import polars as pl
import pytest

from app.aggregate.core import (AggregateSettings, composition, purchase_cells,
                                ratio_of_means, weighted_mean)
from app.aggregate.indicators import DatasetContext, compute_indicators
from app.aggregate.service import aggregate_indicators
from app.ingest.missing import MissingBreakdown, MissingSpec
from app.ingest.naming import Identity
from app.ingest.registry import SOURCE_CREDIT, DatasetRegistry
from app.ingest.variable_list import Variable
from app.ingest.weights import resolve_weight
from app.regions.compare import SECTION_ORDER, compare_region, contrast_rows, itinerary
from app.regions.presets import preset_definitions

SPEC = MissingSpec(unknown=-98, not_applicable=-99)


def _schema(survey: str) -> dict:
    def var(name, choices=None):
        return {"name": name, "label": name, "var_type": "数値",
                "choices": choices or {},
                "missing": {"unknown": -98, "not_applicable": -99},
                "expanded_names": [name]}
    if survey == "A1":
        variables = [var("国籍･地域_c", {"1": "韓国", "2": "台湾"}),
                     var("泊数"), var("滞在日数"), var("C2"), var("C4"),
                     var("C1"), var("E1"), var("性年代"), var("FS1"),
                     var("A2_2"), var("F_g_P"), var("F_g"), var("F_a_P"),
                     var("F_a"), var("H1"), var("H2"), var("D1_pref_27"),
                     var("WEIGHT"), var("WEIGHT_H")]
        resolution = {v["name"]: {"weight_columns": [
            "WEIGHT_H" if v["name"] in ("H1", "H2") else "WEIGHT"],
            "phase": "A1", "ratio_column": None,
            "needs_confirmation": False, "note": ""} for v in variables}
    else:
        variables = [var("国籍･地域_c", {"1": "韓国", "2": "台湾"}),
                     var("泊数"), var("滞在日数"), var("E6"), var("E7"),
                     var("E5"), var("B1"), var("性年代"), var("FS1"),
                     var("F1_c"), var("F2_c"), var("C1_pref_27"),
                     var("C3_pref_27"), var("C4総額_pref_27"),
                     var("C4a_pref_27"), var("C4域間交通_pref_27"),
                     var("WEIGHT_PH1_CALIB"), var("WEIGHT_PH2_27"),
                     var("WEIGHT_PH2_RATIO_a"), var("WEIGHT_F1"),
                     var("WEIGHT_F2")]
        resolution = {v["name"]: {"weight_columns": ["WEIGHT_PH1_CALIB"],
                                  "phase": "B1第1相", "ratio_column": None,
                                  "needs_confirmation": False, "note": ""}
                      for v in variables}
    return {"variables": variables, "weight_resolution": resolution}


# 1. 金額-99未支出の分母・n_valid・欠損率・小標本判定の整合

def test_na_as_zero_denominator_n_valid_and_missing_rate():
    # 有効5件・未支出30件・不明1件。実際の分母は35件で小標本ではない
    df = pl.DataFrame({"amt": [1000.0] * 5 + [-99.0] * 30 + [-98.0],
                       "w": [1.0] * 36})
    cells = purchase_cells(df, "amt", SPEC, ["w"], AggregateSettings())
    for cell in (cells["mean_all"], cells["purchase_rate"]):
        assert cell.n_valid == 35
        assert cell.n_unspent == 30
        assert cell.n_not_applicable == 30
        assert cell.missing_rate == pytest.approx(1 / 36)
        assert "小標本警告" not in cell.flags
        assert "欠損率警告" not in cell.flags
    assert cells["purchase_rate"].n_matched == 5
    assert cells["purchase_rate"].value == pytest.approx(5 / 35)


def test_ranking_denominator_uses_actual_denominator_including_unspent():
    def indicators(amt):
        df = pl.DataFrame({"amt": amt, "w": [1.0] * len(amt)})
        cells = purchase_cells(df, "amt", SPEC, ["w"], AggregateSettings())
        return {"spending_by_category": {"accommodation": {
            "label": "宿泊費",
            "package_allocated": {k: c.to_dict() for k, c in cells.items()}}}}
    target = indicators([1000.0] * 5 + [-99.0] * 30 + [-98.0])
    comparison = indicators([1000.0] * 20 + [-99.0] * 15 + [-98.0])
    _, ranking = contrast_rows(target, comparison, AggregateSettings())
    entry = next(e for e in ranking
                 if e["key"] == "spending.accommodation.package_allocated.purchase_rate")
    assert entry["target_denominator_n"] == 35
    assert entry["comparison_denominator_n"] == 35
    assert entry["target_n_unspent"] == 30
    assert entry["target_n_matched"] == 5
    assert "rank" in entry  # 未支出を除いた5件では順位付け対象外にならない


# 2. B1 purchase_cells の比推定係数誤適用

def test_b1_purchase_rate_and_weighted_missing_exclude_ratio_coefficient():
    # 購入者10件(w_ph2=1, 係数100)・未支出10件(w_ph2=3, 係数0.01)・不明10件
    df = pl.DataFrame({
        "amt": [1000.0] * 10 + [-99.0] * 10 + [-98.0] * 10,
        "ph2": [1.0] * 10 + [3.0] * 10 + [1.0] * 10,
        "ratio": [100.0] * 10 + [0.01] * 10 + [100.0] * 10,
    })
    cells = purchase_cells(df, "amt", SPEC, ["ph2", "ratio"],
                           AggregateSettings(small_n_threshold=1),
                           denominator_weight_columns=["ph2"])
    # 購入率は係数なし: 10 / (10+30) = 0.25（係数込みだとほぼ1になる）
    assert cells["purchase_rate"].value == pytest.approx(0.25)
    assert cells["purchase_rate"].weight_columns == ["ph2"]
    # 全員平均・購入者単価の分子には係数が効く
    assert cells["mean_all"].value == pytest.approx(1000 * 10 * 100 / 40)
    assert cells["purchaser_unit_price"].value == pytest.approx(1000 * 100)
    # 加重欠損率は分母ウェイトのみ: 不明w=10 / 全体w=50
    assert cells["mean_all"].missing_rate_weighted == pytest.approx(0.2)
    assert cells["mean_all"].missing_rate == pytest.approx(10 / 30)
    # 購入者単価へ欠損率をコピーしたら警告フラグも同期する
    unit = cells["purchaser_unit_price"]
    assert unit.missing_rate == pytest.approx(10 / 30)
    assert unit.missing_rate_weighted == pytest.approx(0.2)
    assert "欠損率警告" in unit.flags
    assert unit.n_valid == 10 and unit.n_matched == 10
    assert unit.n_unspent == 10


# 3. group_by=prefecture の集計対象（B1第1相は訪問者、訪問率・第2相は全体）

def test_b1_group_df_phase1_visited_phase2_whole():
    n = 40
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * 10 + [2.0] * 30,
        "泊数": [2.0] * 10 + [10.0] * 30, "滞在日数": [3.0] * n,
        "E6": [1.0] * n, "E7": [1.0] * n, "E5": [1.0] * n, "B1": [1.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n,
        "F1_c": [1.0] * n, "F2_c": [1.0] * n,
        "C1_pref_27": [1.0] * 10 + [0.0] * 30,
        "C3_pref_27": [2.0] * n,
        "C4総額_pref_27": [10000.0] * 10 + [50000.0] * 30,
        "C4a_pref_27": [5000.0] * n, "C4域間交通_pref_27": [1000.0] * n,
        "WEIGHT_PH1_CALIB": [1.0] * n, "WEIGHT_PH2_27": [1.0] * n,
        "WEIGHT_PH2_RATIO_a": [1.0] * n,
        "WEIGHT_F1": [1.0] * n, "WEIGHT_F2": [1.0] * n,
    })
    visited = df.filter(df["C1_pref_27"] == 1)
    ctx = DatasetContext("B1", _schema("B1"))
    out = compute_indicators(ctx, df, AggregateSettings(), prefecture_no=27,
                             group_df=visited)
    # 第1相指標は当該県訪問者（10件）のみ。全国値にならない
    assert out["visitors"]["value"] == pytest.approx(10.0)
    assert out["avg_nights"]["value"] == pytest.approx(2.0)
    nationality = out["composition_nationality"]["items"]
    assert nationality[0]["cell"]["value"] == pytest.approx(1.0)  # 韓国100%
    # 訪問率・都道府県訪問者数は全体が分母
    assert out["visit_rate"]["value"] == pytest.approx(0.25)
    assert out["prefecture_visitors"]["value"] == pytest.approx(10.0)
    assert out["prefecture_visitors"]["n_valid"] == 40
    assert out["prefecture_visitors"]["n_matched"] == 10
    # 第2相支出は全体（第2相回答者）で集計する
    assert out["spending_total_per_person"]["value"] == pytest.approx(40000.0)


def test_a1_group_df_visit_rate_uses_whole():
    n = 40
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * n, "泊数": [5.0] * n, "滞在日数": [6.0] * n,
        "C2": [1.0] * n, "C4": [1.0] * n, "C1": [1.0] * n, "E1": [1.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n, "A2_2": ["KIX"] * n,
        "F_g_P": [100000.0] * n, "F_g": [80000.0] * n,
        "F_a_P": [30000.0] * n, "F_a": [20000.0] * n,
        "H1": [1.0] * n, "H2": [1.0] * n,
        "D1_pref_27": [1.0] * 10 + [0.0] * 30,
        "WEIGHT": [1.0] * n, "WEIGHT_H": [1.0] * n,
    })
    visited = df.filter(df["D1_pref_27"] == 1)
    ctx = DatasetContext("A1", _schema("A1"))
    out = compute_indicators(ctx, df, AggregateSettings(), prefecture_no=27,
                             group_df=visited)
    assert out["visitors"]["value"] == pytest.approx(10.0)
    assert out["visit_rate"]["value"] == pytest.approx(0.25)  # 訪問者内では1.0にならない


def _write_variable_list(path: Path, variables: list[str],
                         sheet_title: str = "変数リスト") -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_title
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号",
               "選択肢ラベル", "欠測値", ""])
    ws.append(["", "", "", "", "", "", "不明", "非該当"])
    for i, name in enumerate(variables, start=1):
        ws.append([i, name, name,
                   "文字列" if name == "FS1" or name.endswith("_code") else "数値",
                   None, None, -98, -99])
        if name == "国籍･地域_c":
            ws.append([None, None, None, None, 1, "韓国", None, None])
            ws.append([None, None, None, None, 2, "台湾", None, None])
    wb.save(path)


def test_service_b1_group_by_prefecture_note_and_values(tmp_path):
    expanded = []
    for template in ("C1_pref_X", "C3_pref_X", "C4総額_pref_X", "C4a_pref_X"):
        expanded += [template.replace("_pref_X", f"_pref_{i}") for i in range(1, 48)]
    expanded += [f"WEIGHT_PH2_{i}" for i in range(1, 48)]
    base_vars = ["国籍･地域_c", "泊数", "滞在日数", "E6", "E7", "E5", "B1",
                 "性年代", "FS1", "F1_c", "F2_c", "WEIGHT_PH1_CALIB",
                 "WEIGHT_PH2_RATIO_a", "WEIGHT_F1", "WEIGHT_F2"]
    variables = base_vars + ["C1_pref_X", "C3_pref_X", "C4総額_pref_X",
                             "C4a_pref_X", "WEIGHT_PH2_X"]
    xlsx = tmp_path / "variables.xlsx"
    _write_variable_list(xlsx, variables)
    columns = base_vars + expanded
    rows = []
    for i in range(40):
        visited = i < 10
        row = {c: 1 for c in columns}
        row.update({"国籍･地域_c": 1 if visited else 2,
                    "泊数": 2 if visited else 10, "滞在日数": 3,
                    "FS1": "KIX", "C1_pref_27": 1 if visited else 0,
                    "C3_pref_27": 2,
                    "C4総額_pref_27": 10000 if visited else 50000,
                    "C4a_pref_27": 5000})
        rows.append([row[c] for c in columns])
    csv_path = tmp_path / "data.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(columns)
        w.writerows(rows)
    registry = DatasetRegistry(tmp_path / "data_local")
    registry.ingest(csv_path, xlsx, Identity(
        survey="B1", year=2024, quarter=2, period_label="2024年4-6月期",
        release="2次速報", evidence=[]))
    result = aggregate_indicators(registry, ["B1_2024Q2"],
                                  group_by="prefecture")
    osaka = next(g for g in result["groups"] if g["group"]["key"] == "27")
    assert "第1相指標は当該都道府県訪問者のみ" in osaka["note"]
    assert osaka["indicators"]["visitors"]["value"] == pytest.approx(10.0)
    assert osaka["indicators"]["avg_nights"]["value"] == pytest.approx(2.0)
    assert osaka["indicators"]["visit_rate"]["value"] == pytest.approx(0.25)
    assert result["source_credit"] == "観光庁『インバウンド消費動向調査』個票データより算出"


# 4. ratio_of_means のフラグ継承・小標本再判定・分母定義

def test_ratio_of_means_inherits_denominator_flags_and_finalizes():
    df = pl.DataFrame({
        "amt": [10000.0] * 40,
        "nights": [5.0] * 5 + [-98.0] * 35,
        "w": [1.0] * 40,
    })
    cell = ratio_of_means(
        df, "amt", SPEC, "nights", SPEC, ["w"], AggregateSettings(),
        unit="円/人泊",
        denominator="1人当たり旅行支出（-99未支出を0円として含む全回答者平均）"
                    "÷平均泊数（有効回答平均）")
    assert cell.value == pytest.approx(2000.0)
    assert cell.n_valid == 5  # min(分子40, 分母5)
    assert "小標本警告" in cell.flags  # 分母側から継承
    assert "欠損率警告" in cell.flags
    assert cell.missing_rate == pytest.approx(35 / 40)  # 高い方
    assert "共通有効行に限定しない" in cell.denominator
    assert "分子の金額-99は未支出（0円）として分母に含める" in cell.note
    assert "欠損率は分子" in cell.note
    assert len(cell.flags) == len(set(cell.flags))


def test_ratio_of_means_suppress_mode():
    df = pl.DataFrame({
        "amt": [10000.0] * 40, "nights": [5.0] * 5 + [-98.0] * 35,
        "w": [1.0] * 40,
    })
    cell = ratio_of_means(df, "amt", SPEC, "nights", SPEC, ["w"],
                          AggregateSettings(small_n_mode="suppress"),
                          unit="円/人泊", denominator="平均同士の比")
    assert cell.value is None
    assert "表示抑制（標本不足）" in cell.flags
    assert len(cell.flags) == len(set(cell.flags))


def test_indicators_per_night_denominator_wording():
    n = 40
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * n, "泊数": [5.0] * n, "滞在日数": [6.0] * n,
        "C2": [1.0] * n, "C4": [1.0] * n, "C1": [1.0] * n, "E1": [1.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n, "A2_2": ["KIX"] * n,
        "F_g_P": [100000.0] * n, "F_g": [80000.0] * n,
        "F_a_P": [30000.0] * n, "F_a": [20000.0] * n,
        "H1": [1.0] * n, "H2": [1.0] * n, "D1_pref_27": [1.0] * n,
        "WEIGHT": [1.0] * n, "WEIGHT_H": [1.0] * n,
    })
    out = compute_indicators(DatasetContext("A1", _schema("A1")), df,
                             AggregateSettings())
    per_night = out["spending_per_night"]
    assert per_night["denominator"].startswith(
        "1人当たり旅行支出（-99未支出を0円として含む全回答者平均）÷平均泊数")
    assert "両方が有効" not in per_night["denominator"]
    assert "分子の金額-99は未支出（0円）として分母に含める" in per_night["note"]


# 5. 構成比の n_valid（分母）と n_matched（該当）の分離

def test_composition_n_valid_is_denominator_n_matched_is_category():
    df = pl.DataFrame({"c": [1.0] * 95 + [2.0] * 5, "w": [1.0] * 100})
    items = composition(df, "c", SPEC, ["w"], AggregateSettings(),
                        choices={"1": "韓国", "2": "台湾"})
    taiwan = items[1]["cell"]
    assert taiwan["n_valid"] == 100
    assert taiwan["n_matched"] == 5
    assert taiwan["value"] == pytest.approx(0.05)
    assert "小標本警告" in taiwan["flags"]  # 該当nで警告
    suppressed = composition(df, "c", SPEC, ["w"],
                             AggregateSettings(small_n_mode="suppress"),
                             choices={"1": "韓国", "2": "台湾"})
    assert suppressed[1]["cell"]["value"] is None
    assert "表示抑制（標本不足）" in suppressed[1]["cell"]["flags"]
    assert suppressed[0]["cell"]["value"] == pytest.approx(0.95)


def test_composition_ranking_eligibility_uses_denominator_n():
    def indicators(counts):
        values = [1.0] * counts[0] + [2.0] * counts[1]
        df = pl.DataFrame({"c": values, "w": [1.0] * len(values)})
        items = composition(df, "c", SPEC, ["w"], AggregateSettings(),
                            choices={"1": "韓国", "2": "台湾"})
        return {"composition_nationality": {"calculable": True, "items": items}}
    _, ranking = contrast_rows(indicators((95, 5)), indicators((50, 50)),
                               AggregateSettings())
    taiwan = next(e for e in ranking if e["key"] == "composition_nationality.2")
    assert taiwan["target_denominator_n"] == 100
    assert taiwan["target_n_matched"] == 5
    assert "rank" in taiwan  # 分母nが十分なら順位付け対象（警告フラグは付く）
    assert any("小標本警告" in f for f in taiwan["flags"])


# 6. 欠損率警告は非加重・加重のどちらか超過

def test_missing_warning_when_only_weighted_exceeds():
    df = pl.DataFrame({"x": [100.0] * 90 + [-98.0] * 10,
                       "w": [1.0] * 90 + [100.0] * 10})
    cell = weighted_mean(df, "x", SPEC, ["w"],
                         AggregateSettings(small_n_threshold=1))
    assert cell.missing_rate == pytest.approx(0.10)
    assert cell.missing_rate_weighted > 0.9
    assert "欠損率警告" in cell.flags


def test_missing_warning_when_only_unweighted_exceeds():
    df = pl.DataFrame({"x": [100.0] * 50 + [-98.0] * 50,
                       "w": [100.0] * 50 + [1.0] * 50})
    cell = weighted_mean(df, "x", SPEC, ["w"],
                         AggregateSettings(small_n_threshold=1))
    assert cell.missing_rate == pytest.approx(0.5)
    assert cell.missing_rate_weighted < 0.1
    assert "欠損率警告" in cell.flags


def test_missing_breakdown_warning_either_rate():
    breakdown = MissingBreakdown(n_total=100, n_valid=90, n_unknown=10,
                                 n_not_applicable=0, n_blank=0,
                                 missing_rate=0.10,
                                 missing_rate_weighted=0.50)
    assert breakdown.warning is True


# 7. 周遊構造

def _itinerary_df() -> pl.DataFrame:
    return pl.DataFrame({
        "D1_入国_code": ["2790005", "-99", "2710028"],
        "D1_1_code": ["2710028", "-98", "2710028"],
        "D1_2_code": ["2610001", "2710002", "2710028"],
        "D1_出国_code": ["2790005", "-1", "2710028"],
        "D1_入国_pref": [27.0, -99.0, 27.0],
        "D1_1_pref": [27.0, -98.0, 27.0],
        "D1_2_pref": [26.0, 27.0, 27.0],
        "D1_出国_pref": [27.0, -99.0, 27.0],
        "FS1": ["1", "-99", "1"],
        "A2_2": ["2", "-98", "2"],
        "WEIGHT": [3.0, 1.0, 100.0],
    })


_PLACES = [
    {"place_code": "2790005", "place_name": "関西空港", "prefecture_no": 27},
    {"place_code": "2710028", "place_name": "大阪市", "prefecture_no": 27},
    {"place_code": "2710002", "place_name": "堺市", "prefecture_no": 27},
    {"place_code": "2610001", "place_name": "京都市", "prefecture_no": 26},
    {"place_code": "2780008", "place_name": "りんくうタウン", "prefecture_no": 27},
]


def test_itinerary_prefecture_preset_internal_and_missing_codes():
    schema = _schema("A1")
    for v in schema["variables"]:
        if v["name"] == "FS1":
            v["choices"] = {"1": "関西国際空港"}
        if v["name"] == "A2_2":
            v["choices"] = {"2": "成田国際空港"}
    ctx = DatasetContext("A1", schema)
    definition = {"name": "大阪府", "prefecture_nos": [27], "places": [],
                  "exclude_place_codes": ["2790005"]}
    result = itinerary(_itinerary_df(), "A1", definition,
                       pl.Series([True, True, False]), _PLACES,
                       AggregateSettings(), ctx=ctx)
    # 都道府県プリセットでも県内スポットが地域内訳に計上される。
    # 除外コード（関西空港）・欠損コード・非対象行は数えない
    internal = {e["key"]: e for e in result["internal_places"]}
    assert set(internal) == {"2710028", "2710002"}
    assert internal["2710028"]["weighted"] == pytest.approx(3.0)
    assert internal["2710028"]["share_of_target"] == pytest.approx(0.75)
    assert internal["2710028"]["small_n"] is True
    assert {e["key"] for e in result["co_visited_places"]} == {"2610001"}
    # 出入国港は日本語ラベル化し、欠損コードを除く
    exit_ports = result["ports"]["exit_port"]
    assert [(e["key"], e["label"], e["n"]) for e in exit_ports] == [
        ("1", "関西国際空港", 1)]
    entry_ports = result["ports"]["entry_port"]
    assert [(e["key"], e["label"], e["n"]) for e in entry_ports] == [
        ("2", "成田国際空港", 1)]
    for store in (result["co_visited_places"], result["internal_places"],
                  result["ports"]["exit_port"]):
        for e in store:
            assert {"n", "weighted", "share_of_target", "small_n"} <= set(e)


def test_itinerary_exclude_subtracted_and_place_definition_co_visit():
    df = pl.DataFrame({
        "D1_入国_code": ["2790005"], "D1_1_code": ["2780008"],
        "D1_2_code": ["2710028"], "D1_出国_code": ["2790005"],
        "D1_入国_pref": [27.0], "D1_1_pref": [27.0],
        "D1_2_pref": [27.0], "D1_出国_pref": [27.0],
        "FS1": ["KIX"], "A2_2": ["KIX"], "WEIGHT": [1.0],
    })
    definition = {"name": "泉州", "prefecture_nos": [],
                  "places": [{"code": "2780008", "prefecture_no": 27},
                             {"code": "2790005", "prefecture_no": 27}],
                  "exclude_place_codes": ["2790005"]}
    result = itinerary(df, "A1", definition, pl.Series([True]), _PLACES,
                       AggregateSettings())
    # 除外コードは対象から差し引かれ、県内の他市は併訪先として残る
    assert {e["key"] for e in result["internal_places"]} == {"2780008"}
    assert "2710028" in {e["key"] for e in result["co_visited_places"]}


# 8. 対比表の日本語ラベル・セクション順・ランキング除外・群別フラグ

def _cell(value, unit="割合", flags=None, n_valid=100, n_matched=None):
    return {"value": value, "unit": unit, "denominator": "有効回答",
            "weight_columns": ["WEIGHT"], "n_total": n_valid,
            "n_valid": n_valid, "n_unknown": 0, "n_not_applicable": 0,
            "n_blank": 0, "n_unspent": 0, "n_matched": n_matched,
            "missing_rate": 0.0, "missing_rate_weighted": 0.0,
            "weighted_denominator": 1000.0, "sensitivity": None,
            "flags": flags or [], "note": ""}


def test_contrast_labels_sections_ranking_exclusions_and_group_flags():
    def indicators(visit, pkg_rate, travel_rate, top2):
        return {
            "satisfaction": {"calculable": True,
                             "distribution": [{"code": "1", "label": "大変満足",
                                               "cell": _cell(top2)}],
                             "top2_rate": _cell(top2),
                             "mean_score": _cell(2.0, unit="点")},
            "spending_by_category": {"accommodation": {
                "label": "宿泊費",
                "package_allocated": {
                    "mean_all": _cell(10000, unit="円/人"),
                    "purchase_rate": _cell(pkg_rate),
                    "purchaser_unit_price": _cell(20000, unit="円/購入者")},
                "travel_spending": {
                    "mean_all": _cell(9000, unit="円/人"),
                    "purchase_rate": _cell(travel_rate),
                    "purchaser_unit_price": _cell(18000, unit="円/購入者")}}},
            "visit_rate": _cell(visit),
            "avg_nights": _cell(5.0, unit="泊", flags=["小標本警告"]),
            "composition_nationality": {"calculable": True, "items": [
                {"code": "2", "label": "台湾", "cell": _cell(0.4)}]},
            "repeater_rate": _cell(0.5),
        }
    target = indicators(1.0, 0.8, 0.8, 0.9)
    comparison = indicators(0.2, 0.5, 0.5, 0.6)
    comparison["avg_nights"] = _cell(4.0, unit="泊", flags=["欠損率警告"])
    rows, ranking = contrast_rows(target, comparison, AggregateSettings())
    labels = [r["label"] for r in rows]
    assert "宿泊費（パッケージ配分後）・購入率" in labels
    assert "宿泊費（旅行中支出（配分前））・購入率" in labels
    assert "宿泊費（パッケージ配分後）・全員平均" in labels
    assert "宿泊費（パッケージ配分後）・購入者単価" in labels
    assert "訪日満足度・上位2区分計" in labels
    assert "訪日満足度・平均スコア（小さいほど高評価）" in labels
    assert not any(any(en in label for en in (
        "package_allocated", "travel_spending", "purchase_rate",
        "purchaser_unit_price", "mean_all", "satisfaction", "top2_rate",
        "mean_score")) for label in labels)
    # セクション順に固定され、各行に section が付く
    section_idx = [SECTION_ORDER.index(r["section"]) for r in rows]
    assert section_idx == sorted(section_idx)
    assert rows[0]["section"] == "基本概況"
    assert {r["section"] for r in rows} == set(SECTION_ORDER)
    # ランキングから対象地域自身の訪問率と配分前購入率を除外する
    ranking_keys = {e["key"] for e in ranking}
    assert "visit_rate" not in ranking_keys
    assert "spending.accommodation.travel_spending.purchase_rate" \
        not in ranking_keys
    assert "spending.accommodation.package_allocated.purchase_rate" \
        in ranking_keys
    # フラグは群を明示する
    nights = next(r for r in rows if r["key"] == "avg_nights")
    assert "対象：小標本警告" in nights["flags"]
    assert "比較：欠損率警告" in nights["flags"]


# 9. compare notes への補完注記転記

def test_compare_notes_include_imputation_note(tmp_path):
    variables = ["国籍･地域_c", "WEIGHT", "FS1", "D1_1_code", "D1_pref_27"]
    xlsx = tmp_path / "variables.xlsx"
    _write_variable_list(xlsx, variables, sheet_title="集計後（②欠測値補完後）")
    csv_path = tmp_path / "data.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(variables)
        for i in range(100):
            w.writerow([2 if i < 40 else 1, 1.0, "KIX",
                        "2780008" if i < 40 else "2710028", 1])
    registry = DatasetRegistry(tmp_path / "data_local")
    registry.ingest(csv_path, xlsx, Identity(
        survey="A1", year=2024, quarter=2, period_label="2024年4-6月期",
        release="2次速報", evidence=[]))
    senshu = next(d for d in preset_definitions() if d["id"] == "preset:senshu")
    result = compare_region(registry, ["A1_2024Q2"], senshu,
                            settings=AggregateSettings(small_n_threshold=10))
    assert any("A1_2024Q2" in note and "欠測値補完後" in note
               for note in result["notes"])
    assert result["source_credit"] == \
        "観光庁『インバウンド消費動向調査』個票データより算出"


# 10. weights.py の正規表現・交通費判定・出典表記

def test_weights_a1_question_regex_and_b1_transport():
    def var(name):
        return Variable(no=1, name=name, label="", var_type="数値")
    for name in ("F_a", "F_g_P", "F_e", "C4", "D1_1_code"):
        assert resolve_weight("A1", var(name)).phase == "A1", name
    assert resolve_weight("A1", var("FS1")).phase == "既定"
    assert resolve_weight("A1", var("滞在日数")).phase == "既定"
    for name in ("C4域間交通_pref_X", "C4域内交通_pref_X", "C4c_pref_X"):
        r = resolve_weight("B1", var(name))
        assert r.needs_confirmation is True, name
        assert r.ratio_column is None
    total = resolve_weight("B1", var("C4総額_pref_X"))
    assert total.needs_confirmation is False
    assert "比推定係数なし" in total.note
    accommodation = resolve_weight("B1", var("C4a_pref_X"))
    assert accommodation.ratio_column == "WEIGHT_PH2_RATIO_a"
    assert accommodation.needs_confirmation is False
    assert SOURCE_CREDIT == "観光庁『インバウンド消費動向調査』個票データより算出"


def test_group_df_empty_visited_does_not_crash():
    # 訪問者0件の都道府県でも第1相指標が算出不能として返り、落ちない
    n = 5
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * n, "泊数": [5.0] * n, "滞在日数": [6.0] * n,
        "E6": [1.0] * n, "E7": [1.0] * n, "E5": [1.0] * n, "B1": [1.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n,
        "F1_c": [1.0] * n, "F2_c": [1.0] * n,
        "C1_pref_27": [0.0] * n, "C3_pref_27": [-99.0] * n,
        "C4総額_pref_27": [-99.0] * n, "C4a_pref_27": [-99.0] * n,
        "C4域間交通_pref_27": [-99.0] * n,
        "WEIGHT_PH1_CALIB": [1.0] * n, "WEIGHT_PH2_27": [0.0] * n,
        "WEIGHT_PH2_RATIO_a": [1.0] * n,
        "WEIGHT_F1": [1.0] * n, "WEIGHT_F2": [1.0] * n,
    })
    out = compute_indicators(DatasetContext("B1", _schema("B1")), df,
                             AggregateSettings(), prefecture_no=27,
                             group_df=df.head(0))
    assert out["visitors"]["value"] == pytest.approx(0.0)
    assert out["visit_rate"]["value"] == pytest.approx(0.0)
    assert out["avg_nights"]["value"] is None
