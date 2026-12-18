"""第2回レビュー対応の単体テスト。合成データのみ、個票実データは使わない。"""
import csv
from pathlib import Path

import openpyxl
import polars as pl
import pytest
from fastapi.testclient import TestClient

from app.aggregate.core import (AggregateSettings, composition, ratio_of_means)
from app.aggregate.indicators import DatasetContext, compute_indicators
from app.datastore import DataStore
from app.ingest.missing import MissingSpec
from app.ingest.naming import Identity
from app.ingest.registry import SOURCE_CREDIT, DatasetRegistry
from app.ingest.variable_list import Variable
from app.ingest.weights import resolve_weight
from app.models import ExportRequest, GlobalFilters
from app.regions.compare import compare_region, contrast_rows, itinerary
from app.regions.definitions import RegionError, is_single_prefecture_definition
from app.regions.presets import preset_definitions

SPEC = MissingSpec(unknown=-98, not_applicable=-99)


def _b1_schema() -> dict:
    def var(name, choices=None):
        return {"name": name, "label": name, "var_type": "数値",
                "choices": choices or {},
                "missing": {"unknown": -98, "not_applicable": -99},
                "expanded_names": [name]}
    variables = [
        var("国籍･地域_c", {"1": "韓国", "2": "台湾"}),
        var("泊数"), var("滞在日数"), var("E6"), var("E7"),
        var("E5"), var("B1"), var("性年代"), var("FS1"),
        var("F1_c"), var("F2_c"), var("C1_pref_27"),
        var("C3_pref_27"), var("C4総額_pref_27"),
        var("C4a_pref_27"), var("C4域間交通_pref_27"),
        var("WEIGHT_PH1_CALIB"), var("WEIGHT_PH2_27"),
        var("WEIGHT_PH2_RATIO_a"), var("WEIGHT_F1"), var("WEIGHT_F2"),
    ]
    resolution = {
        v["name"]: {"weight_columns": ["WEIGHT_PH1_CALIB"],
                    "phase": "B1第1相", "ratio_column": None,
                    "needs_confirmation": False, "note": ""}
        for v in variables
    }
    return {"variables": variables, "weight_resolution": resolution}


def _a1_schema() -> dict:
    def var(name, choices=None):
        return {"name": name, "label": name, "var_type": "数値",
                "choices": choices or {},
                "missing": {"unknown": -98, "not_applicable": -99},
                "expanded_names": [name]}
    variables = [
        var("国籍･地域_c", {"1": "韓国", "2": "台湾"}),
        var("泊数"), var("滞在日数"), var("C2"), var("C4"),
        var("C1"), var("E1"), var("性年代"), var("FS1"), var("A2_2"),
        var("F_g_P"), var("F_g"), var("F_a_P"), var("F_a"),
        var("H1"), var("H2"), var("D1_pref_27"),
        var("WEIGHT"), var("WEIGHT_H"),
    ]
    resolution = {
        v["name"]: {
            "weight_columns": ["WEIGHT_H" if v["name"] in ("H1", "H2") else "WEIGHT"],
            "phase": "A1", "ratio_column": None,
            "needs_confirmation": False, "note": "",
        }
        for v in variables
    }
    return {"variables": variables, "weight_resolution": resolution}


# 1. B1第2相非対象行（WEIGHT_PH2_{no} == 0 / None）の小標本判定・欠損率・非加重参考値

