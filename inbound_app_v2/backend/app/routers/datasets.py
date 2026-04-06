from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Request, UploadFile

from ..models import FilterOptionsResponse, LoadResponse

router = APIRouter(prefix="/api/data", tags=["data"])


@router.post("/load-default", response_model=LoadResponse)
def load_default_data(request: Request) -> LoadResponse:
    return request.app.state.store.load_default_raw()


@router.post("/upload", response_model=LoadResponse)
async def upload_data(
    request: Request,
    csv_files: Annotated[list[UploadFile], File(description="個票CSVを複数指定")],
    inbound_survey_metadata: UploadFile | None = File(default=None),
    places: UploadFile | None = File(default=None),
    prefectures: UploadFile | None = File(default=None),
) -> LoadResponse:
    metadata_files = {
        "inbound_survey_metadata": inbound_survey_metadata,
        "places": places,
        "prefectures": prefectures,
    }
    return await request.app.state.store.load_uploads(csv_files=csv_files, metadata_files=metadata_files)


@router.get("/filters", response_model=FilterOptionsResponse)
def get_filter_options(request: Request) -> FilterOptionsResponse:
    return request.app.state.store.filter_options()
