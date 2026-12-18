"""Phase 2 集計エンジン単体テスト。合成データのみ、個票実データは使わない。"""
import csv
from pathlib import Path

import openpyxl
import polars as pl
import pytest
from fastapi.testclient import TestClient

from app.aggregate.core import (AggregateSettings, composition, purchase_cells,
                                ratio_of_sums, weighted_mean, weighted_share)
from app.aggregate.indicators import DatasetContext, compute_indicators
from app.aggregate.service import aggregate_indicators
from app.ingest.missing import MissingSpec
from app.ingest.naming import Identity
from app.ingest.registry import DatasetRegistry

SPEC = MissingSpec(unknown=-98, not_applicable=-99)


def test_weighted_mean_missing_breakdown_and_sensitivity():
    df = pl.DataFrame({"x": [100.0, 200.0, -98.0, -99.0, None, 0.0],
                       "w": [1.0, 3.0, 2.0, 5.0, 1.0, 1.0]})
    cell = weighted_mean(df, "x", SPEC, ["w"], AggregateSettings(small_n_threshold=1))
    # 有効: 100(w1),200(w3),0(w1) → (100+600+0)/5=140
    assert cell.value == pytest.approx(140.0)
    assert (cell.n_total, cell.n_valid, cell.n_unknown,
            cell.n_not_applicable, cell.n_blank) == (6, 3, 1, 1, 1)
    assert cell.missing_rate == pytest.approx(2 / 5)
    assert cell.missing_rate_weighted == pytest.approx(3 / 8)
    assert "欠損率警告" in cell.flags
    # 感度: 不明・空欄を0 → 700/(5+3)=87.5、平均補完は140
    assert cell.sensitivity["zero_imputed"] == pytest.approx(87.5)
    assert cell.sensitivity["mean_imputed"] == pytest.approx(140.0)


def test_unweighted_is_labeled_reference():
    df = pl.DataFrame({"x": [100.0, 300.0], "w": [1.0, 9.0]})
    cell = weighted_mean(df, "x", SPEC, ["w"],
                         AggregateSettings(weighted=False, small_n_threshold=1))
    assert cell.value == pytest.approx(200.0)
    assert "非加重（参考）" in cell.flags
    assert cell.weight_columns == []


def test_small_n_warn_and_suppress():
    df = pl.DataFrame({"x": [10.0, 20.0], "w": [1.0, 1.0]})
    warn = weighted_mean(df, "x", SPEC, ["w"], AggregateSettings())
    assert warn.value == pytest.approx(15.0) and "小標本警告" in warn.flags
    supp = weighted_mean(df, "x", SPEC, ["w"],
                         AggregateSettings(small_n_mode="suppress"))
    assert supp.value is None and "表示抑制（標本不足）" in supp.flags
    ok = weighted_mean(df, "x", SPEC, ["w"],
                       AggregateSettings(small_n_threshold=2,
                                         small_n_mode="suppress"))
    assert ok.value == pytest.approx(15.0)


def test_purchase_rate_unit_price_and_all_mean_differ():
    df = pl.DataFrame({"amt": [1000.0, 3000.0, 0.0, 0.0, -98.0],
                       "w": [1.0, 1.0, 2.0, 2.0, 10.0]})
    cells = purchase_cells(df, "amt", SPEC, ["w"],
                           AggregateSettings(small_n_threshold=1))
    # 購入率: 購入者w=2 / 有効w=6
    assert cells["purchase_rate"].value == pytest.approx(2 / 6)
    assert cells["purchase_rate"].denominator.startswith("全回答者")
    # 購入者単価: 4000/2、全員平均: 4000/6
    assert cells["purchaser_unit_price"].value == pytest.approx(2000.0)
    assert cells["mean_all"].value == pytest.approx(4000 / 6)
    assert cells["purchaser_unit_price"].n_valid == 2
    assert cells["purchaser_unit_price"].n_unknown == 1


def test_ratio_of_sums_per_night():
    df = pl.DataFrame({"amt": [10000.0, 6000.0, -98.0],
                       "nights": [2.0, 3.0, 1.0], "w": [1.0, 1.0, 1.0]})
    cell = ratio_of_sums(df, "amt", SPEC, "nights", SPEC, ["w"],
                         AggregateSettings(small_n_threshold=1),
                         unit="円/人泊", denominator="両方有効")
    assert cell.value == pytest.approx(16000 / 5)


def test_composition_shares_sum_to_one():
    df = pl.DataFrame({"c": [1.0, 1.0, 2.0, -98.0], "w": [1.0, 3.0, 4.0, 9.0]})
    items = composition(df, "c", SPEC, ["w"],
                        AggregateSettings(small_n_threshold=1),
                        choices={"1": "韓国", "2": "台湾"})
    assert [i["label"] for i in items] == ["韓国", "台湾"]
    assert sum(i["cell"]["value"] for i in items) == pytest.approx(1.0)
    assert items[0]["cell"]["value"] == pytest.approx(0.5)