def test_b1_phase2_excludes_non_target_rows_for_small_n_and_missing_rate():
    # 非対象行50件（WEIGHT_PH2_27=0、支出=-99または空欄）＋第2相対象行5件
    n_non = 50
    n_ph2 = 5
    n = n_non + n_ph2
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * n,
        "泊数": [4.0] * n, "滞在日数": [5.0] * n,
        "E6": [1.0] * n, "E7": [1.0] * n, "E5": [1.0] * n, "B1": [1.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n,
        "F1_c": [1.0] * n, "F2_c": [1.0] * n,
        "C1_pref_27": [0.0] * n_non + [1.0] * n_ph2,
        "C3_pref_27": [-99.0] * 25 + [None] * 25 + [2.0] * n_ph2,
        "C4総額_pref_27": [-99.0] * 25 + [None] * 25 + [20000.0] * n_ph2,
        "C4a_pref_27": [-99.0] * 25 + [None] * 25 + [10000.0] * n_ph2,
        "C4域間交通_pref_27": [-99.0] * 25 + [None] * 25 + [2000.0] * n_ph2,
        "WEIGHT_PH1_CALIB": [1.0] * n,
        "WEIGHT_PH2_27": [0.0] * 25 + [None] * 25 + [2.0] * n_ph2,
        "WEIGHT_PH2_RATIO_a": [1.0] * n,
        "WEIGHT_F1": [1.0] * n, "WEIGHT_F2": [1.0] * n,
    })
    ctx = DatasetContext("B1", _b1_schema())
    out = compute_indicators(ctx, df, AggregateSettings(), prefecture_no=27)
    # 非対象行50件は第2相集計に含まれず、n_total=5・n_valid=5・小標本警告・欠損率0
    for key in ("spending_total_per_person", "avg_nights_prefecture",
                "spending_per_night"):
        assert out[key]["n_total"] == n_ph2, key
        assert out[key]["n_valid"] == n_ph2, key
        assert "小標本警告" in out[key]["flags"], key
        assert "欠損率警告" not in out[key]["flags"], key
    assert out["spending_total_per_person"]["value"] == pytest.approx(20000.0)
    acc = out["spending_by_category"]["accommodation"]
    assert acc["mean_all"]["n_total"] == n_ph2
    assert acc["mean_all"]["n_valid"] == n_ph2
    assert "小標本警告" in acc["mean_all"]["flags"]
    assert "欠損率警告" not in acc["mean_all"]["flags"]
    # 非加重（参考）でも非対象行に薄められない
    unweighted = compute_indicators(
        ctx, df, AggregateSettings(weighted=False), prefecture_no=27)
    assert unweighted["spending_total_per_person"]["value"] == pytest.approx(20000.0)


# 2. 市区町村・スポット定義でB1支出が算出不能になること

def _write_b1_variable_list(path: Path, variables: list[str]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "変数リスト"
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号",
               "選択肢ラベル", "欠測値", ""])
    ws.append(["", "", "", "", "", "", "不明", "非該当"])
    for i, name in enumerate(variables, start=1):
        vtype = "文字列" if name == "FS1" or name.endswith("_code") else "数値"
        ws.append([i, name, name, vtype, None, None, -98, -99])
        if name == "国籍･地域_c":
            ws.append([None, None, None, None, 1, "韓国", None, None])
            ws.append([None, None, None, None, 2, "台湾", None, None])
    wb.save(path)


