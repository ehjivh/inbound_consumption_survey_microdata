"""Phase 3 地域定義と比較の単体テスト。合成データのみ、個票実データは使わない。

泉州プリセットの照合（V-03合成分）は、正本 src/preprocessor.py の定義
（SENSHU_PLACE_CODES 17件、関西空港2790005除外、is_kix、visited_osaka、
kix_only_no_senshu）を参照実装として再現し、件数一致を確認する。
"""
import csv
from pathlib import Path

import openpyxl
import polars as pl
import pytest
from fastapi.testclient import TestClient

from app.aggregate.core import AggregateSettings
from app.ingest.naming import Identity
from app.ingest.registry import DatasetRegistry
from app.regions.compare import compare_region, contrast_rows
from app.regions.definitions import RegionError, RegionStore, validate_definition
from app.regions.membership import region_mask
from app.regions.presets import SENSHU_PLACES, preset_definitions, target_se_rate

SENSHU_CODES = {c for c, _ in SENSHU_PLACES}


def _preset(region_id: str) -> dict:
    return next(d for d in preset_definitions() if d["id"] == region_id)


def _reference_flags(rows: list[dict]) -> dict[str, list[bool]]:
    """正本 preprocessor.py の派生列ロジックの参照実装。"""
    out = {"is_kix": [], "visited_osaka": [], "visited_senshu": [],
           "kix_only_no_senshu": []}
    for r in rows:
        is_kix = "KIX" in str(r["FS1"]).upper() or "関西" in str(r["FS1"])
        senshu = any(str(r[c]).strip() in SENSHU_CODES
                     for c in r if c.startswith("D1_") and c.endswith("_code"))
        out["is_kix"].append(is_kix)
        out["visited_osaka"].append(is_kix or r["D1_pref_27"] == 1)
        out["visited_senshu"].append(senshu)
        out["kix_only_no_senshu"].append(is_kix and not senshu)
    return out


def _synthetic_a1() -> tuple[pl.DataFrame, list[dict]]:
    rows = [
        # KIX利用・泉州訪問（りんくうタウン）
        {"FS1": "KIX", "D1_入国_code": "2790005", "D1_1_code": "2780008",
         "D1_出国_code": "2790005", "D1_pref_27": 1},
        # KIX利用・空港のみ（泉州未訪問）
        {"FS1": "KIX", "D1_入国_code": "2790005", "D1_1_code": "2710028",
         "D1_出国_code": "2790005", "D1_pref_27": 1},
        # 羽田利用・堺市訪問
        {"FS1": "HND", "D1_入国_code": "1310001", "D1_1_code": "2710002",
         "D1_出国_code": "1310001", "D1_pref_27": 1},
        # 関西表記・大阪市のみ
        {"FS1": "関西空港", "D1_入国_code": "2790005", "D1_1_code": "2710028",
         "D1_出国_code": "2790005", "D1_pref_27": 1},
        # 東京のみ
        {"FS1": "HND", "D1_入国_code": "1310001", "D1_1_code": "1310001",
         "D1_出国_code": "1310001", "D1_pref_27": 0},
        # 空欄・欠損コード混在
        {"FS1": "", "D1_入国_code": None, "D1_1_code": "-99",
         "D1_出国_code": None, "D1_pref_27": 0},
    ]
    return pl.DataFrame(rows), rows


def test_senshu_presets_match_reference_logic():
    df, rows = _synthetic_a1()
    ref = _reference_flags(rows)
    pairs = [("preset:kix_users", "is_kix"),
             ("preset:osaka_visitors", "visited_osaka"),
             ("preset:senshu", "visited_senshu"),
             ("preset:kix_only", "kix_only_no_senshu")]
    for region_id, key in pairs:
        mask = region_mask(df, "A1", _preset(region_id)).to_list()
        assert mask == ref[key], region_id
        assert sum(mask) == sum(ref[key])