def _schema(survey: str) -> dict:
    """schema.json 相当の合成スキーマ（変数リスト実物の構造を模す）。"""
    def var(name, label=""):
        return {"name": name, "label": label or name, "var_type": "数値",
                "choices": {}, "missing": {"unknown": -98, "not_applicable": -99},
                "expanded_names": [name]}
    if survey == "A1":
        variables = [var("国籍･地域_c"), var("泊数"), var("滞在日数"),
                     var("C2"), var("C4"), var("C1"), var("E1"), var("性年代"),
                     var("FS1"), var("A2_2"), var("F_g_P"), var("F_g"),
                     var("F_a_P"), var("F_a"), var("H1"), var("H2"),
                     var("WEIGHT"), var("WEIGHT_H")]
        variables[0]["choices"] = {"1": "韓国", "2": "台湾"}
        resolution = {v["name"]: {"weight_columns": ["WEIGHT_H" if v["name"] in
                                  ("H1", "H2") else "WEIGHT"],
                                  "phase": "A1", "ratio_column": None,
                                  "needs_confirmation": False, "note": ""}
                      for v in variables}
    else:
        variables = [var("国籍･地域_c"), var("泊数"), var("滞在日数"),
                     var("E6"), var("E7"), var("E5"), var("B1"), var("性年代"),
                     var("FS1"), var("F1_c"), var("F2_c"),
                     var("C1_pref_27"), var("C3_pref_27"), var("C4総額_pref_27"),
                     var("C4a_pref_27"), var("C4域間交通_pref_27"),
                     var("WEIGHT_PH1_CALIB"), var("WEIGHT_PH2_27"),
                     var("WEIGHT_PH2_RATIO_a"), var("WEIGHT_F1"), var("WEIGHT_F2")]
        resolution = {v["name"]: {"weight_columns": ["WEIGHT_PH1_CALIB"],
                                  "phase": "B1第1相", "ratio_column": None,
                                  "needs_confirmation": False, "note": ""}
                      for v in variables}
    return {"variables": variables, "weight_resolution": resolution}


def test_indicators_a1_satisfaction_uses_weight_h():
    n = 40
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * 20 + [2.0] * 20, "泊数": [5.0] * n,
        "滞在日数": [6.0] * n, "C2": [1.0] * 10 + [2.0] * 30,
        "C4": [1.0] * n, "C1": [1.0] * n, "E1": [3.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n, "A2_2": ["KIX"] * n,
        "F_g_P": [100000.0] * n, "F_g": [80000.0] * n,
        "F_a_P": [30000.0] * n, "F_a": [20000.0] * n,
        "H1": [1.0] * 20 + [7.0] * 20, "H2": [2.0] * n,
        "WEIGHT": [1.0] * n, "WEIGHT_H": [3.0] * 20 + [1.0] * 20,
    })
    ctx = DatasetContext("A1", _schema("A1"))
    out = compute_indicators(ctx, df, AggregateSettings())
    assert out["visitors"]["value"] == pytest.approx(40.0)
    assert out["spending_total_per_person"]["value"] == pytest.approx(100000.0)
    assert out["spending_per_night"]["value"] == pytest.approx(20000.0)
    assert out["repeater_rate"]["value"] == pytest.approx(0.75)
    # 満足度はWEIGHT_H: (1*60+7*20)/80=2.5
    assert out["satisfaction"]["mean_score"]["value"] == pytest.approx(2.5)
    assert out["satisfaction"]["mean_score"]["weight_columns"] == ["WEIGHT_H"]
    assert out["visit_rate"]["value"] is None  # 地域未指定は理由つき算出不能
    assert "算出不能" in out["visit_rate"]["flags"]


def test_indicators_b1_prefecture_ratio_coefficient():
    n = 40
    df = pl.DataFrame({
        "国籍･地域_c": [1.0] * n, "泊数": [5.0] * n, "滞在日数": [6.0] * n,
        "E6": [2.0] * n, "E7": [1.0] * n, "E5": [1.0] * n, "B1": [3.0] * n,
        "性年代": [1.0] * n, "FS1": ["KIX"] * n,
        "F1_c": [1.0] * n, "F2_c": [1.0] * n,
        "C1_pref_27": [1.0] * 10 + [0.0] * 30,
        "C3_pref_27": [2.0] * n, "C4総額_pref_27": [50000.0] * n,
        "C4a_pref_27": [10000.0] * n, "C4域間交通_pref_27": [5000.0] * n,
        "WEIGHT_PH1_CALIB": [2.0] * n, "WEIGHT_PH2_27": [4.0] * n,
        "WEIGHT_PH2_RATIO_a": [1.5] * n,
        "WEIGHT_F1": [1.0] * n, "WEIGHT_F2": [1.0] * n,
    })
    ctx = DatasetContext("B1", _schema("B1"))
    out = compute_indicators(ctx, df, AggregateSettings(), prefecture_no=27)
    assert out["visit_rate"]["value"] == pytest.approx(0.25)  # 第1相
    assert out["prefecture_visitors"]["value"] == pytest.approx(20.0)
    assert out["spending_total_per_person"]["value"] == pytest.approx(50000.0)
    acc = out["spending_by_category"]["accommodation"]
    # 分子: 10000*4*1.5*n、分母: 4*n → 15000（比推定係数が効く）
    assert acc["mean_all"]["value"] == pytest.approx(15000.0)
    assert acc["mean_all"]["weight_columns"] == ["WEIGHT_PH2_27", "WEIGHT_PH2_RATIO_a"]
    transport = out["spending_by_category"]["transport_inter"]
    assert transport["mean_all"]["value"] == pytest.approx(5000.0)
    # 都道府県間交通費は公表でも都道府県別配分なし（B1実データ検証で確定）
    assert any("全国別掲" in f for f in transport["mean_all"]["flags"])
    assert out["satisfaction"]["calculable"] is False


