"""期×調査レジストリ: 取り込み・Parquetキャッシュ・版履歴・取り込みレポート。

データは利用者環境内（既定: プロジェクト直下 data_local/、環境変数
INBOUND_DATA_DIR で変更可）にのみ置く。リポジトリへ個票を収録しない。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from .missing import DEFAULT_MISSING_RATE_THRESHOLD, compute_missing
from .naming import Identity, detect_identity, scan_folder
from .variable_list import VariableList, parse_variable_list
from .weights import resolve_all

SOURCE_CREDIT = "観光庁『インバウンド消費動向調査』個票データより算出"


class IngestError(ValueError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_numeric_code(code: str) -> bool:
    try:
        float(code)
        return True
    except (TypeError, ValueError):
        return False


def _csv_lazy(path: Path, vlist: VariableList) -> pl.LazyFrame:
    overrides: dict[str, pl.DataType] = {}
    for v in vlist.variables:
        # FS1・A2_2 のように変数型が「カテゴリ」でも選択肢コードが文字列
        # （KIX・NRT等）の列は文字列として読む。数値型で読むと欠損化する。
        has_string_choice = any(not _is_numeric_code(c) for c in v.choices)
        dtype = (pl.Utf8 if v.var_type in ("文字列", "日付") or has_string_choice
                 else pl.Float64)
        for c in v.expanded_names or [v.name]:
            overrides[c] = dtype
    # 変数リストにない列は文字列として保持し、レポートで明示する（黙って落とさない）
    header = pl.scan_csv(path, n_rows=0).collect_schema().names()
    for c in header:
        overrides.setdefault(c, pl.Utf8)
    return pl.scan_csv(path, schema_overrides=overrides, ignore_errors=True,
                       null_values=[""], infer_schema_length=0)


class DatasetRegistry:
    def __init__(self, root: str | Path, *, respect_env: bool = True):
        env_dir = os.environ.get("INBOUND_DATA_DIR", "").strip() if respect_env else ""
        self.root = Path(env_dir) if env_dir else Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.root / "manifest.json"

    # --- manifest ---
    def _load_manifest(self) -> dict:
        if self.manifest_path.exists():
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        return {"datasets": {}}

    def _save_manifest(self, manifest: dict) -> None:
        self.manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_datasets(self) -> list[dict]:
        return list(self._load_manifest()["datasets"].values())

    def get(self, dataset_id: str) -> dict | None:
        return self._load_manifest()["datasets"].get(dataset_id)

    # --- 判定（確認フロー用） ---
    def detect(self, csv_name: str, xlsx_name: str = "") -> Identity:
        return detect_identity(csv_name, xlsx_name)

    def scan(self, folder: str | Path) -> list[dict]:
        return [c.to_dict() for c in scan_folder(folder)]

    # --- 取り込み ---
    def ingest(self, csv_path: str | Path, xlsx_path: str | Path,
               identity: Identity,
               missing_threshold: float = DEFAULT_MISSING_RATE_THRESHOLD) -> dict:
        """確認済み identity で取り込む。同期間の再取り込みは上書き＋版履歴。"""
        csv_path, xlsx_path = Path(csv_path), Path(xlsx_path)
        if not identity.dataset_id:
            raise IngestError("調査種別・四半期が確定していない（確認フローが必要）")
        if not csv_path.exists() or not xlsx_path.exists():
            raise IngestError("個票CSVまたは変数リストxlsxが存在しない")
        vlist = parse_variable_list(xlsx_path)
        lf = _csv_lazy(csv_path, vlist)
        columns = lf.collect_schema().names()
        expected = vlist.expected_columns
        missing_cols = [c for c in expected if c not in columns]
        extra_cols = [c for c in columns if c not in set(expected)]

        ds_dir = self.root / identity.dataset_id
        ds_dir.mkdir(parents=True, exist_ok=True)
        parquet = ds_dir / "data.parquet"
        lf.sink_parquet(parquet)  # 遅延読み込みのままストリーミング書き出し
        cached = pl.scan_parquet(parquet)
        rows = cached.select(pl.len()).collect().item()

        weight_col = {"A1": "WEIGHT", "B1": "WEIGHT_PH1_CALIB"}.get(identity.survey)
        breakdowns = compute_missing(cached, vlist.missing_specs(),
                                     weight_col=weight_col, threshold=missing_threshold)
        weight_cols = [c for c in columns
                       if c.startswith("WEIGHT") and "RATIO" not in c]
        weight_sums = {}
        if weight_cols:
            sum_df = cached.select([
                pl.col(c).cast(pl.Float64, strict=False).sum().alias(c)
                for c in weight_cols
            ]).collect()
            weight_sums = {c: sum_df[c].item() for c in weight_cols}

        warnings: list[str] = []
        if missing_cols:
            warnings.append(f"変数リストにありCSVにない列が{len(missing_cols)}件ある")
        if extra_cols:
            warnings.append(f"変数リストにないCSV列が{len(extra_cols)}件ある（保持した）")
        if vlist.imputation_note:
            warnings.append(vlist.imputation_note + "。補完済み値と実回答の区別可否は未確認")
        high_missing = [c for c, b in breakdowns.items() if b.warning]
        if high_missing:
            warnings.append(f"欠損率が閾値{missing_threshold:.0%}を超える列が{len(high_missing)}件ある")

        report = {
            "dataset_id": identity.dataset_id,
            "identity": identity.to_dict(),
            "source_credit": SOURCE_CREDIT,
            "rows": rows, "columns": len(columns),
            "expected_columns": len(expected),
            "missing_columns": missing_cols, "extra_columns": extra_cols,
            "weight_sums": weight_sums,
            "missing_by_variable": {c: b.to_dict() for c, b in breakdowns.items()},
            "missing_rate_threshold": missing_threshold,
            "imputation_note": vlist.imputation_note,
            "warnings": warnings,
            "ingested_at": datetime.now(timezone.utc).isoformat(),
        }
        (ds_dir / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        schema = vlist.to_dict()
        schema["weight_resolution"] = {
            k: v.to_dict() for k, v in resolve_all(identity.survey, vlist).items()}
        (ds_dir / "schema.json").write_text(
            json.dumps(schema, ensure_ascii=False), encoding="utf-8")

        manifest = self._load_manifest()
        entry = manifest["datasets"].get(identity.dataset_id, {"versions": []})
        entry.update({
            "dataset_id": identity.dataset_id, "identity": identity.to_dict(),
            "rows": rows, "columns": len(columns),
            "parquet_path": str(parquet), "source_credit": SOURCE_CREDIT,
            "updated_at": report["ingested_at"],
        })
        entry["versions"].append({
            "ingested_at": report["ingested_at"], "release": identity.release,
            "csv_name": csv_path.name, "xlsx_name": xlsx_path.name,
            "csv_sha256": _sha256(csv_path), "xlsx_sha256": _sha256(xlsx_path),
            "rows": rows, "columns": len(columns),
        })
        manifest["datasets"][identity.dataset_id] = entry
        self._save_manifest(manifest)
        return report

    def ingest_folder(self, folder: str | Path,
                      confirmed_ids: set[str] | None = None,
                      confirmed_csv_paths: set[str] | None = None,
                      missing_threshold: float = DEFAULT_MISSING_RATE_THRESHOLD) -> list[dict]:
        """フォルダ一括配置。判定できた候補のみ、確認済みID（またはCSVパス）に限って取り込む。"""
        reports = []
        for cand in scan_folder(folder):
            ident = cand.identity
            if not ident.dataset_id or not cand.xlsx_path:
                continue
            if confirmed_csv_paths is not None:
                if cand.csv_path not in confirmed_csv_paths:
                    continue
            elif confirmed_ids is not None and ident.dataset_id not in confirmed_ids:
                continue
            reports.append(self.ingest(cand.csv_path, cand.xlsx_path, ident,
                                       missing_threshold=missing_threshold))
        return reports

    # --- 読み出し（後続フェーズ用） ---
    def scan_dataset(self, dataset_id: str,
                     columns: list[str] | None = None) -> pl.LazyFrame:
        entry = self.get(dataset_id)
        if not entry:
            raise IngestError(f"未取り込みのデータセット: {dataset_id}")
        lf = pl.scan_parquet(entry["parquet_path"])
        return lf.select(columns) if columns else lf

    def load_report(self, dataset_id: str) -> dict:
        p = self.root / dataset_id / "report.json"
        if not p.exists():
            raise IngestError(f"取り込みレポートがない: {dataset_id}")
        return json.loads(p.read_text(encoding="utf-8"))

    def load_schema(self, dataset_id: str) -> dict:
        p = self.root / dataset_id / "schema.json"
        if not p.exists():
            raise IngestError(f"スキーマがない: {dataset_id}")
        return json.loads(p.read_text(encoding="utf-8"))