def test_airport_only_passage_is_not_senshu_visit():
    df, _ = _synthetic_a1()
    mask = region_mask(df, "A1", _preset("preset:senshu")).to_list()
    # 2行目・4行目は関西空港コードのみで泉州コードがない
    assert mask == [True, False, True, False, False, False]


def test_exclude_place_codes_only_ignores_that_code():
    definition = validate_definition({
        "name": "大阪市＋空港除外", "places": [{"code": "2710028"},
                                              {"code": "2790005"}],
        "exclude_place_codes": ["2790005"]})
    df, _ = _synthetic_a1()
    mask = region_mask(df, "A1", definition).to_list()
    assert mask == [False, True, False, True, False, False]


def test_b1_membership_uses_c1_columns():
    df = pl.DataFrame({
        "FS1": ["KIX", "FUK"],
        "C1_入国_code": ["2790005", "4010001"],
        "C1_1_code": ["2710014", "4010001"],
        "C1_出国_code": ["2790005", "4010001"],
        "C1_pref_27": [1, 0], "C1_pref_40": [0, 1],
    })
    assert region_mask(df, "B1", _preset("preset:senshu")).to_list() == [True, False]
    assert region_mask(df, "B1", _preset("preset:prefecture:40")).to_list() == [False, True]


def test_presets_and_se_rate_classes():
    presets = preset_definitions()
    prefs = [d for d in presets if d["id"].startswith("preset:prefecture:")]
    assert len(prefs) == 47
    counts = {0.05: 0, 0.10: 0, 0.20: 0}
    for no in range(1, 48):
        counts[target_se_rate(no)] += 1
    assert counts == {0.05: 11, 0.10: 11, 0.20: 25}
    assert target_se_rate(27) == 0.05 and target_se_rate(30) == 0.20


def test_region_store_crud_and_preset_protection(tmp_path):
    store = RegionStore(tmp_path)
    created = store.create({"name": "和歌山県", "prefecture_nos": [30]})
    assert store.get(created["id"])["name"] == "和歌山県"
    updated = store.update(created["id"],
                           {"name": "和歌山県（改）", "prefecture_nos": [30, 29]})
    assert updated["prefecture_nos"] == [29, 30]
    # JSON保存・再読み込み
    assert RegionStore(tmp_path).get(created["id"])["name"] == "和歌山県（改）"
    store.delete(created["id"])
    assert store.get(created["id"]) is None
    with pytest.raises(RegionError):
        store.update("preset:senshu", {"name": "x", "prefecture_nos": [27]})
    with pytest.raises(RegionError):
        store.delete("preset:senshu")
    with pytest.raises(RegionError):
        validate_definition({"name": "空の定義"})
    with pytest.raises(RegionError):
        validate_definition({"name": "不正県", "prefecture_nos": [48]})


def _cell(value, n_valid=100, missing=0.0, unit="割合"):
    return {"value": value, "unit": unit, "denominator": "有効回答",
            "weight_columns": ["WEIGHT"], "n_total": n_valid, "n_valid": n_valid,
            "n_unknown": 0, "n_not_applicable": 0, "n_blank": 0,
            "missing_rate": missing, "missing_rate_weighted": missing,
            "weighted_denominator": 1000.0, "sensitivity": None,
            "flags": [], "note": ""}


