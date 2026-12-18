from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .ingest.registry import SOURCE_CREDIT


class GlobalFilters(BaseModel):
    survey_rounds: list[str] = Field(default_factory=list)
    nationalities: list[str] = Field(default_factory=list)
    entry_ports: list[str] = Field(default_factory=list)
    exit_ports: list[str] = Field(default_factory=list)
    prefectures: list[str] = Field(default_factory=list)


class RouteRequest(BaseModel):
    filters: GlobalFilters = Field(default_factory=GlobalFilters)
    direction: Literal["entry", "exit"] = "entry"
    top_n_links: int = 120


class SpendingRequest(BaseModel):
    filters: GlobalFilters = Field(default_factory=GlobalFilters)
    group_by: Literal["nationality", "prefecture", "survey_round"] = "nationality"
    top_n: int = 15


class SatisfactionRequest(BaseModel):
    filters: GlobalFilters = Field(default_factory=GlobalFilters)
    group_by: Literal["nationality", "prefecture", "survey_round"] = "nationality"
    top_n_groups: int = 8


class TimeSeriesRequest(BaseModel):
    filters: GlobalFilters = Field(default_factory=GlobalFilters)


class AttributesRequest(BaseModel):
    filters: GlobalFilters = Field(default_factory=GlobalFilters)
    top_n: int = 12


class DrilldownRequest(BaseModel):
    filters: GlobalFilters = Field(default_factory=GlobalFilters)
    conditions: dict[str, Any] = Field(default_factory=dict)
    limit: int = 100


class ExportRequest(BaseModel):
    report: Literal["flow", "spending", "satisfaction", "timeseries", "drilldown"]
    filters: GlobalFilters = Field(default_factory=GlobalFilters)
    params: dict[str, Any] = Field(default_factory=dict)


class LoadResponse(BaseModel):
    loaded: bool
    rows: int
    columns: int
    files: list[str]
    message: str
    source_credit: str = SOURCE_CREDIT


class FilterOptionsResponse(BaseModel):
    survey_rounds: list[str]
    nationalities: list[str]
    entry_ports: list[str]
    exit_ports: list[str]
    prefectures: list[str]
    source_credit: str = SOURCE_CREDIT


class MetaInfoResponse(BaseModel):
    ready: bool
    rows: int
    columns: int
    file_count: int
    files: list[str]
    message: str
    source_credit: str = SOURCE_CREDIT
