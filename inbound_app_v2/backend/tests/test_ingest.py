"""Phase 1 合成データ単体テスト。個票実データは使わない。"""
import csv
from pathlib import Path

import openpyxl
import pytest

from app.ingest.missing import MissingSpec, compute_missing
from app.ingest.naming import detect_identity, scan_folder
from app.ingest.registry import DatasetRegistry
from app.ingest.variable_list import parse_variable_list
from app.ingest.weights import resolve_weight

_CANDIDATES = [Path(__file__).resolve().parents[i] / "inbound-microdata" / "phase0"
               for i in range(2, 7)]
PHASE0 = next((c for c in _CANDIDATES if c.exists()), _CANDIDATES[0])


def make_xlsx(path: Path, survey: str = "A1") -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "集計後（②欠測値補完後）" if survey == "B1" else "変数リスト"
    ws.append(["No.", "変数名", "変数ラベル", "変数型", "選択肢\n番号", "選択肢ラベル", "欠測値", None])
    ws.append([None] * 6 + ["不明", "非該当"])
    rows = [
        [1, "調査回", "調査回", "カテゴリ", None, None, None, None],
        [None, None, None, None, 57, "2024年4-6月期", None, None],
        [2, "F_a", "宿泊費", "数値", None, None, -98, -99],
        [3, "H1", "満足度", "カテゴリ", None, None, -98, None],
        [4, "滞在日数", "滞在日数", "数値", None, None, None, None],
        [5, "WEIGHT", "ウェイト（設問A〜G）", "数値", None, None, None, None],
        [6, "WEIGHT_H", "ウェイト（設問H）", "数値", None, None, None, None],
    ]
    if survey == "B1":
        rows += [
            [7, "C4a_pref_X", "宿泊費_都道府県別", "数値", None, None, -98, -99],
            [8, "C4c_pref_X", "都道府県間交通費_都道府県別", "数値", None, None, -98, -99],
            [9, "WEIGHT_PH1_CALIB", "1相目ウェイト", "数値", None, None, None, None],
            [10, "WEIGHT_PH2_X", "2相目ウェイト", "数値", None, None, None, None],
            [11, "WEIGHT_PH2_RATIO_a", "比推定係数（宿泊費）", "数値", None, None, None, None],
        ]
    for r in rows:
        ws.append(r)
    ws2 = wb.create_sheet("訪問地リスト")
    ws2.append(["都道府県番号", "都道府県名称", "訪問地コード\n2020～", "訪問地名称"])
    ws2.append([27, "大阪府", "2790005", "関西空港"])
    wb.save(path)


def make_csv(path: Path, survey: str = "A1") -> None:
    cols = ["調査回", "F_a", "H1", "滞在日数", "WEIGHT", "WEIGHT_H"]
    data = [[57, 10000, 5, 5, 2.0, 2.0], [57, -98, -98, 3, 1.0, 1.0],
            [57, -99, 4, 2, 1.0, 1.0], [57, "", 3, 4, 3.0, 3.0],
            [57, 0, 2, 1, 1.0, 1.0]]
    if survey == "B1":
        cols += [f"C4a_pref_{i}" for i in range(1, 48)]
        cols += [f"C4c_pref_{i}" for i in range(1, 48)]
        cols += ["WEIGHT_PH1_CALIB"] + [f"WEIGHT_PH2_{i}" for i in range(1, 48)]
        cols += ["WEIGHT_PH2_RATIO_a"]
        data = [r + [100] * 94 + [1.0] * 48 + [1.0] for r in data]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(cols); w.writerows(data)


@pytest.mark.parametrize("name,survey,year,q", [
    ("2024年4-6月期/A1 全国調査/個票データ.csv", "A1", 2024, 2),
    ("2024年04-06月期/A1全国調査/個票データ（2次）.csv", "A1", 2024, 2),
    ("2024年10-12月期/B1地域調査/個票データ.csv", "B1", 2024, 4),
    ("2025年1-3月期/B2 クルーズ調査/個票データ.csv", "B2", 2025, 1),
])
def test_detect_identity(name, survey, year, q):
    ident = detect_identity(name)
    assert (ident.survey, ident.year, ident.quarter) == (survey, year, q)
    assert ident.dataset_id == f"{survey}_{year}Q{q}"


def test_release_detection():
    assert detect_identity("個票データ（2次）.csv").release == "2次速報"
    assert detect_identity("個票データ.csv").release is None


def test_parse_and_weights(tmp_path):
    xlsx = tmp_path / "変数リスト.xlsx"; make_xlsx(xlsx)
    vlist = parse_variable_list(xlsx)
    assert vlist.by_name["調査回"].choices == {"57": "2024年4-6月期"}
    assert vlist.by_name["F_a"].missing == MissingSpec(-98, -99)
    assert vlist.places[0]["place_code"] == "2790005"
    assert resolve_weight("A1", vlist.by_name["F_a"]).weight_columns == ["WEIGHT"]
    assert resolve_weight("A1", vlist.by_name["H1"]).weight_columns == ["WEIGHT_H"]
    assert resolve_weight("A1", vlist.by_name["滞在日数"]).phase == "既定"


