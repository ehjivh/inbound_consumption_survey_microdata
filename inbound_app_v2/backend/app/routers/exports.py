from __future__ import annotations

import re
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..export_csv import build_cells_csv
from ..models import ExportRequest
from .aggregate import SettingsModel, resolve_settings

router = APIRouter(prefix="/api/export", tags=["export"])


class ExportCellsRequest(BaseModel):
    title: str = "集計結果"
    filename: str = "export.csv"
    mode: Literal["single", "compare"] = "single"
    extra_columns: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    target_label: str = "対象"
    comparison_label: str = "比較"
    rows: list[dict[str, Any]] = Field(default_factory=list)
    settings: SettingsModel | None = None


def _safe_filename(name: str, default: str = "export.csv") -> str:
    clean = re.sub(r"[\r\n\"\\/;]+", "_", (name or "").strip())
    if not clean:
        clean = default
    if not clean.lower().endswith(".csv"):
        clean += ".csv"
    return clean


def _content_disposition(file_name: str) -> str:
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", file_name) or "export.csv"
    if not ascii_fallback.lower().endswith(".csv"):
        ascii_fallback += ".csv"
    encoded = quote(file_name, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


@router.post("/csv")
def export_csv(request: Request, req: ExportRequest) -> Response:
    settings = request.app.state.settings_store.load()
    try:
        file_name, csv_text = request.app.state.store.export_csv(req, settings=settings)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    # Excel互換のUTF-8 BOM付きで返す
    content = csv_text if csv_text.startswith("\ufeff") else ("\ufeff" + csv_text)
    headers = {"Content-Disposition": _content_disposition(_safe_filename(file_name))}
    return Response(content=content.encode("utf-8"),
                    media_type="text/csv; charset=utf-8",
                    headers=headers)


@router.post("/cells")
def export_cells(request: Request, body: ExportCellsRequest) -> Response:
    """新画面（地域比較・人ベース・時系列・基本指標）共通のサーバー強制CSV出力。"""
    settings = resolve_settings(request, body.settings)
    csv_text = build_cells_csv(
        title=body.title,
        rows=body.rows,
        settings=settings,
        mode=body.mode,
        extra_columns=body.extra_columns,
        metadata=body.metadata,
        target_label=body.target_label,
        comparison_label=body.comparison_label,
    )
    safe_name = _safe_filename(body.filename)
    headers = {"Content-Disposition": _content_disposition(safe_name)}
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )
