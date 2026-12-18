"""Phase 4（人ベース・時系列）単体・APIテスト。合成データのみ、個票実データは使わない。"""
from __future__ import annotations

import csv
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.aggregate.core import AggregateSettings
from app.ingest.naming import Identity
from app.ingest.registry import SOURCE_CREDIT, DatasetRegistry
from app.people.segments import (PeopleError, analyze_person, axis_catalog,
                                 compare_people)
from app.timeseries.service import TimeSeriesError, analyze_timeseries


def _write_a1_xlsx(path: Path, variables: list[str],
                   nationality_choices: dict[int, str] | None = None) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "変数リスト"
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号",
               "選択肢ラベル", "欠測値", ""])
    ws.append(["", "", "", "", "", "", "不明", "非該当"])

    nat_choices = nationality_choices or {1: "韓国", 2: "台湾", 3: "香港"}
    choices_map: dict[str, dict[str, str]] = {
        "国籍･地域_c": {str(k): v for k, v in nat_choices.items()},
        "居住国･地域_c": {"1": "韓国", "2": "台湾", "3": "香港"},
        "性年代": {"1": "男性20代", "2": "女性20代", "3": "男性30代"},
        "C4": {"1": "観光・レジャー", "2": "商用"},
        "C1": {"1": "自分ひとり", "2": "家族・親族"},
        "C2": {"1": "初めて", "2": "2回目", "3": "3回目"},
        "E1": {"1": "団体ツアー", "2": "個人手配"},
        "J6_1": {"1": "10万米ドル未満", "2": "10万〜20万米ドル", "3": "20万米ドル以上", "-98": "不明"},
        "J6_2": {"1": "100万米ドル未満", "2": "100万米ドル以上", "-98": "不明"},
        "FS1": {"KIX": "関西国際空港", "NRT": "成田国際空港"},
        "A2_2": {"KIX": "関西国際空港", "NRT": "成田国際空港"},
        "H1": {"1": "大変満足", "2": "満足", "3": "やや満足", "4": "普通",
               "5": "やや不満", "6": "不満", "7": "大変不満"},
        "H2": {"1": "必ず来たい", "2": "来たい", "3": "やや来たい", "4": "何ともいえない"},
    }
    str_cols = {"FS1", "A2_2"}
    for i, name in enumerate(variables, start=1):
        vtype = "文字列" if name in str_cols else "数値"
        ws.append([i, name, name, vtype, None, None, -98, -99])
        for code, lbl in choices_map.get(name, {}).items():
            ws.append([None, None, None, None, code, lbl, None, None])
    wb.save(path)


def _write_b1_xlsx(path: Path, variables: list[str]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "変数リスト"
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号",
               "選択肢ラベル", "欠測値", ""])
    ws.append(["", "", "", "", "", "", "不明", "非該当"])
    choices_map = {
        "国籍･地域_c": {"1": "韓国", "2": "台湾"},
        "性年代": {"1": "男性20代", "2": "女性20代"},
        "E7": {"1": "観光・レジャー", "2": "商用"},
        "E5": {"1": "自分ひとり", "2": "家族・親族"},
        "E6": {"1": "初めて", "2": "2回目"},
        "B1": {"1": "団体ツアー", "2": "個人手配"},
        "FS1": {"KIX": "関西国際空港", "NRT": "成田国際空港"},
    }
    for i, name in enumerate(variables, start=1):
        vtype = "文字列" if name == "FS1" else "数値"
        ws.append([i, name, name, vtype, None, None, -98, -99])
        for code, lbl in choices_map.get(name, {}).items():
            ws.append([None, None, None, None, code, lbl, None, None])
    wb.save(path)


def _ingest_a1_dataset(
    registry: DatasetRegistry, tmp_path: Path,
    year: int, quarter: int, rows: list[dict],
    extra_cols: list[str] | None = None,
    nationality_choices: dict[int, str] | None = None,
) -> str:
    base_vars = [
        "国籍･地域_c", "居住国･地域_c", "性年代", "C4", "C1", "C2", "E1",
        "J6_1", "J6_2", "FS1", "A2_2", "泊数", "滞在日数",
        "F_g_P", "F_g", "F_a_P", "F_a", "F_b_P", "F_b",
        "F_e", "F_e1", "F_e2", "F_e5",
        "F_d_P", "F_d", "F_d1_P", "F_d1", "F_d2",
        "H1", "H2", "D1_pref_13", "D1_pref_26", "D1_pref_27",
        "WEIGHT", "WEIGHT_H",
    ]
    variables = base_vars + (extra_cols or [])
    tag = f"A1_{year}Q{quarter}"
    xlsx = tmp_path / f"{tag}.xlsx"
    csv_path = tmp_path / f"{tag}.csv"
    _write_a1_xlsx(xlsx, variables, nationality_choices=nationality_choices)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(variables)
        for r in rows:
            w.writerow([r.get(c, "") for c in variables])
    registry.ingest(csv_path, xlsx, Identity(
        survey="A1", year=year, quarter=quarter,
        period_label=None, release="2次速報", evidence=[],
    ))
    return tag


def _default_a1_row(overrides: dict | None = None, **kwargs) -> dict:
    base = {
        "国籍･地域_c": 2, "居住国･地域_c": 2, "性年代": 1, "C4": 1, "C1": 2,
        "C2": 2, "E1": 2, "J6_1": 3, "J6_2": 2, "FS1": "KIX", "A2_2": "KIX",
        "泊数": 5, "滞在日数": 6,
        "F_g_P": 200000, "F_g": 180000, "F_a_P": 60000, "F_a": 50000,
        "F_b_P": 40000, "F_b": 40000,
        "F_e": 50000, "F_e1": 10000, "F_e2": -99, "F_e5": 20000,
        "F_d_P": 15000, "F_d": 10000, "F_d1_P": 8000, "F_d1": 5000, "F_d2": 3000,
        "H1": 1, "H2": 1, "D1_pref_13": 0, "D1_pref_26": 1, "D1_pref_27": 1,
        "WEIGHT": 10.0, "WEIGHT_H": 10.0,
    }
    if overrides:
        base.update(overrides)
    base.update(kwargs)
    return base


def _ingest_b1_dataset(registry: DatasetRegistry, tmp_path: Path,
                       year: int = 2024, quarter: int = 2) -> str:
    base_vars = [
        "国籍･地域_c", "性年代", "E7", "E5", "E6", "B1", "FS1",
        "泊数", "滞在日数", "F1_c", "F2_c",
        "WEIGHT_PH1_CALIB", "WEIGHT_PH2_RATIO_a", "WEIGHT_F1", "WEIGHT_F2",
    ]
    templates = ["C1_pref_X", "C3_pref_X", "C4総額_pref_X", "C4a_pref_X", "WEIGHT_PH2_X"]
    expanded = []
    for t in templates:
        expanded += [t.replace("_pref_X", f"_pref_{i}") if "_pref_X" in t
                     else f"WEIGHT_PH2_{i}" for i in range(1, 48)]
    xlsx = tmp_path / f"B1_{year}Q{quarter}.xlsx"
    _write_b1_xlsx(xlsx, base_vars + templates)
    columns = base_vars + expanded
    csv_path = tmp_path / f"B1_{year}Q{quarter}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(columns)
        for i in range(40):
            row = {c: 0 for c in columns}
            is_tw = i < 25
            row.update({
                "国籍･地域_c": 2 if is_tw else 1,
                "性年代": 1, "E7": 1, "E5": 2, "E6": 2, "B1": 2, "FS1": "KIX",
                "泊数": 5 if is_tw else 3, "滞在日数": 6 if is_tw else 4,
                "F1_c": 1, "F2_c": 1,
                "WEIGHT_PH1_CALIB": 10.0, "WEIGHT_PH2_RATIO_a": 1.2,
                "WEIGHT_F1": 1.0, "WEIGHT_F2": 1.0,
                "C1_pref_27": 1 if is_tw else 0,
                "C1_pref_13": 1,
                "C3_pref_27": 3, "C4総額_pref_27": 60000, "C4a_pref_27": 20000,
                "WEIGHT_PH2_27": 5.0 if is_tw else 0.0,
            })
            w.writerow([row[c] for c in columns])
    registry.ingest(csv_path, xlsx, Identity(
        survey="B1", year=year, quarter=quarter,
        period_label=None, release="2次速報", evidence=[],
    ))
    return f"B1_{year}Q{quarter}"