def _make_ingest_files(tmp_path: Path) -> tuple[Path, Path]:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号", "選択肢ラベル",
               "欠測値", None])
    ws.append([None] * 6 + ["不明", "非該当"])
    rows = [
        [1, "国籍･地域_c", "国籍・地域", "カテゴリ", None, None, None, None],
        [None, None, None, None, 1, "韓国", None, None],
        [None, None, None, None, 2, "台湾", None, None],
        [2, "泊数", "泊数", "数値", None, None, -98, None],
        [3, "滞在日数", "滞在日数", "数値", None, None, None, None],
        [4, "F_g_P", "総額（配分後）", "数値", None, None, -98, -99],
        [5, "WEIGHT", "ウェイト", "数値", None, None, None, None],
    ]
    for r in rows:
        ws.append(r)
    xlsx = tmp_path / "variables.xlsx"
    wb.save(xlsx)
    csv_path = tmp_path / "data.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["国籍･地域_c", "泊数", "滞在日数", "F_g_P", "WEIGHT"])
        for i in range(40):
            w.writerow([1 if i < 20 else 2, 5, 6, 100000 if i < 20 else 200000, 1.0])
    return csv_path, xlsx


def test_service_group_by_nationality_and_filter(tmp_path):
    registry = DatasetRegistry(tmp_path / "data_local")
    csv_path, xlsx = _make_ingest_files(tmp_path)
    registry.ingest(csv_path, xlsx, Identity(survey="A1", year=2024, quarter=2,
                                            period_label=None, release=None,
                                            evidence=[]))
    result = aggregate_indicators(registry, ["A1_2024Q2"], group_by="nationality")
    assert result["source_credit"].startswith("観光庁")
    labels = {g["group"]["label"]: g for g in result["groups"]}
    assert labels["韓国"]["indicators"]["spending_total_per_person"]["value"] == \
        pytest.approx(100000.0)
    assert labels["台湾"]["indicators"]["spending_total_per_person"]["value"] == \
        pytest.approx(200000.0)
    filtered = aggregate_indicators(registry, ["A1_2024Q2"],
                                    filters={"nationality": [2]})
    assert filtered["groups"][0]["indicators"]["visitors"]["value"] == \
        pytest.approx(20.0)


def test_api_indicators_and_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    registry = DatasetRegistry(tmp_path / "data_local")
    csv_path, xlsx = _make_ingest_files(tmp_path)
    registry.ingest(csv_path, xlsx, Identity(survey="A1", year=2024, quarter=2,
                                            period_label=None, release=None,
                                            evidence=[]))
    from app.main import create_app
    client = TestClient(create_app())
    res = client.post("/api/aggregate/indicators",
                      json={"dataset_ids": ["A1_2024Q2"], "group_by": "nationality"})
    assert res.status_code == 200
    assert res.json()["weighted_label"] == "ウェイトバック集計"
    cat = client.get("/api/aggregate/catalog", params={"survey": "B1"})
    assert cat.status_code == 200
    assert any(not i["calculable"] for i in cat.json()["indicators"])
    # 既存APIが壊れていない
    assert client.get("/api/system/status").status_code == 200


def test_amount_na_is_unspent_zero_in_denominator():
    # V-02で確認した定義: 金額の-99は未支出として分母に含める
    df = pl.DataFrame({"amt": [1000.0, -99.0, -99.0, -98.0],
                       "w": [1.0, 1.0, 2.0, 9.0]})
    cells = purchase_cells(df, "amt", SPEC, ["w"],
                           AggregateSettings(small_n_threshold=1))
    assert cells["mean_all"].value == pytest.approx(1000 / 4)
    assert cells["purchase_rate"].value == pytest.approx(1 / 4)
    assert cells["mean_all"].n_not_applicable == 2  # 内訳件数は保持