def test_contrast_diff_ratio_and_feature_ranking():
    target = {
        "avg_nights": _cell(5.0, unit="泊"),
        "composition_nationality": {"calculable": True, "items": [
            {"code": "2", "label": "台湾", "cell": _cell(0.40)},
            {"code": "1", "label": "韓国", "cell": _cell(0.10)},
            {"code": "21", "label": "その他", "cell": _cell(0.50, n_valid=5)},
        ]},
    }
    comparison = {
        "avg_nights": _cell(4.0, unit="泊"),
        "composition_nationality": {"calculable": True, "items": [
            {"code": "2", "label": "台湾", "cell": _cell(0.20)},
            {"code": "1", "label": "韓国", "cell": _cell(0.30)},
            {"code": "21", "label": "その他", "cell": _cell(0.10, n_valid=5)},
        ]},
    }
    rows, ranking = contrast_rows(target, comparison, AggregateSettings())
    nights = next(r for r in rows if r["key"] == "avg_nights")
    assert nights["diff"] == pytest.approx(1.0)
    assert nights["ratio"] == pytest.approx(1.25)
    # 台湾+20pt、韓国-20ptが上位、その他は小標本で順位付け対象外として末尾
    assert [r["label"].split(": ")[1] for r in ranking[:2]] in (
        ["台湾", "韓国"], ["韓国", "台湾"])
    assert ranking[0]["share_diff_points"] == pytest.approx(20.0) or \
        ranking[0]["share_diff_points"] == pytest.approx(-20.0)
    assert ranking[-1]["label"].endswith("その他")
    assert "rank" not in ranking[-1]
    assert ranking[0]["target_n_valid"] == 100


# --- 取り込み済み合成データセットでの比較（排他性・周遊） ---

def _write_variable_list(path: Path, variables: list[str]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "変数リスト"
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号",
               "選択肢ラベル", "欠測値", ""])
    ws.append(["", "", "", "", "", "", "不明", "非該当"])
    for i, name in enumerate(variables, start=1):
        ws.append([i, name, name, "文字列" if name == "FS1" or name.endswith("_code")
                   else "数値", None, None, -98, -99])
        if name == "国籍･地域_c":
            ws.append([None, None, None, None, 1, "韓国", None, None])
            ws.append([None, None, None, None, 2, "台湾", None, None])
    places = wb.create_sheet("訪問地リスト")
    places.append(["都道府県番号", "都道府県名称", "訪問地コード", "訪問地名称"])
    for code, name in SENSHU_PLACES:
        places.append([27, "大阪府", code, name])
    places.append([27, "大阪府", "2790005", "関西空港"])
    places.append([27, "大阪府", "2710028", "大阪市"])
    places.append([26, "京都府", "2610001", "京都市"])
    wb.save(path)


def _ingest_synthetic(tmp_path: Path) -> DatasetRegistry:
    variables = ["国籍･地域_c", "泊数", "滞在日数", "C2", "C4", "C1", "E1",
                 "性年代", "FS1", "A2_2", "F_g_P", "F_g", "F_a_P", "F_a",
                 "H1", "H2", "WEIGHT", "WEIGHT_H",
                 "D1_入国_code", "D1_1_code", "D1_2_code", "D1_出国_code",
                 "D1_入国_pref", "D1_1_pref", "D1_2_pref", "D1_出国_pref",
                 "D1_pref_26", "D1_pref_27"]
    rows = []
    for i in range(40):  # 泉州訪問者（京都併訪）
        rows.append([2, 5, 6, 1, 1, 1, 1, 1, "KIX", "KIX", 200000, 180000,
                     50000, 50000, 1, 1, 100.0, 100.0,
                     "2790005", "2610001", "2780008", "2790005",
                     27, 26, 27, 27, 1, 1])
    for i in range(60):  # 大阪市のみ
        rows.append([1, 3, 4, 2, 1, 1, 1, 1, "KIX", "KIX", 150000, 140000,
                     40000, 40000, 2, 2, 100.0, 100.0,
                     "2790005", "2710028", None, "2790005",
                     27, 27, None, 27, 0, 1])
    csv_path = tmp_path / "synthetic.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(variables)
        w.writerows(rows)
    xlsx_path = tmp_path / "variables.xlsx"
    _write_variable_list(xlsx_path, variables)
    registry = DatasetRegistry(tmp_path / "data_local")
    identity = Identity(survey="A1", year=2024, quarter=2,
                        period_label="2024年4-6月期", release="2次速報",
                        evidence=[])
    registry.ingest(csv_path, xlsx_path, identity)
    return registry