# --- 1. 人ベース: 軸カタログ・複数軸セグメント・小標本 ---

def test_axis_catalog_a1_and_b1(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    _ingest_a1_dataset(reg, tmp_path, 2024, 2, [_default_a1_row() for _ in range(10)])
    _ingest_b1_dataset(reg, tmp_path, 2024, 2)

    cat_a1 = axis_catalog(reg, dataset_id="A1_2024Q2")
    assert cat_a1["source_credit"] == SOURCE_CREDIT
    axes_a1 = {a["key"]: a for a in cat_a1["axes"]}
    assert axes_a1["nationality"]["primary"] is True
    assert axes_a1["household_income"]["variable"] == "J6_1"
    assert axes_a1["net_financial_assets"]["variable"] == "J6_2"
    # 欠損コード -98 は選択肢から除外される
    inc_codes = [c["code"] for c in axes_a1["household_income"]["choices"]]
    assert inc_codes == ["1", "2", "3"]
    assert "-98" not in inc_codes
    assert all(a["available"] for a in axes_a1.values())

    cat_b1 = axis_catalog(reg, dataset_id="B1_2024Q2")
    axes_b1 = {a["key"]: a for a in cat_b1["axes"]}
    assert axes_b1["nationality"]["available"] is True
    for k in ("residence", "household_income", "net_financial_assets", "entry_port"):
        assert axes_b1[k]["available"] is False
        assert axes_b1[k]["unavailable_reason"] != ""


def test_people_multi_axis_segment_and_small_n_suppression(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    rows = (
        # 台湾 × リピーター(2回目) × 高年収(3): 10人（小標本）
        [_default_a1_row({"国籍･地域_c": 2}, C2=2, J6_1=3, F_g_P=300000, WEIGHT=5.0) for _ in range(10)]
        # 台湾 × 初来日(1): 35人
        + [_default_a1_row({"国籍･地域_c": 2}, C2=1, J6_1=1, F_g_P=150000, WEIGHT=10.0) for _ in range(35)]
        # 韓国 × リピーター(2回目): 35人
        + [_default_a1_row({"国籍･地域_c": 1}, C2=2, J6_1=2, F_g_P=100000, WEIGHT=10.0) for _ in range(35)]
    )
    _ingest_a1_dataset(reg, tmp_path, 2024, 2, rows)

    # 複数軸（台湾 × リピーター × 年収3）→ n=10 < 30 → 小標本警告
    res_warn = analyze_person(
        reg, ["A1_2024Q2"],
        segment={"nationality": [2], "visit_count": [2], "household_income": [3]},
        settings=AggregateSettings(small_n_threshold=30, small_n_mode="warn"),
    )
    assert res_warn["counts"]["n_segment"] == 10
    assert res_warn["counts"]["n_total"] == 80
    assert res_warn["indicators"]["spending_total_per_person"]["value"] == pytest.approx(300000.0)
    assert "小標本警告" in res_warn["indicators"]["spending_total_per_person"]["flags"]
    assert "台湾" in res_warn["segment"]["label"]
    assert "2回目" in res_warn["segment"]["label"]

    # 表示抑制モードでは値がNoneになり抑制フラグが付く
    res_supp = analyze_person(
        reg, ["A1_2024Q2"],
        segment={"nationality": [2], "visit_count": [2], "household_income": [3]},
        settings=AggregateSettings(small_n_threshold=30, small_n_mode="suppress"),
    )
    assert res_supp["indicators"]["spending_total_per_person"]["value"] is None
    assert "表示抑制（標本不足）" in res_supp["indicators"]["spending_total_per_person"]["flags"]


# --- 2. 人ベース: 品目別内訳（購入率・購入者単価・未支出-99分母・_P優先） ---

def test_people_item_breakdowns_unspent_denominator_and_package_allocated(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    # 台湾 40人:
    # F_e1(菓子類): 10人が 2000円(w=1), 20人が -99未支出(w=1), 5人が 0円(w=1), 5人が -98不明(w=1)
    #   有効分母(na_as_zero)=35人(w=35), 購入者=10人(w=10)
    #   購入率 = 10/35, 購入者単価 = 2000, 全員平均 = 20000/35, 欠損率 = 5/40 = 0.125 (>10% 欠損率警告)
    # F_d1_P(現地ツアー配分後)=10000 vs F_d1(配分前)=4000 → _P が主になる
    # F_d2(ゴルフ場、_Pなし)=3000 → F_d2 にフォールバック
    rows = []
    for i in range(40):
        fe1 = 2000 if i < 10 else (-99 if i < 30 else (0 if i < 35 else -98))
        rows.append(_default_a1_row(
            {"国籍･地域_c": 2}, WEIGHT=1.0, WEIGHT_H=2.0 if i < 20 else 1.0,
            F_e1=fe1, F_d1_P=10000, F_d1=4000, F_d2=3000,
            H1=1 if i < 20 else 7,
            D1_pref_27=1 if i < 30 else 0,
            D1_pref_26=1 if i < 10 else 0,
            D1_pref_13=1 if i < 20 else 0,
        ))
    _ingest_a1_dataset(reg, tmp_path, 2024, 2, rows)

    res = analyze_person(reg, ["A1_2024Q2"], segment={"nationality": [2]})
    assert res["shopping_items"]["calculable"] is True
    e1 = next(it for it in res["shopping_items"]["items"] if it["key"] == "e1")
    assert e1["calculable"] is True
    assert e1["purchase_rate"]["value"] == pytest.approx(10 / 35)
    assert e1["purchase_rate"]["n_valid"] == 35
    assert e1["purchase_rate"]["n_unspent"] == 20
    assert e1["purchase_rate"]["n_matched"] == 10
    assert e1["purchase_rate"]["missing_rate"] == pytest.approx(5 / 40)
    assert "欠損率警告" in e1["purchase_rate"]["flags"]
    assert "全回答者" in e1["purchase_rate"]["denominator"]
    assert e1["purchaser_unit_price"]["value"] == pytest.approx(2000.0)
    assert e1["purchaser_unit_price"]["n_valid"] == 10
    assert "購入者" in e1["purchaser_unit_price"]["denominator"]
    assert "欠損率警告" in e1["purchaser_unit_price"]["flags"]
    assert e1["mean_all"]["value"] == pytest.approx(20000 / 35)

    # 娯楽等サービス費: d1 は _P 優先、d2 は _P なしで raw フォールバック
    ent = {it["key"]: it for it in res["entertainment_items"]["items"]}
    assert ent["d1"]["variable"] == "F_d1_P"
    assert ent["d1"]["is_package_allocated"] is True
    assert ent["d1"]["mean_all"]["value"] == pytest.approx(10000.0)
    assert ent["d1"]["travel_spending"]["mean_all"]["value"] == pytest.approx(4000.0)
    assert ent["d2"]["variable"] == "F_d2"
    assert ent["d2"]["is_package_allocated"] is False
    assert ent["d2"]["mean_all"]["value"] == pytest.approx(3000.0)

    # 訪問先ランキング: 大阪(75%) > 東京(50%) > 京都(25%)
    dest = res["destination_ranking"]["items"]
    assert [d["prefecture"] for d in dest[:3]] == ["大阪府", "東京都", "京都府"]
    assert dest[0]["visit_rate"]["value"] == pytest.approx(0.75)
    assert dest[0]["rank"] == 1

    # 満足度 H1 は WEIGHT_H で加重: (1*40 + 7*20) / 60 = 3.0
    assert res["satisfaction"]["calculable"] is True
    assert res["satisfaction"]["mean_score"]["value"] == pytest.approx(3.0)
    assert res["satisfaction"]["mean_score"]["weight_columns"] == ["WEIGHT_H"]


def test_people_b1_scope_and_mixed_survey_rejection(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    _ingest_a1_dataset(reg, tmp_path, 2024, 2, [_default_a1_row() for _ in range(10)])
    _ingest_b1_dataset(reg, tmp_path, 2024, 2)

    # B1単体（都道府県未指定）: 訪問先ランキングは第1相で算出、買物・娯楽・満足度・支出は理由付き算出不能
    res_b1 = analyze_person(
        reg, ["B1_2024Q2"], segment={"nationality": [2]},
        settings=AggregateSettings(small_n_threshold=10),
    )
    assert res_b1["destination_ranking"]["calculable"] is True
    assert res_b1["destination_ranking"]["weight_phase"] == "B1第1相"
    assert res_b1["shopping_items"]["calculable"] is False
    assert res_b1["entertainment_items"]["calculable"] is False
    assert res_b1["satisfaction"]["calculable"] is False
    assert res_b1["revisit_intention"]["calculable"] is False
    assert res_b1["indicators"]["spending_total_per_person"]["value"] is None

    # B1で単一都道府県指定時は第2相支出が算出可能
    res_b1_pref = analyze_person(
        reg, ["B1_2024Q2"], segment={"nationality": [2]}, prefecture_no=27,
        settings=AggregateSettings(small_n_threshold=10),
    )
    assert res_b1_pref["indicators"]["spending_total_per_person"]["value"] == pytest.approx(60000.0)

    # 異種調査の合算は拒否
    with pytest.raises(PeopleError, match="調査種別が異なる"):
        analyze_person(reg, ["A1_2024Q2", "B1_2024Q2"])


# --- 3. 人ベース: セグメント間比較（差・比・構成比差pt・欠損率差・警告） ---

def test_people_compare_diff_ratio_share_pt_and_missing_diff(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    rows = []
    # セグメントA（台湾40人）: 支出20万, 菓子購入率80%（32人購入, 8人未支出）, 欠損0%, 大阪訪問率75%
    for i in range(40):
        rows.append(_default_a1_row(
            {"国籍･地域_c": 2}, F_g_P=200000, 泊数=5,
            F_e1=10000 if i < 32 else -99,
            D1_pref_27=1 if i < 30 else 0,
            WEIGHT=1.0,
        ))
    # セグメントB（韓国40人）: 支出10万, 菓子購入は20人購入, 10人未支出, 10人不明(-98, 欠損25%), 大阪訪問率25%
    for i in range(40):
        fe1 = 5000 if i < 20 else (-99 if i < 30 else -98)
        rows.append(_default_a1_row(
            {"国籍･地域_c": 1}, F_g_P=100000, 泊数=4,
            F_e1=fe1,
            D1_pref_27=1 if i < 10 else 0,
            WEIGHT=1.0,
        ))
    _ingest_a1_dataset(reg, tmp_path, 2024, 2, rows)

    cmp = compare_people(
        reg, ["A1_2024Q2"],
        segment_a={"nationality": [2]},
        segment_b={"nationality": [1]},
    )
    assert cmp["counts"] == {
        "n_total": 80, "n_target": 40, "n_comparison": 40,
        "n_overlap": 0, "exclusive": True,
    }
    spend = next(r for r in cmp["contrast"] if r["key"] == "spending_total_per_person")
    assert spend["diff"] == pytest.approx(100000.0)
    assert spend["ratio"] == pytest.approx(2.0)

    # 買物代品目対比: 菓子類購入率 A=32/40=0.80, B=20/30=0.6667 → +13.33pt、欠損率差 -25pt (>10%警告)
    e1_rate = next(
        r for r in cmp["shopping_contrast"]["rows"]
        if r["key"] == "shopping_item.e1.purchase_rate"
    )
    assert e1_rate["share_diff_points"] == pytest.approx((0.8 - 20 / 30) * 100)
    assert e1_rate["missing_rate_diff"] == pytest.approx(-0.25)
    assert "両群の欠損率差が大きい（解釈に注意）" in e1_rate["flags"]
    assert "比較：欠損率警告" in e1_rate["flags"]

    # 菓子類購入者単価: A=10000, B=5000 → 差+5000, 比2.0
    e1_unit = next(
        r for r in cmp["shopping_contrast"]["rows"]
        if r["key"] == "shopping_item.e1.purchaser_unit_price"
    )
    assert e1_unit["diff"] == pytest.approx(5000.0)
    assert e1_unit["ratio"] == pytest.approx(2.0)

    # 訪問先対比: 大阪 75% vs 25% → +50pt
    osaka = next(
        r for r in cmp["destination_contrast"]["rows"]
        if r["prefecture_no"] == 27
    )
    assert osaka["share_diff_points"] == pytest.approx(50.0)


# --- 4. 時系列: 現行2期（前年同期比不能・部分年・季節性注意） ---

def test_timeseries_two_periods_no_yoy_and_partial_year(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    _ingest_a1_dataset(
        reg, tmp_path, 2024, 2,
        [_default_a1_row(F_g_P=100000, WEIGHT=10.0) for _ in range(40)],
    )
    _ingest_a1_dataset(
        reg, tmp_path, 2024, 4,
        [_default_a1_row(F_g_P=120000, WEIGHT=10.0) for _ in range(40)],
    )

    res = analyze_timeseries(
        reg, ["A1_2024Q4", "A1_2024Q2"],  # 逆順で渡しても時系列昇順に並ぶ
        metrics=["visitors", "spending_total_per_person"],
    )
    assert [p["dataset_id"] for p in res["periods"]] == ["A1_2024Q2", "A1_2024Q4"]
    assert res["yoy_available"] is False
    assert "前年同期比は算出できません" in res["yoy_note"]

    spend = next(s for s in res["series"] if s["key"] == "spending_total_per_person")
    q2, q4 = spend["points"]
    assert q2["yoy"]["calculable"] is False
    assert q4["yoy"]["calculable"] is False
    assert q4["qoq"]["calculable"] is True
    assert q4["qoq"]["diff"] == pytest.approx(20000.0)
    assert q4["qoq"]["ratio"] == pytest.approx(1.2)
    # 季節性の注意書き＋非連続期の明示
    assert "季節性" in q4["qoq"]["note"]
    assert "連続" in q4["qoq"]["note"]

    # 2024年は2期のみ → 部分年として明示し暦年値は算出しない
    assert len(res["calendar_years"]) == 1
    cy = res["calendar_years"][0]
    assert cy["year"] == 2024
    assert cy["status"] == "partial"
    assert cy["is_complete_year"] is False
    assert cy["quarters_present"] == [2, 4]
    assert cy["missing_quarters"] == [1, 3]
    assert cy["metrics"] is None


# --- 5. 時系列: 前年同期比・4四半期暦年結合・欠損率推移 ---

def test_timeseries_yoy_complete_calendar_year_and_missing_trend(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    # 2024年4四半期（ウェイトが異なるため行結合の暦年平均 != 4期の単純平均）:
    # Q1: 40人, w=1, F_g_P=100000（うち2人不明 -98 → 欠損率5%）
    # Q2: 40人, w=3, F_g_P=200000（欠損0%）
    # Q3: 40人, w=2, F_g_P=150000（欠損0%）
    # Q4: 40人, w=4, F_g_P=250000（欠損0%）
    # 2025年2四半期（部分年）:
    # 2025Q1: 40人, w=1, F_g_P=125000（うち10人不明 -98 → 欠損率25%、前年同期差+20pt）
    # 2025Q2: 40人, w=3, F_g_P=220000（欠損0%）
    q1_2024 = [_default_a1_row(F_g_P=-98 if i < 2 else 100000, WEIGHT=1.0) for i in range(40)]
    q2_2024 = [_default_a1_row(F_g_P=200000, WEIGHT=3.0) for _ in range(40)]
    q3_2024 = [_default_a1_row(F_g_P=150000, WEIGHT=2.0) for _ in range(40)]
    q4_2024 = [_default_a1_row(F_g_P=250000, WEIGHT=4.0) for _ in range(40)]
    q1_2025 = [_default_a1_row(F_g_P=-98 if i < 10 else 125000, WEIGHT=1.0) for i in range(40)]
    q2_2025 = [_default_a1_row(F_g_P=220000, WEIGHT=3.0) for _ in range(40)]

    ds_ids = [
        _ingest_a1_dataset(reg, tmp_path, 2024, 1, q1_2024),
        _ingest_a1_dataset(reg, tmp_path, 2024, 2, q2_2024),
        _ingest_a1_dataset(reg, tmp_path, 2024, 3, q3_2024),
        _ingest_a1_dataset(reg, tmp_path, 2024, 4, q4_2024),
        _ingest_a1_dataset(reg, tmp_path, 2025, 1, q1_2025),
        _ingest_a1_dataset(reg, tmp_path, 2025, 2, q2_2025),
    ]
    res = analyze_timeseries(reg, ds_ids, metrics=["visitors", "spending_total_per_person"])
    assert res["yoy_available"] is True

    # 前年同期比: 2025Q1 vs 2024Q1 (125000 vs 100000 -> +25000, 1.25倍), 欠損率差+20pt警告
    spend = next(s for s in res["series"] if s["key"] == "spending_total_per_person")
    pt_2025q1 = next(p for p in spend["points"] if p["dataset_id"] == "A1_2025Q1")
    assert pt_2025q1["yoy"]["calculable"] is True
    assert pt_2025q1["yoy"]["baseline_dataset_id"] == "A1_2024Q1"
    assert pt_2025q1["yoy"]["diff"] == pytest.approx(25000.0)
    assert pt_2025q1["yoy"]["ratio"] == pytest.approx(1.25)
    assert pt_2025q1["yoy"]["missing_rate_diff"] == pytest.approx(0.20)
    assert "比較期との欠損率差が大きい（解釈に注意）" in pt_2025q1["yoy"]["flags"]

    # 欠損率推移: 2024Q1=5%, 2024Q2=0%, ..., 2025Q1=25%(warning=True, 前期差+25pt)
    mr_spend = next(t for t in res["missing_rate_trends"] if t["key"] == "spending_total_per_person")
    mr_map = {p["dataset_id"]: p for p in mr_spend["points"]}
    assert mr_map["A1_2024Q1"]["missing_rate"] == pytest.approx(0.05)
    assert mr_map["A1_2024Q1"]["warning"] is False
    assert mr_map["A1_2025Q1"]["missing_rate"] == pytest.approx(0.25)
    assert mr_map["A1_2025Q1"]["warning"] is True
    assert mr_map["A1_2025Q1"]["delta_points"] == pytest.approx(25.0)

    # 暦年集計: 2024年は4四半期行結合、2025年は部分年
    cy_map = {c["year"]: c for c in res["calendar_years"]}
    assert cy_map[2024]["status"] == "complete"
    assert cy_map[2024]["is_complete_year"] is True
    # 2024年結合加重平均: (38*1*100000 + 40*3*200000 + 40*2*150000 + 40*4*250000) / (38*1 + 40*3 + 40*2 + 40*4)
    expected_2024_mean = (38 * 100000 + 120 * 200000 + 80 * 150000 + 160 * 250000) / (38 + 120 + 80 + 160)
    assert cy_map[2024]["metrics"]["spending_total_per_person"]["value"] == pytest.approx(expected_2024_mean)
    assert cy_map[2024]["metrics"]["visitors"]["value"] == pytest.approx(40 * (1 + 3 + 2 + 4))
    assert cy_map[2025]["status"] == "partial"
    assert cy_map[2025]["metrics"] is None


# --- 6. 時系列: 区分変更への備え（共通区分にない項目を除外・注記） ---

def test_timeseries_category_change_exclusion_and_note(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    # 2024Q2は2区分（1:韓国, 2:台湾）、2025Q2は3区分（1:韓国, 2:台湾, 99:新設区分）
    rows_2024 = (
        [_default_a1_row({"国籍･地域_c": 1}, WEIGHT=1.0) for _ in range(20)]
        + [_default_a1_row({"国籍･地域_c": 2}, WEIGHT=1.0) for _ in range(20)]
    )
    rows_2025 = (
        [_default_a1_row({"国籍･地域_c": 1}, WEIGHT=1.0) for _ in range(15)]
        + [_default_a1_row({"国籍･地域_c": 2}, WEIGHT=1.0) for _ in range(15)]
        + [_default_a1_row({"国籍･地域_c": 99}, WEIGHT=1.0) for _ in range(10)]
    )
    _ingest_a1_dataset(reg, tmp_path, 2024, 2, rows_2024,
                       nationality_choices={1: "韓国", 2: "台湾"})
    _ingest_a1_dataset(reg, tmp_path, 2025, 2, rows_2025,
                       nationality_choices={1: "韓国", 2: "台湾", 99: "新設区分"})

    res = analyze_timeseries(
        reg, ["A1_2024Q2", "A1_2025Q2"],
        metrics=["visitors"],
        composition_axis="nationality",
    )
    comp = res["composition_series"]
    assert comp["calculable"] is True
    assert [c["code"] for c in comp["categories"]] == ["1", "2"]
    assert [e["code"] for e in comp["excluded_categories"]] == ["99"]
    assert any("共通しない" in n for n in res["category_change_notes"])


def test_timeseries_rejects_mixed_surveys(tmp_path):
    reg = DatasetRegistry(tmp_path / "data_local")
    _ingest_a1_dataset(reg, tmp_path, 2024, 2, [_default_a1_row() for _ in range(10)])
    _ingest_b1_dataset(reg, tmp_path, 2024, 2)
    with pytest.raises(TimeSeriesError, match="調査種別が異なる"):
        analyze_timeseries(reg, ["A1_2024Q2", "B1_2024Q2"])


# --- 7. APIルーター統合テスト ---

def test_people_and_timeseries_api_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    reg = DatasetRegistry(tmp_path / "data_local")
    _ingest_a1_dataset(
        reg, tmp_path, 2024, 2,
        [_default_a1_row({"国籍･地域_c": 2}, F_g_P=200000) for _ in range(35)]
        + [_default_a1_row({"国籍･地域_c": 1}, F_g_P=120000) for _ in range(35)],
    )
    _ingest_a1_dataset(
        reg, tmp_path, 2024, 4,
        [_default_a1_row({"国籍･地域_c": 2}, F_g_P=220000) for _ in range(35)]
        + [_default_a1_row({"国籍･地域_c": 1}, F_g_P=130000) for _ in range(35)],
    )
    from app.main import create_app
    app = create_app()
    app.state.registry = reg
    client = TestClient(app)

    # /api/people/axes
    axes_res = client.get("/api/people/axes", params={"dataset_id": "A1_2024Q2"})
    assert axes_res.status_code == 200
    assert axes_res.json()["source_credit"] == SOURCE_CREDIT

    # /api/people/profile
    prof_res = client.post("/api/people/profile", json={
        "dataset_ids": ["A1_2024Q2"],
        "segment": {"nationality": [2]},
    })
    assert prof_res.status_code == 200
    assert prof_res.json()["counts"]["n_segment"] == 35
    assert prof_res.json()["source_credit"] == SOURCE_CREDIT

    # /api/people/compare
    cmp_res = client.post("/api/people/compare", json={
        "dataset_ids": ["A1_2024Q2"],
        "segment_a": {"nationality": [2]},
        "segment_b": {"nationality": [1]},
    })
    assert cmp_res.status_code == 200
    assert cmp_res.json()["counts"]["exclusive"] is True

    # /api/timeseries/catalog
    cat_res = client.get("/api/timeseries/catalog", params={"survey": "A1"})
    assert cat_res.status_code == 200
    assert len(cat_res.json()["metrics"]) >= 10

    # /api/timeseries/analyze
    ts_res = client.post("/api/timeseries/analyze", json={
        "dataset_ids": ["A1_2024Q2", "A1_2024Q4"],
        "metrics": ["visitors", "spending_total_per_person"],
        "segment": {"nationality": [2]},
    })
    assert ts_res.status_code == 200
    body = ts_res.json()
    assert body["source_credit"] == SOURCE_CREDIT
    assert body["yoy_available"] is False
    assert len(body["periods"]) == 2

    # 未取り込みデータセットは 400
    bad = client.post("/api/timeseries/analyze", json={"dataset_ids": ["A1_2099Q1"]})
    assert bad.status_code == 400
