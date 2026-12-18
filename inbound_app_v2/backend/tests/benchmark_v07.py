"""V-07 大容量性能測定スクリプト（B1規模 26,000行×必要列の合成データ）。

実データは一切使用せず、PolarsでB1相当の合成Parquetを生成して
地域比較（compare_region）および基本指標集計（aggregate_indicators）の
応答時間を計測する。

実行例:
  cd inbound_app_v2/backend
  /path/to/python tests/benchmark_v07.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.aggregate.core import AggregateSettings
from app.aggregate.service import aggregate_indicators
from app.ingest.registry import SOURCE_CREDIT, DatasetRegistry
from app.regions.compare import compare_region
from app.regions.presets import preset_definitions


def _build_b1_synthetic_schema() -> dict:
    def var(name: str, vtype: str = "数値", choices: dict | None = None):
        return {
            "name": name, "label": name, "var_type": vtype,
            "choices": choices or {},
            "missing": {"unknown": -98, "not_applicable": -99},
            "expanded_names": [name],
        }

    variables = [
        var("国籍･地域_c", "カテゴリ", {"1": "韓国", "2": "台湾", "3": "中国", "4": "香港", "5": "米国"}),
        var("性年代", "カテゴリ", {"1": "男性20代", "2": "女性20代", "3": "男性30代", "4": "女性30代"}),
        var("E7", "カテゴリ", {"1": "観光・レジャー", "2": "商用"}),
        var("E5", "カテゴリ", {"1": "自分ひとり", "2": "家族・親族"}),
        var("E6", "カテゴリ", {"1": "初めて", "2": "2回目", "3": "3回目"}),
        var("B1", "カテゴリ", {"1": "団体ツアー", "2": "個人手配"}),
        var("FS1", "文字列", {"KIX": "関西国際空港", "NRT": "成田国際空港", "HND": "羽田空港"}),
        var("泊数"), var("滞在日数"),
        var("F1_c", "カテゴリ", {"1": "菓子類", "2": "化粧品"}),
        var("F2_c", "カテゴリ", {"1": "ラーメン", "2": "寿司"}),
        var("C1_入国_code", "文字列"), var("C1_1_code", "文字列"),
        var("C1_2_code", "文字列"), var("C1_出国_code", "文字列"),
        var("C1_入国_pref"), var("C1_1_pref"), var("C1_2_pref"), var("C1_出国_pref"),
        var("WEIGHT_PH1_CALIB"), var("WEIGHT_F1"), var("WEIGHT_F2"),
        var("WEIGHT_PH2_RATIO_a"), var("WEIGHT_PH2_RATIO_b"),
        var("WEIGHT_PH2_RATIO_域内交通"), var("WEIGHT_PH2_RATIO_i"),
        var("WEIGHT_PH2_RATIO_j"), var("WEIGHT_PH2_RATIO_k"),
    ]
    for no in range(1, 48):
        for tmpl in (
            f"C1_pref_{no}", f"C3_pref_{no}", f"C4総額_pref_{no}",
            f"C4a_pref_{no}", f"C4b_pref_{no}", f"C4域内交通_pref_{no}",
            f"C4域間交通_pref_{no}", f"C4i_pref_{no}", f"C4j_pref_{no}",
            f"C4k_pref_{no}", f"WEIGHT_PH2_{no}",
        ):
            variables.append(var(tmpl))

    weight_resolution = {
        v["name"]: {
            "weight_columns": ["WEIGHT_PH1_CALIB"],
            "phase": "B1第1相",
            "ratio_column": None,
            "needs_confirmation": False,
            "note": "",
        }
        for v in variables
    }
    places = [
        {"place_code": "2790005", "place_name": "関西空港", "prefecture_no": 27},
        {"place_code": "2780008", "place_name": "りんくうタウン", "prefecture_no": 27},
        {"place_code": "2710028", "place_name": "大阪市", "prefecture_no": 27},
        {"place_code": "2610001", "place_name": "京都市", "prefecture_no": 26},
        {"place_code": "1310001", "place_name": "新宿区", "prefecture_no": 13},
    ]
    return {
        "variables": variables,
        "weight_resolution": weight_resolution,
        "places": places,
        "imputation_note": None,
    }


def _generate_b1_dataframe(n_rows: int) -> pl.DataFrame:
    base = pl.DataFrame({"idx": pl.int_range(0, n_rows, eager=True)})
    idx = pl.col("idx")
    exprs: list[pl.Expr] = [
        ((idx % 5) + 1).cast(pl.Float64).alias("国籍･地域_c"),
        ((idx % 4) + 1).cast(pl.Float64).alias("性年代"),
        ((idx % 2) + 1).cast(pl.Float64).alias("E7"),
        ((idx % 2) + 1).cast(pl.Float64).alias("E5"),
        ((idx % 3) + 1).cast(pl.Float64).alias("E6"),
        ((idx % 2) + 1).cast(pl.Float64).alias("B1"),
        pl.when(idx % 3 == 0).then(pl.lit("KIX"))
        .when(idx % 3 == 1).then(pl.lit("NRT"))
        .otherwise(pl.lit("HND")).alias("FS1"),
        ((idx % 10) + 2).cast(pl.Float64).alias("泊数"),
        ((idx % 10) + 3).cast(pl.Float64).alias("滞在日数"),
        ((idx % 2) + 1).cast(pl.Float64).alias("F1_c"),
        ((idx % 2) + 1).cast(pl.Float64).alias("F2_c"),
        pl.when(idx % 3 == 0).then(pl.lit("2790005")).otherwise(pl.lit("1310001")).alias("C1_入国_code"),
        pl.when(idx % 20 == 0).then(pl.lit("2780008"))
        .when(idx % 3 == 0).then(pl.lit("2710028"))
        .otherwise(pl.lit("1310001")).alias("C1_1_code"),
        pl.when(idx % 4 == 0).then(pl.lit("2610001")).otherwise(pl.lit(None, dtype=pl.Utf8)).alias("C1_2_code"),
        pl.when(idx % 3 == 0).then(pl.lit("2790005")).otherwise(pl.lit("1310001")).alias("C1_出国_code"),
        pl.when(idx % 3 == 0).then(27.0).otherwise(13.0).alias("C1_入国_pref"),
        pl.when(idx % 3 == 0).then(27.0).otherwise(13.0).alias("C1_1_pref"),
        pl.when(idx % 4 == 0).then(26.0).otherwise(pl.lit(None, dtype=pl.Float64)).alias("C1_2_pref"),
        pl.when(idx % 3 == 0).then(27.0).otherwise(13.0).alias("C1_出国_pref"),
        pl.lit(350.0).alias("WEIGHT_PH1_CALIB"),
        pl.lit(350.0).alias("WEIGHT_F1"),
        pl.lit(350.0).alias("WEIGHT_F2"),
        pl.lit(1.05).alias("WEIGHT_PH2_RATIO_a"),
        pl.lit(1.02).alias("WEIGHT_PH2_RATIO_b"),
        pl.lit(1.03).alias("WEIGHT_PH2_RATIO_域内交通"),
        pl.lit(1.01).alias("WEIGHT_PH2_RATIO_i"),
        pl.lit(1.04).alias("WEIGHT_PH2_RATIO_j"),
        pl.lit(1.00).alias("WEIGHT_PH2_RATIO_k"),
    ]

    visited_osaka = (idx % 3 == 0)
    visited_tokyo = (idx % 2 == 0)
    visited_kyoto = (idx % 4 == 0)

    for no in range(1, 48):
        if no == 27:
            vis = visited_osaka
        elif no == 13:
            vis = visited_tokyo
        elif no == 26:
            vis = visited_kyoto
        else:
            vis = None

        if vis is not None:
            exprs.extend([
                pl.when(vis).then(1.0).otherwise(0.0).alias(f"C1_pref_{no}"),
                pl.when(vis).then(3.5).otherwise(-99.0).alias(f"C3_pref_{no}"),
                pl.when(vis).then(85000.0).otherwise(-99.0).alias(f"C4総額_pref_{no}"),
                pl.when(vis).then(30000.0).otherwise(-99.0).alias(f"C4a_pref_{no}"),
                pl.when(vis).then(20000.0).otherwise(-99.0).alias(f"C4b_pref_{no}"),
                pl.when(vis).then(8000.0).otherwise(-99.0).alias(f"C4域内交通_pref_{no}"),
                pl.when(vis).then(12000.0).otherwise(-99.0).alias(f"C4域間交通_pref_{no}"),
                pl.when(vis).then(7000.0).otherwise(-99.0).alias(f"C4i_pref_{no}"),
                pl.when(vis).then(18000.0).otherwise(-99.0).alias(f"C4j_pref_{no}"),
                pl.when(vis).then(2000.0).otherwise(-99.0).alias(f"C4k_pref_{no}"),
                pl.when(vis).then(350.0).otherwise(0.0).alias(f"WEIGHT_PH2_{no}"),
            ])
        else:
            exprs.extend([
                pl.lit(0.0).alias(f"C1_pref_{no}"),
                pl.lit(-99.0).alias(f"C3_pref_{no}"),
                pl.lit(-99.0).alias(f"C4総額_pref_{no}"),
                pl.lit(-99.0).alias(f"C4a_pref_{no}"),
                pl.lit(-99.0).alias(f"C4b_pref_{no}"),
                pl.lit(-99.0).alias(f"C4域内交通_pref_{no}"),
                pl.lit(-99.0).alias(f"C4域間交通_pref_{no}"),
                pl.lit(-99.0).alias(f"C4i_pref_{no}"),
                pl.lit(-99.0).alias(f"C4j_pref_{no}"),
                pl.lit(-99.0).alias(f"C4k_pref_{no}"),
                pl.lit(0.0).alias(f"WEIGHT_PH2_{no}"),
            ])

    return base.select(exprs)


def run_b1_benchmark(work_dir: Path, n_rows: int = 26000) -> dict:
    reg = DatasetRegistry(work_dir / "data_local")
    schema = _build_b1_synthetic_schema()
    df = _generate_b1_dataframe(n_rows)

    t0 = time.perf_counter()
    ds_ids = ["B1_2024Q2", "B1_2024Q4"]
    manifest = {"datasets": {}}
    for ds_id, quarter in (("B1_2024Q2", 2), ("B1_2024Q4", 4)):
        ds_dir = reg.root / ds_id
        ds_dir.mkdir(parents=True, exist_ok=True)
        pq = ds_dir / "data.parquet"
        df.write_parquet(pq)
        (ds_dir / "schema.json").write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
        (ds_dir / "report.json").write_text(json.dumps({
            "dataset_id": ds_id, "rows": n_rows, "columns": df.width,
            "source_credit": SOURCE_CREDIT, "imputation_note": None,
        }, ensure_ascii=False), encoding="utf-8")
        manifest["datasets"][ds_id] = {
            "dataset_id": ds_id,
            "identity": {"survey": "B1", "year": 2024, "quarter": quarter,
                         "period_label": f"2024年{'4-6' if quarter == 2 else '10-12'}月期",
                         "release": "2次速報", "evidence": []},
            "rows": n_rows,
            "columns": df.width,
            "parquet_path": str(pq),
            "source_credit": SOURCE_CREDIT,
            "updated_at": "2026-12-18T00:00:00+00:00",
            "versions": [],
        }
    reg.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    setup_sec = time.perf_counter() - t0

    osaka = next(d for d in preset_definitions() if d["id"] == "preset:prefecture:27")
    senshu = next(d for d in preset_definitions() if d["id"] == "preset:senshu")

    t1 = time.perf_counter()
    res_pref = compare_region(reg, ["B1_2024Q2"], osaka, settings=AggregateSettings())
    region_compare_1p_sec = time.perf_counter() - t1

    t2 = time.perf_counter()
    res_2p = compare_region(reg, ds_ids, senshu, settings=AggregateSettings())
    region_compare_2p_sec = time.perf_counter() - t2

    t3 = time.perf_counter()
    res_ind = aggregate_indicators(reg, ["B1_2024Q2"], group_by="nationality", settings=AggregateSettings())
    indicators_sec = time.perf_counter() - t3

    return {
        "rows": n_rows,
        "columns": df.width,
        "setup_2periods_parquet_sec": round(setup_sec, 3),
        "region_compare_sec": round(region_compare_1p_sec, 3),
        "region_compare_2periods_senshu_sec": round(region_compare_2p_sec, 3),
        "indicators_sec": round(indicators_sec, 3),
        "n_target_osaka_1p": res_pref["counts"]["n_target"],
        "n_target_senshu_2p": res_2p["counts"]["n_target"],
        "n_groups_indicators": len(res_ind["groups"]),
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td:
        result = run_b1_benchmark(Path(td), n_rows=26000)
        print(json.dumps(result, ensure_ascii=False, indent=2))
