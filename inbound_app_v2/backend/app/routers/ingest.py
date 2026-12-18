"""Phase 1 取り込み基盤API。既存 /api/data 系とは独立し、既存APIを壊さない。"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from ..ingest.naming import Identity
from ..ingest.registry import SOURCE_CREDIT, IngestError

router = APIRouter(prefix="/api/ingest", tags=["ingest"])


def _registry(request: Request):
    return request.app.state.registry


class DetectRequest(BaseModel):
    csv_name: str
    xlsx_name: str = ""


class ScanRequest(BaseModel):
    folder: str


class RegisterFolderRequest(BaseModel):
    folder: str
    confirmed_ids: list[str] = []  # 確認フローで利用者が承認した dataset_id のみ
    confirmed_csv_paths: list[str] | None = None  # 同一期・別速報混在時の個別CSV指定用


@router.get("/datasets")
def list_datasets(request: Request) -> dict:
    return {"datasets": _registry(request).list_datasets(),
            "source_credit": SOURCE_CREDIT}


@router.post("/detect")
def detect(request: Request, body: DetectRequest) -> dict:
    """ファイル名から判定し、利用者確認用の結果を返す（取り込みはしない）。"""
    res = _registry(request).detect(body.csv_name, body.xlsx_name).to_dict()
    res["source_credit"] = SOURCE_CREDIT
    return res


@router.post("/scan-folder")
def scan_folder(request: Request, body: ScanRequest) -> dict:
    if not Path(body.folder).is_dir():
        raise HTTPException(400, "フォルダが存在しない")
    return {"candidates": _registry(request).scan(body.folder),
            "source_credit": SOURCE_CREDIT}


@router.post("/register-folder")
def register_folder(request: Request, body: RegisterFolderRequest) -> dict:
    missing_threshold = request.app.state.settings_store.load().missing_rate_threshold
    try:
        reports = _registry(request).ingest_folder(
            body.folder,
            confirmed_ids=set(body.confirmed_ids),
            confirmed_csv_paths=(set(body.confirmed_csv_paths)
                                 if body.confirmed_csv_paths is not None else None),
            missing_threshold=missing_threshold)
    except IngestError as e:
        raise HTTPException(400, str(e)) from e
    return {"reports": reports, "source_credit": SOURCE_CREDIT}


_VALID_SURVEYS = ("A1", "B1", "B2")
_VALID_RELEASES = ("1次速報", "2次速報", "確報")
_QUARTER_PERIOD = {1: "1-3月期", 2: "4-6月期", 3: "7-9月期", 4: "10-12月期"}


@router.post("/upload")
async def upload(request: Request,
                 csv_file: Annotated[UploadFile, File()],
                 xlsx_file: Annotated[UploadFile, File()],
                 survey: Annotated[str, Form()],
                 year: Annotated[int, Form()],
                 quarter: Annotated[int, Form()],
                 release: Annotated[str | None, Form()] = None) -> dict:
    """個別アップロード。survey/year/quarter は確認フローで確定した値を受ける。"""
    if survey not in _VALID_SURVEYS:
        raise HTTPException(400, "調査種別は A1 / B1 / B2 のいずれかを指定してください")
    if not 2000 <= year <= 2100:
        raise HTTPException(400, "調査年は 2000〜2100 の範囲で指定してください")
    if not 1 <= quarter <= 4:
        raise HTTPException(400, "四半期は 1〜4 を指定してください")
    clean_release = (release or "").strip() or None
    if clean_release is not None and clean_release not in _VALID_RELEASES:
        raise HTTPException(400, "速報区分は 1次速報 / 2次速報 / 確報 のいずれかを指定してください")
    period_label = f"{year}年{_QUARTER_PERIOD[quarter]}"
    identity = Identity(survey=survey, year=year, quarter=quarter,
                        period_label=period_label, release=clean_release,
                        evidence=["利用者確認済み"])
    missing_threshold = request.app.state.settings_store.load().missing_rate_threshold
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / Path(csv_file.filename or "data.csv").name
        xlsx_path = Path(tmp) / Path(xlsx_file.filename or "variables.xlsx").name
        for upload_file, dest in [(csv_file, csv_path), (xlsx_file, xlsx_path)]:
            with open(dest, "wb") as f:
                shutil.copyfileobj(upload_file.file, f)
        try:
            report = _registry(request).ingest(
                csv_path, xlsx_path, identity,
                missing_threshold=missing_threshold)
        except IngestError as e:
            raise HTTPException(400, str(e)) from e
    return {"report": report, "source_credit": SOURCE_CREDIT}


@router.get("/datasets/{dataset_id}/report")
def get_report(request: Request, dataset_id: str) -> dict:
    try:
        report = _registry(request).load_report(dataset_id)
        report.setdefault("source_credit", SOURCE_CREDIT)
        return report
    except IngestError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/datasets/{dataset_id}/schema")
def get_schema(request: Request, dataset_id: str) -> dict:
    try:
        schema = _registry(request).load_schema(dataset_id)
        schema["source_credit"] = SOURCE_CREDIT
        return schema
    except IngestError as e:
        raise HTTPException(404, str(e)) from e