def test_compare_outside_is_exclusive_and_itinerary(tmp_path):
    registry = _ingest_synthetic(tmp_path)
    result = compare_region(registry, ["A1_2024Q2"], _preset("preset:senshu"),
                            comparison_mode="outside",
                            settings=AggregateSettings(small_n_threshold=10))
    assert result["counts"] == {"n_total": 100, "n_target": 40,
                                "n_comparison": 60, "n_overlap": 0,
                                "exclusive": True}
    nights = next(r for r in result["contrast"] if r["key"] == "avg_nights")
    assert nights["target"]["value"] == pytest.approx(5.0)
    assert nights["comparison"]["value"] == pytest.approx(3.0)
    assert nights["diff"] == pytest.approx(2.0)
    # 特色ランキング: 国籍構成の差が最大級（合成データでは±100pt）で上位に入る
    taiwan = next(e for e in result["feature_ranking"]
                  if e["key"] == "composition_nationality.2")
    assert taiwan["share_diff_points"] == pytest.approx(100.0)
    assert taiwan["rank"] <= 3
    # 周遊: 京都市が併訪先、りんくうタウンが地域内訳
    co = {e["key"] for e in result["itinerary"]["co_visited_places"]}
    assert "2610001" in co
    internal = {e["key"] for e in result["itinerary"]["internal_places"]}
    assert internal == {"2780008"}
    assert result["source_credit"].startswith("観光庁")


def test_compare_modes(tmp_path):
    registry = _ingest_synthetic(tmp_path)
    settings = AggregateSettings(small_n_threshold=10)
    nationwide = compare_region(registry, ["A1_2024Q2"], _preset("preset:senshu"),
                                comparison_mode="nationwide", settings=settings)
    assert nationwide["counts"]["n_comparison"] == 100
    assert nationwide["counts"]["n_overlap"] == 40
    same_pref = compare_region(registry, ["A1_2024Q2"], _preset("preset:senshu"),
                               comparison_mode="same_prefecture_other",
                               settings=settings)
    # 大阪府訪問者のうち泉州以外 = 大阪市のみ60件
    assert same_pref["counts"]["n_comparison"] == 60
    assert same_pref["counts"]["exclusive"] is True
    other = compare_region(registry, ["A1_2024Q2"], _preset("preset:senshu"),
                           comparison_mode="other_region",
                           other_region=_preset("preset:prefecture:26"),
                           settings=settings)
    assert other["counts"]["n_comparison"] == 40  # 京都府訪問者
    with pytest.raises(RegionError):
        compare_region(registry, ["A1_2024Q2"], _preset("preset:kix_users"),
                       comparison_mode="same_prefecture_other", settings=settings)


def test_api_regions_crud_and_compare(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    registry = _ingest_synthetic(tmp_path)
    from app.main import create_app
    app = create_app()
    app.state.registry = registry
    app.state.region_store = RegionStore(tmp_path / "data_local")
    client = TestClient(app)
    listed = client.get("/api/regions").json()
    assert any(r["id"] == "preset:senshu" for r in listed["regions"])
    assert len(listed["prefectures"]) == 47
    created = client.post("/api/regions", json={
        "name": "泉州（複製）", "places": [{"code": "2780008", "name": "りんくうタウン",
                                           "prefecture_no": 27}],
        "exclude_place_codes": ["2790005"]})
    assert created.status_code == 201
    region_id = created.json()["id"]
    places = client.get("/api/regions/places", params={"q": "りんくう"}).json()
    assert places["places"][0]["place_code"] == "2780008"
    compared = client.post("/api/regions/compare", json={
        "dataset_ids": ["A1_2024Q2"], "target_id": "preset:senshu",
        "comparison_mode": "outside",
        "settings": {"small_n_threshold": 10}})
    assert compared.status_code == 200
    assert compared.json()["counts"]["n_target"] == 40
    exported = client.get(f"/api/regions/{region_id}/export").json()
    imported = client.post("/api/regions/import", json=exported)
    assert imported.status_code == 201
    assert imported.json()["id"] != region_id
    assert client.delete(f"/api/regions/{region_id}").status_code == 200
    assert client.delete("/api/regions/preset:senshu").status_code == 400