def test_b1_compare_city_spot_definition_spending_not_calculable(tmp_path):
    base_vars = [
        "国籍･地域_c", "泊数", "滞在日数", "E6", "E7", "E5", "B1",
        "性年代", "FS1", "F1_c", "F2_c",
        "C1_入国_code", "C1_1_code", "C1_出国_code",
        "C1_入国_pref", "C1_1_pref", "C1_出国_pref",
        "WEIGHT_PH1_CALIB", "WEIGHT_PH2_RATIO_a", "WEIGHT_F1", "WEIGHT_F2",
    ]
    pref_templates = ["C1_pref_X", "C3_pref_X", "C4総額_pref_X",
                      "C4a_pref_X", "WEIGHT_PH2_X"]
    expanded = []
    for t in pref_templates:
        expanded += [t.replace("_pref_X", f"_pref_{i}") if "_pref_X" in t
                     else f"WEIGHT_PH2_{i}" for i in range(1, 48)]
    xlsx = tmp_path / "b1_vars.xlsx"
    _write_b1_variable_list(xlsx, base_vars + pref_templates)
    columns = base_vars + expanded
    rows = []
    for i in range(40):
        in_senshu = i < 15
        row = {c: 0 for c in columns}
        row.update({
            "国籍･地域_c": 2 if in_senshu else 1,
            "泊数": 4, "滞在日数": 5, "E6": 1, "E7": 1, "E5": 1, "B1": 1,
            "性年代": 1, "FS1": "KIX", "F1_c": 1, "F2_c": 1,
            "C1_入国_code": "2790005",
            "C1_1_code": "2780008" if in_senshu else "2710028",
            "C1_出国_code": "2790005",
            "C1_入国_pref": 27, "C1_1_pref": 27, "C1_出国_pref": 27,
            "WEIGHT_PH1_CALIB": 1.0, "WEIGHT_PH2_RATIO_a": 1.0,
            "WEIGHT_F1": 1.0, "WEIGHT_F2": 1.0,
            "C1_pref_27": 1, "C3_pref_27": 2,
            "C4総額_pref_27": 50000, "C4a_pref_27": 20000,
            "WEIGHT_PH2_27": 1.0,
        })
        rows.append([row[c] for c in columns])
    csv_path = tmp_path / "b1.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(columns)
        w.writerows(rows)
    registry = DatasetRegistry(tmp_path / "data_local")
    registry.ingest(csv_path, xlsx, Identity(
        survey="B1", year=2024, quarter=2, period_label="2024年4-6月期",
        release="2次速報", evidence=[]))

    senshu = next(d for d in preset_definitions() if d["id"] == "preset:senshu")
    osaka = next(d for d in preset_definitions() if d["id"] == "preset:prefecture:27")
    assert is_single_prefecture_definition(senshu) is False
    assert is_single_prefecture_definition(osaka) is True

    # 泉州地域（市区町村・スポット定義）では大阪府の第2相支出を誤算出せず算出不能とする
    res_senshu = compare_region(
        registry, ["B1_2024Q2"], senshu,
        settings=AggregateSettings(small_n_threshold=10))
    assert res_senshu["target_indicators"]["spending_total_per_person"]["value"] is None
    assert "算出不能" in res_senshu["target_indicators"]["spending_total_per_person"]["flags"]
    assert res_senshu["target_indicators"]["spending_by_category"]["calculable"] is False
    # calculable: False 行（費目別支出・満足度・再訪意向）が対比表へ理由付きで残る
    contrast_by_key = {r["key"]: r for r in res_senshu["contrast"]}
    for k in ("spending_by_category", "satisfaction", "revisit_intention"):
        assert k in contrast_by_key
        assert contrast_by_key[k]["target"]["value"] is None
        assert "算出不能" in contrast_by_key[k]["target"]["flags"]

    # 単一都道府県そのもの（大阪府プリセット）では第2相支出を算出できる
    res_osaka = compare_region(
        registry, ["B1_2024Q2"], osaka,
        settings=AggregateSettings(small_n_threshold=10))
    assert res_osaka["target_indicators"]["spending_total_per_person"]["value"] == \
        pytest.approx(50000.0)


# 3. 周遊構造: 域内除外・同一回答者重複除外・表示抑制・_code/_pref列名対応

