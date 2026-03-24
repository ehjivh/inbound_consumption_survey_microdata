"""
routers/upload.py
=================
CSV ファイルのアップロードと Parquet 変換エンドポイント。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Optional

import pandas as pd
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from database import A1_PARQUET, B1_PARQUET, B2_PARQUET, PARQUET_DIR, get_connection

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/upload", tags=["upload"])

# アップロード済みファイルのハッシュを記録するマニフェスト
MANIFEST_PATH = PARQUET_DIR / "upload_manifest.json"

# D1_*（訪問順）列：Sankey 用パス生成に使用
D1_PLACE_COLS = [f"D1_{i}" for i in range(1, 13)]


# ──────────────────────────────────────────────────────────────
# マニフェスト管理
# ──────────────────────────────────────────────────────────────

def _load_manifest() -> dict:
    """マニフェスト JSON を読み込む。存在しない場合は空を返す。"""
    if MANIFEST_PATH.exists():
        with MANIFEST_PATH.open(encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_manifest(manifest: dict) -> None:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    with MANIFEST_PATH.open("w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)


def _file_hash(content: bytes) -> str:
    """ファイルバイト列の SHA-256 ハッシュを返す。"""
    return hashlib.sha256(content).hexdigest()


def _check_duplicate(file_hash: str) -> Optional[dict]:
    """
    同一ハッシュが過去にアップロードされていれば、そのレコードを返す。
    未登録なら None を返す。
    """
    manifest = _load_manifest()
    return manifest.get(file_hash)


def _register_upload(
    file_hash: str,
    filename: str,
    survey_type: str,
    survey_year: str,
    survey_quarter: str,
    rows: int,
) -> None:
    """マニフェストにアップロード記録を追加する。"""
    manifest = _load_manifest()
    manifest[file_hash] = {
        "filename":       filename,
        "survey_type":    survey_type,
        "survey_year":    survey_year,
        "survey_quarter": survey_quarter,
        "rows":           rows,
        "uploaded_at":    datetime.now().isoformat(timespec="seconds"),
    }
    _save_manifest(manifest)


def _infer_meta_from_filename(filename: str) -> tuple[str, str]:
    """ファイル名から (survey_year, survey_quarter) を推定する。"""
    m = re.search(r"(\d{4})[._-]?(\d{2})", filename)
    if m:
        year = m.group(1)
        month = int(m.group(2))
        quarter = str((month - 1) // 3 + 1)
        return year, quarter
    # フォールバック: ファイル名から 4 桁→2 桁パターン
    m2 = re.search(r"(\d{4})(\d{2})", filename)
    if m2:
        year = m2.group(1)
        month = int(m2.group(2))
        quarter = str((month - 1) // 3 + 1)
        return year, quarter
    return "unknown", "0"


def _detect_survey_type(df: pd.DataFrame, filename: str) -> str:
    """DataFrame またはファイル名から調査種別 (A1/B1/B2) を判定。"""
    fname_upper = filename.upper()
    if "A1" in fname_upper:
        return "A1"
    if "B2" in fname_upper:
        return "B2"
    if "B1" in fname_upper:
        return "B1"
    # 列名で判定
    if "調査種別" in df.columns:
        vals = df["調査種別"].dropna().unique().tolist()
        for v in vals:
            s = str(v).strip()
            if "A1" in s:
                return "A1"
            if "B2" in s:
                return "B2"
    return "B1"


def _build_itinerary_path(df: pd.DataFrame) -> pd.DataFrame:
    """B1 データに itinerary_path 列（Sankey 用経路配列）を付与する。"""
    existing = [c for c in D1_PLACE_COLS if c in df.columns]
    if not existing:
        df["itinerary_path"] = None
        return df

    def _make_path(row: pd.Series) -> list[str]:
        places = [str(row[c]) for c in existing if pd.notna(row[c]) and str(row[c]) not in ("", "nan", "-99", "-98")]
        return places

    df["itinerary_path"] = df.apply(_make_path, axis=1).apply(
        lambda x: ",".join(x) if x else None
    )
    return df


def _append_parquet(new_df: pd.DataFrame, parquet_path: Path) -> int:
    """既存 Parquet へ追記（なければ新規作成）。重複行は除去しない。"""
    if parquet_path.exists():
        existing = pd.read_parquet(parquet_path)
        combined = pd.concat([existing, new_df], ignore_index=True, sort=False)
    else:
        combined = new_df

    # object 列に str/int が混在すると PyArrow が失敗するため、
    # object 型の列はすべて文字列に統一する
    for col in combined.columns:
        if combined[col].dtype == object:
            combined[col] = combined[col].astype(str).replace("nan", None)

    combined.to_parquet(parquet_path, index=False)
    return len(new_df)


@router.post("")
async def upload_csv(
    file: Annotated[UploadFile, File(description="個票 CSV ファイル")],
    survey_year: Annotated[Optional[str], Form()] = None,
    survey_quarter: Annotated[Optional[str], Form()] = None,
    survey_type: Annotated[Optional[str], Form()] = None,
):
    """
    個票 CSV をアップロードし、Parquet へ変換・保存する。

    - 同一ファイル（SHA-256 ハッシュで判定）の再アップロードは 409 で拒否する。
    - `survey_year` / `survey_quarter` が未指定の場合はファイル名から推定。
    - `survey_type` (`A1`/`B1`/`B2`) が未指定の場合はファイル名・列名から判定。
    - B1 データには Sankey 用 `itinerary_path` 列を自動付与。
    """
    if not file.filename.endswith(".csv"):
        raise HTTPException(status_code=400, detail="CSV ファイルのみ受け付けます。")

    content = await file.read()

    # ── 重複チェック ──────────────────────────────────────────
    fhash = _file_hash(content)
    existing_record = _check_duplicate(fhash)
    if existing_record:
        raise HTTPException(
            status_code=409,
            detail=(
                f"このファイルは既にアップロード済みです。"
                f"（登録日時: {existing_record['uploaded_at']}、"
                f"調査種別: {existing_record['survey_type']}、"
                f"期間: {existing_record['survey_year']}-Q{existing_record['survey_quarter']}）"
            ),
        )

    # ── エンコーディング自動判定 ───────────────────────────────
    for enc in ("utf-8-sig", "utf-8", "shift-jis", "cp932"):
        try:
            df = pd.read_csv(io.BytesIO(content), encoding=enc, low_memory=False)
            break
        except (UnicodeDecodeError, Exception):
            continue
    else:
        raise HTTPException(status_code=422, detail="CSV のエンコーディングを判定できませんでした。")

    # ── メタデータ付与 ────────────────────────────────────────
    inferred_year, inferred_quarter = _infer_meta_from_filename(file.filename)
    df["survey_year"]    = survey_year    or inferred_year
    df["survey_quarter"] = survey_quarter or inferred_quarter

    # ── 調査種別判定 ──────────────────────────────────────────
    stype = (survey_type or _detect_survey_type(df, file.filename)).upper()
    df["survey_type"] = stype

    # ── B1 の場合は itinerary_path を生成 ────────────────────
    if stype == "B1":
        df = _build_itinerary_path(df)

    # ── Parquet パス選択 ──────────────────────────────────────
    path_map = {"A1": A1_PARQUET, "B1": B1_PARQUET, "B2": B2_PARQUET}
    parquet_path = path_map.get(stype)
    if parquet_path is None:
        raise HTTPException(status_code=400, detail=f"未知の調査種別: {stype}")

    added = _append_parquet(df, parquet_path)

    # ── マニフェストに登録 ────────────────────────────────────
    _register_upload(
        file_hash=fhash,
        filename=file.filename,
        survey_type=stype,
        survey_year=str(df["survey_year"].iloc[0]),
        survey_quarter=str(df["survey_quarter"].iloc[0]),
        rows=added,
    )

    return JSONResponse({
        "status": "ok",
        "survey_type": stype,
        "survey_year": df["survey_year"].iloc[0],
        "survey_quarter": df["survey_quarter"].iloc[0],
        "rows_added": added,
        "parquet_path": str(parquet_path),
    })


@router.get("/status")
def upload_status():
    """アップロード済み Parquet ファイルの状況とアップロード履歴を返す。"""
    result = {}
    for name, path in [("A1", A1_PARQUET), ("B1", B1_PARQUET), ("B2", B2_PARQUET)]:
        if path.exists():
            try:
                con = get_connection()
                row = con.execute(
                    f"SELECT COUNT(*) AS cnt, MIN(survey_year) AS min_year, MAX(survey_year) AS max_year "
                    f"FROM read_parquet('{path}')"
                ).fetchone()
                result[name] = {"exists": True, "rows": row[0], "min_year": row[1], "max_year": row[2]}
            except Exception as e:
                result[name] = {"exists": True, "error": str(e)}
        else:
            result[name] = {"exists": False}

    # アップロード履歴（マニフェスト）を付加
    # マニフェストはハッシュをキーにした辞書なので、リストに変換して返す
    manifest = _load_manifest()
    history = sorted(
        [{"hash": k, **v} for k, v in manifest.items() if isinstance(v, dict)],
        key=lambda x: x.get("uploaded_at", ""),
        reverse=True,
    )
    return {"parquet": result, "history": history}


@router.delete("/history/{file_hash}")
def delete_history_entry(file_hash: str):
    """マニフェストから指定ハッシュの履歴エントリを削除する（Parquet データは保持）。"""
    manifest = _load_manifest()
    if file_hash not in manifest:
        raise HTTPException(status_code=404, detail="該当する履歴エントリが見つかりません。")
    del manifest[file_hash]
    _save_manifest(manifest)
    return {"status": "ok", "deleted": file_hash}
