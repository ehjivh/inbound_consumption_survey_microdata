"""Phase 5 単体・統合テスト（V-04〜V-07・設定永続化・CSV出典強制・ドリルダウン安全化）。

すべて合成データのみを使用し、個票実データは使用しない。
"""
from __future__ import annotations

import csv
import io
import json
import os
import time
from pathlib import Path

import openpyxl
import polars as pl
import pytest
from fastapi.testclient import TestClient

from app.aggregate.core import AggregateSettings
from app.datastore import DRILLDOWN_MAX_LIMIT, DataStore
from app.export_csv import SUPPRESSED_FLAG, build_cells_csv
from app.ingest.naming import Identity
from app.ingest.registry import SOURCE_CREDIT, DatasetRegistry
from app.main import create_app
from app.models import DrilldownRequest, ExportRequest, GlobalFilters
from app.regions.compare import compare_region
from app.regions.presets import preset_definitions
from app.settings import SettingsError, SettingsStore, default_settings


# ---------------------------------------------------------------------------
# 合成データ生成ヘルパ
# ---------------------------------------------------------------------------

def _write_a1_xlsx(path: Path, variables: list[str]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "変数リスト"
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢番号",
               "選択肢ラベル", "欠測値", ""])
    ws.append(["", "", "", "", "", "", "不明", "非該当"])
    choices_map = {
        "国籍･地域_c": {"1": "韓国", "2": "台湾", "3": "香港"},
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
    for i, name in enumerate(variables, start=1):
        vtype = "文字列" if name in ("FS1", "A2_2") or name.endswith("_code") else "数値"
        ws.append([i, name, name, vtype, None, None, -98, -99])
        for code, lbl in choices_map.get(name, {}).items():
            ws.append([None, None, None, None, code, lbl, None, None])
    places = wb.create_sheet("訪問地リスト")
    places.append(["都道府県番号", "都道府県名称", "訪問地コード", "訪問地名称"])
    places.append([27, "大阪府", "2780008", "りんくうタウン"])
    places.append([27, "大阪府", "2710028", "大阪市"])
    places.append([26, "京都府", "2610001", "京都市"])
    wb.save(path)


def _ingest_a1(reg: DatasetRegistry, tmp_path: Path, year: int, quarter: int,
               rows: list[dict], missing_threshold: float = 0.10) -> str:
    variables = [
        "国籍･地域_c", "性年代", "C4", "C1", "C2", "E1", "FS1", "A2_2",
        "泊数", "滞在日数", "F_g_P", "F_g", "F_a_P", "F_a", "H1", "H2",
        "D1_入国_code", "D1_1_code", "D1_出国_code",
        "D1_入国_pref", "D1_1_pref", "D1_出国_pref",
        "D1_pref_26", "D1_pref_27", "WEIGHT", "WEIGHT_H",
    ]
    tag = f"A1_{year}Q{quarter}"
    xlsx = tmp_path / f"{tag}_vars.xlsx"
    csv_path = tmp_path / f"{tag}_data.csv"
    _write_a1_xlsx(xlsx, variables)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(variables)
        for r in rows:
            w.writerow([r.get(c, "") for c in variables])
    reg.ingest(
        csv_path, xlsx,
        Identity(survey="A1", year=year, quarter=quarter,
                 period_label=None, release="2次速報", evidence=[]),
        missing_threshold=missing_threshold,
    )
    return tag


def _a1_row(**overrides) -> dict:
    row = {
        "国籍･地域_c": 2, "性年代": 1, "C4": 1, "C1": 2, "C2": 2, "E1": 2,
        "FS1": "KIX", "A2_2": "KIX", "泊数": 5, "滞在日数": 6,
        "F_g_P": 200000, "F_g": 180000, "F_a_P": 60000, "F_a": 50000,
        "H1": 1, "H2": 1,
        "D1_入国_code": "2790005", "D1_1_code": "2780008", "D1_出国_code": "2790005",
        "D1_入国_pref": 27, "D1_1_pref": 27, "D1_出国_pref": 27,
        "D1_pref_26": 0, "D1_pref_27": 1, "WEIGHT": 10.0, "WEIGHT_H": 10.0,
    }
    row.update(overrides)
    return row


def _parse_csv_with_meta(raw_bytes: bytes) -> tuple[list[str], list[str], list[dict[str, str]]]:
    assert raw_bytes.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM が付いていない"
    text = raw_bytes.decode("utf-8-sig")
    lines = text.splitlines()
    meta = [ln for ln in lines if ln.startswith("#")]
    data_lines = [ln for ln in lines if not ln.startswith("#")]
    if not data_lines:
        return meta, [], []
    reader = csv.DictReader(io.StringIO("\n".join(data_lines)))
    return meta, list(reader.fieldnames or []), list(reader)


# ---------------------------------------------------------------------------
# V-04: 設定ストア・API検証・永続化・省略時の全集計反映・小標本警告/抑制・CSV非漏出
# ---------------------------------------------------------------------------

def test_v04_settings_store_validation_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    app = create_app()
    client = TestClient(app)

    # 既定値取得＋出典表記
    res = client.get("/api/settings")
    assert res.status_code == 200
    body = res.json()
    assert body["source_credit"] == SOURCE_CREDIT
    assert body["settings"] == {
        "weighted": True,
        "small_n_threshold": 30,
        "small_n_mode": "warn",
        "missing_rate_threshold": 0.10,
    }

    # バリデーション: 範囲外・不正型はすべて 400
    for bad_payload in [
        {"small_n_threshold": 0},
        {"small_n_threshold": 1001},
        {"small_n_threshold": -5},
        {"small_n_threshold": 30.5},
        {"small_n_threshold": True},
        {"small_n_mode": "hide"},
        {"missing_rate_threshold": -0.01},
        {"missing_rate_threshold": 1.01},
        {"missing_rate_threshold": True},
        {"weighted": "yes"},
    ]:
        bad = client.put("/api/settings", json=bad_payload)
        assert bad.status_code == 400, f"Expected 400 for {bad_payload}, got {bad.status_code}"

    # 保存と永続化確認（別インスタンスで再読み込みしても残る）
    put_res = client.put("/api/settings", json={
        "small_n_threshold": 50,
        "small_n_mode": "suppress",
        "missing_rate_threshold": 0.05,
        "weighted": False,
    })
    assert put_res.status_code == 200
    assert put_res.json()["source_credit"] == SOURCE_CREDIT
    settings_file = tmp_path / "data_local" / "settings.json"
    assert settings_file.exists()

    reloaded_app = create_app()
    reloaded_client = TestClient(reloaded_app)
    get_after = reloaded_client.get("/api/settings")
    assert get_after.status_code == 200
    assert get_after.json()["settings"] == {
        "weighted": False,
        "small_n_threshold": 50,
        "small_n_mode": "suppress",
        "missing_rate_threshold": 0.05,
    }


def test_v04_persisted_settings_apply_to_all_endpoints_when_omitted(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    app = create_app()
    reg = app.state.registry

    # 泉州(2780008, 台湾) 20人（うち2人が宿泊費不明 -98 → 欠損率10%）＋ 大阪市(韓国) 40人
    rows = (
        [_a1_row(**{"国籍･地域_c": 2, "D1_1_code": "2780008", "F_a_P": -98 if i < 2 else 60000})
         for i in range(20)]
        + [_a1_row(**{"国籍･地域_c": 1, "D1_1_code": "2710028", "F_a_P": 40000})
           for _ in range(40)]
    )
    _ingest_a1(reg, tmp_path, 2024, 2, rows)
    client = TestClient(app)

    # 永続化設定を「閾値25・suppress・欠損率閾値0.05」に変更
    assert client.put("/api/settings", json={
        "small_n_threshold": 25,
        "small_n_mode": "suppress",
        "missing_rate_threshold": 0.05,
        "weighted": True,
    }).status_code == 200

    # 1) /api/aggregate/indicators（settings省略 → 永続化設定で台湾n=20<25が表示抑制）
    agg = client.post("/api/aggregate/indicators", json={
        "dataset_ids": ["A1_2024Q2"], "group_by": "nationality",
    }).json()
    assert agg["settings"]["small_n_threshold"] == 25
    assert agg["settings"]["small_n_mode"] == "suppress"
    tw_group = next(g for g in agg["groups"] if g["group"]["label"] == "台湾")
    assert tw_group["indicators"]["spending_total_per_person"]["value"] is None
    assert SUPPRESSED_FLAG in tw_group["indicators"]["spending_total_per_person"]["flags"]
    assert "欠損率警告" in tw_group["indicators"]["spending_by_category"]["accommodation"]["package_allocated"]["mean_all"]["flags"]

    # 2) /api/regions/compare（settings省略 → 泉州n=20<25が表示抑制）
    cmp = client.post("/api/regions/compare", json={
        "dataset_ids": ["A1_2024Q2"], "target_id": "preset:senshu",
    }).json()
    assert cmp["settings"]["small_n_mode"] == "suppress"
    spend_row = next(r for r in cmp["contrast"] if r["key"] == "spending_total_per_person")
    assert spend_row["target"]["value"] is None
    assert f"対象：{SUPPRESSED_FLAG}" in spend_row["flags"]

    # 3) /api/people/profile & /api/people/compare（settings省略）
    prof = client.post("/api/people/profile", json={
        "dataset_ids": ["A1_2024Q2"], "segment": {"nationality": [2]},
    }).json()
    assert prof["indicators"]["spending_total_per_person"]["value"] is None
    assert SUPPRESSED_FLAG in prof["indicators"]["spending_total_per_person"]["flags"]

    pcmp = client.post("/api/people/compare", json={
        "dataset_ids": ["A1_2024Q2"],
        "segment_a": {"nationality": [2]},
        "segment_b": {"nationality": [1]},
    }).json()
    assert pcmp["settings"]["small_n_threshold"] == 25
    pspend = next(r for r in pcmp["contrast"] if r["key"] == "spending_total_per_person")
    assert pspend["target"]["value"] is None

    # 4) /api/timeseries/analyze（settings省略）
    ts = client.post("/api/timeseries/analyze", json={
        "dataset_ids": ["A1_2024Q2"],
        "metrics": ["spending_total_per_person"],
        "segment": {"nationality": [2]},
    }).json()
    assert ts["settings"]["small_n_mode"] == "suppress"
    assert ts["series"][0]["points"][0]["cell"]["value"] is None
    assert SUPPRESSED_FLAG in ts["series"][0]["points"][0]["cell"]["flags"]

    # 5) 後方互換: settings 明示時は永続化設定を上書きして使える
    override_res = client.post("/api/people/profile", json={
        "dataset_ids": ["A1_2024Q2"],
        "segment": {"nationality": [2]},
        "settings": {"small_n_threshold": 10, "small_n_mode": "warn"},
    }).json()
    assert override_res["indicators"]["spending_total_per_person"]["value"] == pytest.approx(200000.0)
    assert SUPPRESSED_FLAG not in override_res["indicators"]["spending_total_per_person"]["flags"]

    # 6) 新規取り込み時の欠損率警告閾値に永続化設定(0.05)が使われること
    csv_up = tmp_path / "up.csv"
    xlsx_up = tmp_path / "up.xlsx"
    _write_a1_xlsx(xlsx_up, ["国籍･地域_c", "F_a_P", "WEIGHT"])
    with open(csv_up, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["国籍･地域_c", "F_a_P", "WEIGHT"])
        for i in range(25):  # 2件不明 → 8% (>5% 警告, <10% 既定なら非警告)
            w.writerow([1, -98 if i < 2 else 10000, 1.0])
    with open(csv_up, "rb") as cf, open(xlsx_up, "rb") as xf:
        up = client.post(
            "/api/ingest/upload",
            data={"survey": "A1", "year": "2025", "quarter": "1", "release": "2次速報"},
            files={"csv_file": ("up.csv", cf, "text/csv"),
                   "xlsx_file": ("up.xlsx", xf, "application/octet-stream")},
        )
    assert up.status_code == 200
    rep = up.json()["report"]
    assert rep["missing_rate_threshold"] == pytest.approx(0.05)
    assert rep["missing_by_variable"]["F_a_P"]["warning"] is True


def test_v04_v05_export_cells_suppression_no_leak_and_required_columns(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    app = create_app()
    client = TestClient(app)

    # 永続化設定を suppress / 閾値30 / 欠損率10% にする
    client.put("/api/settings", json={
        "small_n_threshold": 30,
        "small_n_mode": "suppress",
        "missing_rate_threshold": 0.10,
        "weighted": True,
    })

    # 呼び出し側が誤って抑制対象セルへ数値 999999 を入れて送っても、CSVへ漏れないこと
    res = client.post("/api/export/cells", json={
        "title": "テスト表（カンマ,改行\n引用符\"入り）",
        "filename": "test_cells.csv",
        "mode": "single",
        "rows": [
            {
                "section": "基本概況",
                "label": "項目A, \"重要\"\n2行目",
                "cell": {
                    "value": 999999.0,  # 抑制されるべき値
                    "unit": "円/人",
                    "denominator": "全回答者",
                    "n_total": 12,
                    "n_valid": 10,
                    "n_unknown": 1,
                    "n_not_applicable": 0,
                    "n_unspent": 0,
                    "n_blank": 1,
                    "missing_rate": 2 / 12,
                    "missing_rate_weighted": 2 / 12,
                    "flags": ["欠損率警告"],
                },
            },
            {
                "section": "基本概況",
                "label": "通常項目B",
                "cell": {
                    "value": 150000.0,
                    "unit": "円/人",
                    "denominator": "全回答者",
                    "n_total": 50,
                    "n_valid": 45,
                    "n_unknown": 3,
                    "n_not_applicable": 0,
                    "n_unspent": 0,
                    "n_blank": 2,
                    "missing_rate": 5 / 50,
                    "missing_rate_weighted": 5 / 50,
                    "flags": [],
                },
            },
        ],
    })
    assert res.status_code == 200
    assert "999999" not in res.content.decode("utf-8-sig"), "抑制値がCSVに漏れている"

    meta, header, data_rows = _parse_csv_with_meta(res.content)
    meta_text = "\n".join(meta)
    assert SOURCE_CREDIT in meta_text
    assert "小標本閾値: 30" in meta_text
    assert "表示抑制" in meta_text
    assert "欠損率警告閾値: 10.0%" in meta_text
    assert "ウェイトバック集計" in meta_text

    # 必須列の確認
    for req_col in ("値", "単位", "分母定義", "有効n", "欠損n", "欠損率",
                    "小標本閾値", "欠損率警告閾値", "フラグ", "出典"):
        assert req_col in header, f"必須列が不足: {req_col}"

    assert len(data_rows) == 2
    row_a, row_b = data_rows
    # カンマ・引用符・改行を含むラベルが壊れずパースできる
    assert row_a["項目"] == '項目A, "重要"\n2行目'
    assert row_a["値"] == ""
    assert SUPPRESSED_FLAG in row_a["フラグ"]
    assert row_a["有効n"] == "10"
    assert row_a["欠損n"] == "2"
    assert row_a["小標本閾値"] == "30"
    assert row_a["欠損率警告閾値"] == "10.0%"
    assert row_a["出典"] == SOURCE_CREDIT

    assert row_b["値"] == "150000"
    assert row_b["有効n"] == "45"
    assert row_b["欠損n"] == "5"
    assert row_b["欠損率"] == "10.0%"
    assert row_b["出典"] == SOURCE_CREDIT

    # compare モード: 片方が抑制されたら差・比・構成比差も空欄にして逆算を防ぐ
    cmp_res = client.post("/api/export/cells", json={
        "title": "比較テスト",
        "filename": "cmp.csv",
        "mode": "compare",
        "target_label": "対象地域",
        "comparison_label": "比較対象",
        "rows": [{
            "section": "基本概況",
            "label": "1人当たり支出",
            "target": {
                "value": 888888.0, "unit": "円/人", "denominator": "全回答者",
                "n_total": 10, "n_valid": 10, "n_unknown": 0, "n_blank": 0,
                "missing_rate": 0.0, "flags": [SUPPRESSED_FLAG],
            },
            "comparison": {
                "value": 100000.0, "unit": "円/人", "denominator": "全回答者",
                "n_total": 100, "n_valid": 100, "n_unknown": 0, "n_blank": 0,
                "missing_rate": 0.0, "flags": [],
            },
            "diff": 788888.0,
            "ratio": 8.88,
            "flags": [f"対象：{SUPPRESSED_FLAG}"],
        }],
    })
    assert cmp_res.status_code == 200
    raw_txt = cmp_res.content.decode("utf-8-sig")
    assert "888888" not in raw_txt
    assert "788888" not in raw_txt
    _, cmp_header, cmp_rows = _parse_csv_with_meta(cmp_res.content)
    for req_col in ("有効n", "欠損n", "欠損率", "小標本閾値", "欠損率警告閾値", "フラグ", "出典"):
        assert req_col in cmp_header
    assert cmp_rows[0]["対象地域_値"] == ""
    assert cmp_rows[0]["差"] == ""
    assert cmp_rows[0]["比（対象÷比較）"] == ""
    assert cmp_rows[0]["出典"] == SOURCE_CREDIT


# ---------------------------------------------------------------------------
# V-05: 全API応答の出典表記確認
# ---------------------------------------------------------------------------

def test_v05_all_api_responses_include_source_credit(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    app = create_app()
    _ingest_a1(app.state.registry, tmp_path, 2024, 2, [_a1_row() for _ in range(35)])
    client = TestClient(app)

    endpoints = [
        ("GET", "/", None),
        ("GET", "/api/system/status", None),
        ("GET", "/api/data/filters", None),
        ("GET", "/api/settings", None),
        ("GET", "/api/ingest/datasets", None),
        ("POST", "/api/ingest/detect", {"csv_name": "2024年4-6月期_A1.csv"}),
        ("GET", "/api/ingest/datasets/A1_2024Q2/report", None),
        ("GET", "/api/ingest/datasets/A1_2024Q2/schema", None),
        ("GET", "/api/aggregate/catalog?survey=A1", None),
        ("POST", "/api/aggregate/indicators", {"dataset_ids": ["A1_2024Q2"], "group_by": "none"}),
        ("GET", "/api/regions", None),
        ("GET", "/api/regions/places", None),
        ("GET", "/api/regions/preset:senshu", None),
        ("POST", "/api/regions/compare", {"dataset_ids": ["A1_2024Q2"], "target_id": "preset:senshu"}),
        ("GET", "/api/people/axes?dataset_id=A1_2024Q2", None),
        ("POST", "/api/people/profile", {"dataset_ids": ["A1_2024Q2"]}),
        ("POST", "/api/people/compare", {"dataset_ids": ["A1_2024Q2"], "segment_a": {}, "segment_b": {}}),
        ("GET", "/api/timeseries/catalog?survey=A1", None),
        ("POST", "/api/timeseries/analyze", {"dataset_ids": ["A1_2024Q2"], "metrics": ["visitors"]}),
        ("POST", "/api/analysis/flow", {}),
        ("POST", "/api/analysis/spending", {}),
        ("POST", "/api/analysis/satisfaction", {}),
        ("POST", "/api/analysis/timeseries", {}),
        ("POST", "/api/analysis/attributes", {}),
        ("POST", "/api/analysis/drilldown", {}),
    ]
    for method, url, payload in endpoints:
        resp = client.get(url) if method == "GET" else client.post(url, json=payload)
        assert resp.status_code == 200, f"{method} {url} -> {resp.status_code}: {resp.text}"
        assert resp.json().get("source_credit") == SOURCE_CREDIT, f"Missing source_credit on {method} {url}"


# ---------------------------------------------------------------------------
# V-06: 新しい期のフォルダを追加するだけで時系列が伸びること（コード変更不要）
# ---------------------------------------------------------------------------

def test_v06_adding_new_period_folder_extends_timeseries(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    app = create_app()
    client = TestClient(app)

    inbox = tmp_path / "inbox"

    def _put_period_folder(period_dir: str, spend: int):
        folder = inbox / period_dir / "A1 全国調査"
        folder.mkdir(parents=True, exist_ok=True)
        variables = [
            "国籍･地域_c", "泊数", "滞在日数", "F_g_P", "F_g", "WEIGHT",
        ]
        _write_a1_xlsx(folder / "変数リスト.xlsx", variables)
        with open(folder / "個票データ（2次）.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(variables)
            for _ in range(35):
                w.writerow([2, 5, 6, spend, spend - 10000, 10.0])

    # 初期2期（2024Q2・2024Q4）をフォルダ取り込み
    _put_period_folder("2024年4-6月期", 180000)
    _put_period_folder("2024年10-12月期", 200000)
    scan1 = client.post("/api/ingest/scan-folder", json={"folder": str(inbox)}).json()
    ids1 = [c["identity"]["dataset_id"] for c in scan1["candidates"]]
    assert set(ids1) == {"A1_2024Q2", "A1_2024Q4"}
    reg1 = client.post("/api/ingest/register-folder",
                       json={"folder": str(inbox), "confirmed_ids": ids1})
    assert reg1.status_code == 200

    ts1 = client.post("/api/timeseries/analyze", json={
        "dataset_ids": ids1, "metrics": ["spending_total_per_person"],
    }).json()
    assert [p["dataset_id"] for p in ts1["periods"]] == ["A1_2024Q2", "A1_2024Q4"]
    assert ts1["yoy_available"] is False

    # 新しい期（2025年4-6月期）のフォルダを置くだけで追加取り込み → 時系列が3期に伸び前年同期比も自動算出
    _put_period_folder("2025年4-6月期", 216000)
    scan2 = client.post("/api/ingest/scan-folder", json={"folder": str(inbox)}).json()
    assert any(c["identity"]["dataset_id"] == "A1_2025Q2" for c in scan2["candidates"])
    reg2 = client.post("/api/ingest/register-folder",
                       json={"folder": str(inbox), "confirmed_ids": ["A1_2025Q2"]})
    assert reg2.status_code == 200

    all_ids = [d["dataset_id"] for d in client.get("/api/ingest/datasets").json()["datasets"]]
    ts2 = client.post("/api/timeseries/analyze", json={
        "dataset_ids": all_ids, "metrics": ["spending_total_per_person"],
    }).json()
    assert [p["dataset_id"] for p in ts2["periods"]] == ["A1_2024Q2", "A1_2024Q4", "A1_2025Q2"]
    assert ts2["yoy_available"] is True
    pt_2025q2 = next(p for p in ts2["series"][0]["points"] if p["dataset_id"] == "A1_2025Q2")
    assert pt_2025q2["yoy"]["calculable"] is True
    assert pt_2025q2["yoy"]["diff"] == pytest.approx(36000.0)
    assert pt_2025q2["yoy"]["ratio"] == pytest.approx(1.2)


# ---------------------------------------------------------------------------
# ドリルダウンの安全化（上限100件・識別子/自由記述非表示・小標本抑制・persona_story不在）
# ---------------------------------------------------------------------------

def _make_legacy_store_with_rows(tmp_path: Path, n_rows: int) -> DataStore:
    meta = tmp_path / "metadata"
    meta.mkdir(exist_ok=True)
    (meta / "inbound_survey_metadata.json").write_text("{}", encoding="utf-8")
    (meta / "places.json").write_text("{}", encoding="utf-8")
    (meta / "prefectures.json").write_text(json.dumps({"27": "大阪府"}), encoding="utf-8")

    raw = tmp_path / "raw"
    raw.mkdir(exist_ok=True)
    csv_path = raw / "synthetic_legacy.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        # 識別子候補・自由記述（F1/F2/F3生テキスト）を意図的に含める
        w.writerow([
            "調査回", "調査種別", "A1", "国籍･地域_c", "FS1", "滞在日数",
            "C4総額_全国", "C1_1_pref",
            "respondent_id", "F1", "F2", "F3", "F1_FA", "自由記述",
        ])
        for i in range(n_rows):
            w.writerow([
                "2024年4-6月期", "A1", "台湾" if i < n_rows - 10 else "香港",
                "台湾" if i < n_rows - 10 else "香港",
                "KIX", 5, 120000, "27",
                f"SECRET_ID_{i}", f"生テキストF1_{i}", f"生テキストF2_{i}",
                f"生テキストF3_{i}", f"自由回答FA_{i}", f"メモ_{i}",
            ])
    store = DataStore(tmp_path)
    load_res = store.load_default_raw()
    assert load_res.loaded is True
    return store


def test_drilldown_limit_no_identifiers_no_freetext_no_persona_and_suppression(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    app = create_app()
    app.state.store = _make_legacy_store_with_rows(tmp_path, n_rows=150)
    client = TestClient(app)

    # 1) 上限100件強制（limit=500 を要求しても100件まで）
    res = client.post("/api/analysis/drilldown", json={"limit": 500})
    assert res.status_code == 200
    body = res.json()
    assert body["records"] == 150
    assert body["suppressed"] is False
    assert body["limit"] == DRILLDOWN_MAX_LIMIT == 100
    assert len(body["rows"]) == 100
    assert body["source_credit"] == SOURCE_CREDIT

    # 2) 識別子・persona_story・自由記述列（F1/F2/F3生テキスト）が結果に一切含まれないこと
    forbidden_keys = {
        "record_id", "source_file", "respondent_id", "persona_story",
        "F1", "F2", "F3", "F1_FA", "自由記述",
    }
    row_keys = set(body["rows"][0].keys())
    assert row_keys.isdisjoint(forbidden_keys), f"Forbidden keys leaked: {row_keys & forbidden_keys}"
    serialized = json.dumps(body["rows"], ensure_ascii=False)
    for secret in ("SECRET_ID_", "生テキストF1_", "生テキストF2_", "生テキストF3_", "自由回答FA_", "synthetic_legacy.csv"):
        assert secret not in serialized

    # 3) CSVエクスポートも上限100件・識別子/自由記述/persona_story不在・出典列と閾値付き
    csv_resp = client.post("/api/export/csv", json={
        "report": "drilldown",
        "params": {"limit": 2000},
    })
    assert csv_resp.status_code == 200
    meta, header, csv_rows = _parse_csv_with_meta(csv_resp.content)
    assert len(csv_rows) == 100
    assert set(header).isdisjoint(forbidden_keys)
    assert "出典" in header and "小標本閾値" in header
    assert csv_rows[0]["出典"] == SOURCE_CREDIT
    assert any(SOURCE_CREDIT in m and "非加重参考値" in m for m in meta)

    # 4) 識別子列・自由記述列での conditions 絞り込みは 400 拒否
    for bad_col in ("record_id", "source_file", "respondent_id", "F1", "F2", "F3", "F1_FA"):
        bad = client.post("/api/analysis/drilldown", json={
            "conditions": {bad_col: "1"},
        })
        assert bad.status_code == 400, f"Expected 400 for condition key {bad_col}"

    # 5) 該当件数が小標本閾値未満（香港=10件 < 既定30件）の場合は個票行を返さず抑制
    small_res = client.post("/api/analysis/drilldown", json={
        "filters": {"nationalities": ["香港"]},
        "limit": 100,
    })
    assert small_res.status_code == 200
    small_body = small_res.json()
    assert small_body["suppressed"] is True
    assert small_body["records"] == 10
    assert small_body["rows"] == []
    assert "標本不足のため表示しない" in small_body["message"]

    # CSVでも小標本時は個票行を出力しない
    small_csv = client.post("/api/export/csv", json={
        "report": "drilldown",
        "filters": {"nationalities": ["香港"]},
        "params": {"limit": 100},
    })
    assert small_csv.status_code == 200
    s_meta, _, s_rows = _parse_csv_with_meta(small_csv.content)
    assert s_rows == []
    assert any("標本不足のため表示しない" in m for m in s_meta)

    # 6) 永続化設定の小標本閾値を 5 に下げると香港10件は表示可能になる
    assert client.put("/api/settings", json={"small_n_threshold": 5}).status_code == 200
    un_supp = client.post("/api/analysis/drilldown", json={
        "filters": {"nationalities": ["香港"]},
    }).json()
    assert un_supp["suppressed"] is False
    assert len(un_supp["rows"]) == 10


def test_v05_legacy_csv_exports_include_credit_and_thresholds(tmp_path, monkeypatch):
    monkeypatch.setenv("INBOUND_DATA_DIR", str(tmp_path / "data_local"))
    app = create_app()
    app.state.store = _make_legacy_store_with_rows(tmp_path, n_rows=40)
    client = TestClient(app)

    assert client.put("/api/settings", json={
        "small_n_threshold": 25,
        "missing_rate_threshold": 0.15,
    }).status_code == 200

    for report in ("spending", "timeseries", "drilldown"):
        resp = client.post("/api/export/csv", json={"report": report, "params": {}})
        assert resp.status_code == 200, report
        meta, header, rows = _parse_csv_with_meta(resp.content)
        meta_text = "\n".join(meta)
        assert SOURCE_CREDIT in meta_text
        assert "非加重参考値" in meta_text
        assert "小標本閾値: 25" in meta_text
        assert "欠損率警告閾値: 15.0%" in meta_text
        assert len(rows) > 0, report
        assert "出典" in header and "小標本閾値" in header
        assert rows[0]["出典"] == SOURCE_CREDIT
        assert rows[0]["小標本閾値"] == "25"

    # flow / satisfaction はデータ空の場合でも出典メタデータ行と非加重注記が付く
    for report in ("flow", "satisfaction"):
        resp = client.post("/api/export/csv", json={"report": report, "params": {}})
        assert resp.status_code == 200, report
        meta, _, _ = _parse_csv_with_meta(resp.content)
        meta_text = "\n".join(meta)
        assert SOURCE_CREDIT in meta_text
        assert "非加重参考値" in meta_text


# ---------------------------------------------------------------------------
# V-07: 大容量性能（B1規模 26,000行×必要列の合成データ性能テスト）
# 約1秒未満で完了するため通常実行に含める（benchmark_v07.py 単体でも実行可能）
# ---------------------------------------------------------------------------

def test_v07_b1_26000_rows_region_compare_performance(tmp_path):
    from tests.benchmark_v07 import run_b1_benchmark

    metrics = run_b1_benchmark(tmp_path, n_rows=26000)
    assert metrics["rows"] == 26000
    assert metrics["region_compare_sec"] < 10.0
    assert metrics["region_compare_2periods_senshu_sec"] < 10.0
    assert metrics["indicators_sec"] < 10.0


def test_csv_formula_injection_guard():
    """レビュー追加: =等で始まる文字列セルは数式として開かせない。数値はそのまま。"""
    from app.aggregate.core import AggregateSettings
    from app.export_csv import build_cells_csv, csv_safe

    assert csv_safe("=2+5") == "'=2+5"
    assert csv_safe("@SUM(A1:A9)") == "'@SUM(A1:A9)"
    assert csv_safe("-2+5") == "'-2+5"
    assert csv_safe("-1.2") == "-1.2"
    assert csv_safe("10.0%") == "10.0%"
    assert csv_safe("韓国") == "韓国"
    text = build_cells_csv(
        "表題", [{"section": "s", "label": "=HYPERLINK(\"http://example.invalid\")",
                  "cell": {"value": 1.0, "unit": "円", "n_valid": 100,
                           "n_unknown": 0, "n_blank": 0, "missing_rate": 0.0,
                           "flags": []}}],
        AggregateSettings())
    assert "'=HYPERLINK" in text
    assert "\n=HYPERLINK" not in text and ",=HYPERLINK" not in text
