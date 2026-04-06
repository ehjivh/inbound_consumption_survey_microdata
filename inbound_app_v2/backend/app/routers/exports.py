from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..models import ExportRequest

router = APIRouter(prefix="/api/export", tags=["export"])


@router.post("/csv")
def export_csv(request: Request, req: ExportRequest) -> Response:
    file_name, csv_text = request.app.state.store.export_csv(req)
    headers = {
        "Content-Disposition": f"attachment; filename={file_name}",
    }
    return Response(content=csv_text, media_type="text/csv; charset=utf-8", headers=headers)
