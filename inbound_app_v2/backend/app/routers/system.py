from __future__ import annotations

from fastapi import APIRouter, Request

from ..models import MetaInfoResponse

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/status", response_model=MetaInfoResponse)
def get_status(request: Request) -> MetaInfoResponse:
    status = request.app.state.store.status()
    return MetaInfoResponse(**status)
