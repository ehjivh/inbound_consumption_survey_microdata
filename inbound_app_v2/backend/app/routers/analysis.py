from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..models import (
    AttributesRequest,
    DrilldownRequest,
    RouteRequest,
    SatisfactionRequest,
    SpendingRequest,
    TimeSeriesRequest,
)

router = APIRouter(prefix="/api/analysis", tags=["analysis"])


@router.post("/flow")
def flow_analysis(request: Request, req: RouteRequest) -> dict:
    return request.app.state.store.analyze_flow(req)


@router.post("/spending")
def spending_analysis(request: Request, req: SpendingRequest) -> dict:
    return request.app.state.store.analyze_spending(req)


@router.post("/satisfaction")
def satisfaction_analysis(request: Request, req: SatisfactionRequest) -> dict:
    return request.app.state.store.analyze_satisfaction(req)


@router.post("/timeseries")
def timeseries_analysis(request: Request, req: TimeSeriesRequest) -> dict:
    return request.app.state.store.analyze_timeseries(req)


@router.post("/attributes")
def attributes_analysis(request: Request, req: AttributesRequest) -> dict:
    return request.app.state.store.analyze_attributes(req)


@router.post("/drilldown")
def drilldown_analysis(request: Request, req: DrilldownRequest) -> dict:
    settings = request.app.state.settings_store.load()
    try:
        return request.app.state.store.analyze_drilldown(
            req, small_n_threshold=settings.small_n_threshold)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