def test_itinerary_excludes_internal_moves_deduplicates_and_suppresses():
    places = [
        {"place_code": "2710002", "place_name": "堺市", "prefecture_no": 27},
        {"place_code": "2710003", "place_name": "岸和田市", "prefecture_no": 27},
        {"place_code": "2610001", "place_name": "京都市", "prefecture_no": 26},
        {"place_code": "2710028", "place_name": "大阪市", "prefecture_no": 27},
    ]
    # 同一回答者が 京都市 -> 堺市 -> 岸和田市 -> 京都市 -> 堺市 -> 大阪市 と移動
    # 堺市->岸和田市は域内移動、京都市は堺市の前に2回出現するが1回に数える
    df = pl.DataFrame({
        "D1_1_code": ["2610001"],
        "D1_2_code": ["2710002"],
        "D1_3_code": ["2710003"],
        "D1_4_code": ["2610001"],
        "D1_5_code": ["2710002"],
        "D1_6_code": ["2710028"],
        "D1_1_pref": [26.0], "D1_2_pref": [27.0], "D1_3_pref": [27.0],
        "D1_4_pref": [26.0], "D1_5_pref": [27.0], "D1_6_pref": [27.0],
        "FS1": ["KIX"], "WEIGHT": [2.0],
    })
    definition = {
        "name": "堺・岸和田",
        "prefecture_nos": [],
        "places": [
            {"code": "2710002", "prefecture_no": 27},
            {"code": "2710003", "prefecture_no": 27},
        ],
        "exclude_place_codes": [],
    }
    warn = itinerary(df, "A1", definition, pl.Series([True]), places,
                     AggregateSettings(small_n_threshold=5, small_n_mode="warn"))
    prev_map = {e["key"]: e for e in warn["previous_places"]}
    next_map = {e["key"]: e for e in warn["next_places"]}
    # 域内（堺市・岸和田市）は前後訪問地へ混入しない
    assert "2710002" not in prev_map and "2710003" not in prev_map
    assert "2710002" not in next_map and "2710003" not in next_map
    # 京都市は同一回答者内で2回「前」に出るが1回計上となり割合は100%を超えない
    assert prev_map["2610001"]["n"] == 1
    assert prev_map["2610001"]["share_of_target"] == pytest.approx(1.0)
    assert set(next_map) == {"2610001", "2710028"}

    # small_n_mode="suppress" で weighted / share_of_target が表示抑制される
    supp = itinerary(df, "A1", definition, pl.Series([True]), places,
                     AggregateSettings(small_n_threshold=5, small_n_mode="suppress"))
    for key in ("previous_places", "next_places", "co_visited_places", "internal_places"):
        entry = supp[key][0]
        assert entry["suppressed"] is True
        assert entry["weighted"] is None
        assert entry["share_of_target"] is None
        assert "表示抑制（標本不足）" in entry["flags"]
    assert supp["ports"]["exit_port"][0]["suppressed"] is True
    assert supp["ports"]["exit_port"][0]["share_of_target"] is None


def test_itinerary_matches_pref_column_by_name_when_pref_slot_missing():
    # D1_1_pref が欠け、D1_2_pref のみ存在するデータでも列対応がずれない
    places = [
        {"place_code": "2710028", "place_name": "大阪市", "prefecture_no": 27},
        {"place_code": "2610001", "place_name": "京都市", "prefecture_no": 26},
    ]
    df = pl.DataFrame({
        "D1_1_code": ["2710028"],
        "D1_2_code": ["2610001"],
        # D1_1_pref を意図的に省略し、D1_2_pref だけ置く
        "D1_2_pref": [26.0],
        "WEIGHT": [1.0],
    })
    definition = {"name": "大阪府", "prefecture_nos": [27], "places": [],
                  "exclude_place_codes": []}
    res = itinerary(df, "A1", definition, pl.Series([True]), places,
                    AggregateSettings(small_n_threshold=1))
    # D1_1_code(大阪市=27) が誤って D1_2_pref(26) と紐づかず、地域内訳として計上される
    assert {e["key"] for e in res["internal_places"]} == {"2710028"}
    assert {e["key"] for e in res["co_visited_places"]} == {"2610001"}


# 4. weights.py の B1 C1_pref_X 分類

def test_weights_b1_c1_pref_x_is_phase1():
    c1 = resolve_weight("B1", Variable(no=1, name="C1_pref_X", label="訪問都道府県", var_type="数値"))
    assert c1.phase == "B1第1相"
    assert c1.weight_columns == ["WEIGHT_PH1_CALIB"]
    assert c1.ratio_column is None
    assert c1.needs_confirmation is False
    # C3・C4 は引き続き第2相
    c3 = resolve_weight("B1", Variable(no=2, name="C3_pref_X", label="都道府県別泊数", var_type="数値"))
    assert c3.phase == "B1第2相"
    assert c3.weight_columns == ["WEIGHT_PH2_{prefecture_no}"]


# 5. A1総額（F_g_P / F_g）の na_as_zero 統一