def test_b1_expansion_and_weights(tmp_path):
    xlsx = tmp_path / "変数リスト.xlsx"; make_xlsx(xlsx, "B1")
    vlist = parse_variable_list(xlsx)
    assert vlist.imputation_note is not None  # 補完シート名を検出（付記2-4）
    assert len(vlist.by_name["C4a_pref_X"].expanded_names) == 47
    assert len(vlist.by_name["WEIGHT_PH2_X"].expanded_names) == 47
    r = resolve_weight("B1", vlist.by_name["C4a_pref_X"])
    assert r.phase == "B1第2相" and r.ratio_column == "WEIGHT_PH2_RATIO_a"
    r2 = resolve_weight("B1", vlist.by_name["C4c_pref_X"])
    assert r2.needs_confirmation  # 交通費係数は名称不整合のため未確定


def test_ingest_report_missing_breakdown(tmp_path):
    folder = tmp_path / "2024年4-6月期" / "A1 全国調査"
    folder.mkdir(parents=True)
    make_csv(folder / "個票データ.csv"); make_xlsx(folder / "変数リスト.xlsx")
    reg = DatasetRegistry(tmp_path / "data_local")
    candidates = reg.scan(tmp_path)
    assert candidates[0]["identity"]["dataset_id"] == "A1_2024Q2"
    reports = reg.ingest_folder(tmp_path, confirmed_ids={"A1_2024Q2"})
    report = reports[0]
    assert report["rows"] == 5 and report["missing_columns"] == []
    assert "観光庁" in report["source_credit"]
    fa = report["missing_by_variable"]["F_a"]
    # 不明1・非該当1・空欄1・有効2（0円は有効）。欠損率=(1+1)/(5-1)=0.5
    assert (fa["n_total"], fa["n_valid"], fa["n_unknown"],
            fa["n_not_applicable"], fa["n_blank"]) == (5, 2, 1, 1, 1)
    assert fa["missing_rate"] == 0.5 and fa["warning"] is True
    assert fa["missing_rate_weighted"] == pytest.approx(4 / 7)
    # 再取り込みは上書き＋版履歴
    reg.ingest_folder(tmp_path, confirmed_ids={"A1_2024Q2"})
    assert len(reg.get("A1_2024Q2")["versions"]) == 2
    # 列選択の遅延読み込み
    lf = reg.scan_dataset("A1_2024Q2", columns=["F_a", "WEIGHT"])
    assert lf.collect_schema().names() == ["F_a", "WEIGHT"]


@pytest.mark.skipif(not PHASE0.exists(), reason="変数リスト実物がない環境")
@pytest.mark.parametrize("name,expected_vars", [
    ("A1_2024Q2_変数リスト.xlsx", 509), ("A1_2024Q4_変数リスト.xlsx", 509),
    ("B1_2024Q2_変数リスト.xlsx", 441), ("B1_2024Q4_変数リスト.xlsx", 469),
])
def test_real_variable_lists(name, expected_vars):
    vlist = parse_variable_list(PHASE0 / name)
    assert len(vlist.variables) == expected_vars
    assert len(vlist.places) == 3267
    codes = {p["place_code"] for p in vlist.places}
    assert "2790005" in codes  # 関西空港


def test_string_choice_codes_not_nulled(tmp_path):
    """FS1・A2_2 のような文字列コード列が取り込みで欠損化しないこと（Phase 4レビュー）。"""
    from app.ingest.registry import _csv_lazy
    from app.ingest.variable_list import Variable, VariableList

    csv_path = tmp_path / "data.csv"
    csv_path.write_text("FS1,A2_2,H1\nKIX,NRT,5\nNRT,KIX,-98\n", encoding="utf-8")
    vlist = VariableList(
        variables=[
            Variable(4, "FS1", "調査港", "カテゴリ",
                     choices={"KIX": "関西国際空港", "NRT": "成田国際空港"}),
            Variable(13, "A2_2", "入国空港・海港コード", "カテゴリ",
                     choices={"KIX": "関西国際空港", "NRT": "成田国際空港"}),
            Variable(20, "H1", "満足度", "カテゴリ",
                     choices={"5": "満足", "-98": "不明"}),
        ],
        places=[], prefectures=[], sheet_names=[], imputation_note=None)
    df = _csv_lazy(csv_path, vlist).collect()
    assert df["FS1"].to_list() == ["KIX", "NRT"]
    assert df["A2_2"].to_list() == ["NRT", "KIX"]
    assert df["H1"].to_list() == [5.0, -98.0]