def test_a1_total_spending_na_as_zero():
    n = 40
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * n, "泊数": [5.0] * n, "滞在日数": [6.0] * n,
        "C2": [1.0] * n, "C4": [1.0] * n, "C1": [1.0] * n, "E1": [1.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n, "A2_2": ["KIX"] * n,
        # 20件が100000円、20件が-99（未支出=0円相当）→ 平均50000円、有効n=40、未支出n=20
        "F_g_P": [100000.0] * 20 + [-99.0] * 20,
        "F_g": [80000.0] * 20 + [-99.0] * 20,
        "F_a_P": [30000.0] * n, "F_a": [20000.0] * n,
        "H1": [1.0] * n, "H2": [1.0] * n, "D1_pref_27": [1.0] * n,
        "WEIGHT": [1.0] * n, "WEIGHT_H": [1.0] * n,
    })
    out = compute_indicators(DatasetContext("A1", _a1_schema()), df, AggregateSettings())
    assert out["spending_total_per_person"]["value"] == pytest.approx(50000.0)
    assert out["spending_total_per_person"]["n_valid"] == 40
    assert out["spending_total_per_person"]["n_unspent"] == 20
    assert out["spending_travel_per_person"]["value"] == pytest.approx(40000.0)
    assert out["spending_travel_per_person"]["n_valid"] == 40
    assert out["spending_travel_per_person"]["n_unspent"] == 20


# 6. ratio_of_means の欠損内訳整合・分母0算出不能フラグ、加重欠損率差、same_prefecture_other ガード

def test_ratio_of_means_denominator_missing_breakdown_and_zero_flag():
    # 分母のみ欠損が多い場合、n_unknown が分母側へ揃い、注記に両側の内訳が出る
    df = pl.DataFrame({
        "amt": [10000.0] * 40,
        "nights": [5.0] * 5 + [-98.0] * 35,
        "w": [1.0] * 40,
    })
    cell = ratio_of_means(df, "amt", SPEC, "nights", SPEC, ["w"],
                          AggregateSettings(), unit="円/人泊", denominator="比")
    assert cell.n_unknown == 35
    assert "分子内訳" in cell.note and "分母内訳" in cell.note

    # 全員日帰り（分母平均=0）では value=None かつ「算出不能」フラグが付く
    df_zero = pl.DataFrame({
        "amt": [10000.0] * 40, "nights": [0.0] * 40, "w": [1.0] * 40,
    })
    zero_cell = ratio_of_means(df_zero, "amt", SPEC, "nights", SPEC, ["w"],
                               AggregateSettings(), unit="円/人泊", denominator="比")
    assert zero_cell.value is None
    assert "算出不能" in zero_cell.flags
    assert "分母の平均が0" in zero_cell.note


def test_contrast_weighted_missing_rate_diff_triggers_flag():
    def cell(rate, w_rate):
        return {
            "value": 100.0, "unit": "円/人", "denominator": "有効回答",
            "weight_columns": ["WEIGHT"], "n_total": 100, "n_valid": 95,
            "n_unknown": 5, "n_not_applicable": 0, "n_blank": 0, "n_unspent": 0,
            "n_matched": None, "missing_rate": rate,
            "missing_rate_weighted": w_rate, "weighted_denominator": 100.0,
            "sensitivity": None, "flags": [], "note": "",
        }
    rows, _ = contrast_rows(
        {"spending_total_per_person": cell(0.05, 0.30)},
        {"spending_total_per_person": cell(0.02, 0.05)},
        AggregateSettings(),
    )
    row = rows[0]
    assert row["missing_rate_diff"] == pytest.approx(0.03)
    assert row["missing_rate_weighted_diff"] == pytest.approx(0.25)
    assert "両群の欠損率差が大きい（解釈に注意）" in row["flags"]


def test_same_prefecture_other_guard_for_whole_prefecture(tmp_path):
    variables = ["国籍･地域_c", "WEIGHT", "FS1", "D1_1_code", "D1_pref_27"]
    xlsx = tmp_path / "variables.xlsx"
    _write_b1_variable_list(xlsx, variables)
    csv_path = tmp_path / "data.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(variables)
        for _ in range(40):
            w.writerow([1, 1.0, "KIX", "2710028", 1])
    registry = DatasetRegistry(tmp_path / "data_local")
    registry.ingest(csv_path, xlsx, Identity(
        survey="A1", year=2024, quarter=2, period_label="2024年4-6月期",
        release="2次速報", evidence=[]))
    osaka = next(d for d in preset_definitions() if d["id"] == "preset:prefecture:27")
    with pytest.raises(RegionError):
        compare_region(registry, ["A1_2024Q2"], osaka,
                       comparison_mode="same_prefecture_other")


def test_composition_excludes_missing_codes_in_choices():
    df = pl.DataFrame({"c": [1.0, 1.0, -98.0, -99.0], "w": [1.0, 1.0, 1.0, 1.0]})
    items = composition(df, "c", SPEC, ["w"], AggregateSettings(small_n_threshold=1),
                        choices={"1": "韓国", "-98": "不明", "-99": "非該当"})
    assert [i["code"] for i in items] == ["1"]


# 7. 個別アップロード検証と旧CSV出力の出典表記

def test_upload_validation_and_period_label(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    xlsx = tmp_path / "variables.xlsx"
    _write_b1_variable_list(xlsx, ["国籍･地域_c", "WEIGHT"])
    csv_path = tmp_path / "data.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["国籍･地域_c", "WEIGHT"])
        w.writerow([1, 1.0])
    from app.main import create_app
    client = TestClient(create_app())

    def post(survey, year, quarter, release=None):
        data = {"survey": survey, "year": str(year), "quarter": str(quarter)}
        if release is not None:
            data["release"] = release
        with open(csv_path, "rb") as cf, open(xlsx, "rb") as xf:
            return client.post(
                "/api/ingest/upload",
                data=data,
                files={"csv_file": ("data.csv", cf, "text/csv"),
                       "xlsx_file": ("variables.xlsx", xf, "application/octet-stream")},
            )

    assert post("INVALID", 2024, 2).status_code == 400
    assert post("A1", 2024, 5).status_code == 400
    assert post("A1", 2024, 2, release="不正区分").status_code == 400
    ok = post("A1", 2024, 4, release="2次速報")
    assert ok.status_code == 200
    ident = ok.json()["report"]["identity"]
    assert ident["period_label"] == "2024年10-12月期"
    assert ident["release"] == "2次速報"


def test_legacy_export_csv_includes_source_credit(tmp_path):
    meta = tmp_path / "metadata"
    meta.mkdir()
    (meta / "inbound_survey_metadata.json").write_text("{}", encoding="utf-8")
    (meta / "places.json").write_text("{}", encoding="utf-8")
    (meta / "prefectures.json").write_text("{}", encoding="utf-8")
    store = DataStore(tmp_path)
    _, csv_text = store.export_csv(
        ExportRequest(report="timeseries", filters=GlobalFilters(), params={}))
    assert csv_text.startswith(f"# {SOURCE_CREDIT}")


def test_itinerary_overseas_port_place_does_not_crash():
    # 訪問地リストの海外港（都道府県番号50）・その他空港（99）を
    # 併訪都道府県として数えず、例外も出さない（B1実データ検証の不具合）
    df = pl.DataFrame({
        "C1_入国_code": ["5090001"], "C1_1_code": ["2710028"],
        "C1_出国_code": ["9999999"],
        "C1_入国_pref": [50.0], "C1_1_pref": [27.0], "C1_出国_pref": [99.0],
        "FS1": ["1"], "A2_2": ["1"], "WEIGHT_PH1_CALIB": [2.0],
    })
    places = [
        {"place_code": "5090001", "place_name": "釜山港", "prefecture_no": 50},
        {"place_code": "2710028", "place_name": "大阪市", "prefecture_no": 27},
        {"place_code": "9999999", "place_name": "その他海港", "prefecture_no": 99},
    ]
    definition = {"name": "大阪府", "prefecture_nos": [27], "places": [],
                  "exclude_place_codes": []}
    result = itinerary(df, "B1", definition, pl.Series([True]), places,
                       AggregateSettings())
    assert result["co_visited_prefectures"] == []
    assert {e["key"] for e in result["internal_places"]} == {"2710028"}
