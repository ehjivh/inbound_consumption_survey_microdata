from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Literal

import polars as pl
from fastapi import UploadFile

from .aggregate.core import AggregateSettings, DEFAULT_SMALL_N_THRESHOLD
from .export_csv import csv_safe
from .ingest.registry import SOURCE_CREDIT
from .metadata import MetadataBundle, load_metadata_files, load_metadata_from_objects
from .models import (
    AttributesRequest,
    DrilldownRequest,
    ExportRequest,
    FilterOptionsResponse,
    GlobalFilters,
    LoadResponse,
    RouteRequest,
    SatisfactionRequest,
    SpendingRequest,
    TimeSeriesRequest,
)

DRILLDOWN_MAX_LIMIT = 100
DRILLDOWN_ALLOWED_COLS = [
    "survey_round_label",
    "survey_type_label",
    "nationality_label",
    "entry_port_label",
    "exit_port_label",
    "first_prefecture_name",
    "travel_days",
    "total_spending",
    "satisfaction_score",
]
_FORBIDDEN_IDENTIFIER_EXACT = {
    "record_id",
    "source_file",
    "id",
    "sample_id",
    "respondent_id",
    "questionnaire_id",
    "回答id",
    "個票id",
    "調査票id",
    "サンプルid",
    "調査票番号",
    "整理番号",
    "連番",
    "通し番号",
    "調査員番号",
    "調査日",
    "回答日時",
    "面接日",
}
_FORBIDDEN_IDENTIFIER_RE = re.compile(
    r"(^id$|_id$|source_file|file_?name|番号$|serial|seq|respondent|questionnaire)",
    re.IGNORECASE,
)
_FREE_TEXT_RE = re.compile(
    r"(^F[123](?:$|_(?!c$).*)|FA$|自由記述|自由回答|テキスト|free_?text|comment)",
    re.IGNORECASE,
)


def _is_forbidden_identifier_col(col: str) -> bool:
    s = str(col or "").strip()
    low = s.lower()
    return low in _FORBIDDEN_IDENTIFIER_EXACT or bool(_FORBIDDEN_IDENTIFIER_RE.search(s))


def _is_free_text_col(col: str) -> bool:
    s = str(col or "").strip()
    return bool(_FREE_TEXT_RE.search(s))


class DataStore:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.default_metadata_dir = project_root / "metadata"
        self.default_raw_dir = project_root / "raw"

        self._lock = RLock()
        self._default_metadata = load_metadata_files(self.default_metadata_dir)
        self._metadata = self._default_metadata
        self._df: pl.DataFrame | None = None
        self._files: list[str] = []
        self._route_columns: list[str] = []
        self._pref_code_columns: list[str] = []
        self._pref_flag_columns: dict[str, str] = {}
        self._satisfaction_columns: list[str] = []

    @property
    def ready(self) -> bool:
        return self._df is not None

    def status(self) -> dict[str, Any]:
        with self._lock:
            if self._df is None:
                return {
                    "ready": False,
                    "rows": 0,
                    "columns": 0,
                    "file_count": 0,
                    "files": [],
                    "message": "データ未ロードです。raw 読み込みか CSV アップロードを実行してください。",
                    "source_credit": SOURCE_CREDIT,
                }

            return {
                "ready": True,
                "rows": self._df.height,
                "columns": self._df.width,
                "file_count": len(self._files),
                "files": self._files,
                "message": "データをロード済みです。",
                "source_credit": SOURCE_CREDIT,
            }

    def load_default_raw(self) -> LoadResponse:
        csv_files = self._find_default_csv_files()
        if not csv_files:
            return LoadResponse(
                loaded=False,
                rows=0,
                columns=0,
                files=[],
                message="raw 配下に CSV が見つかりませんでした。",
            )

        with self._lock:
            self._metadata = self._default_metadata
            df = self._read_many_paths(csv_files)
            prepared = self._prepare_dataset(df)
            self._df = prepared
            self._files = [str(p.relative_to(self.project_root)) for p in csv_files]

            return LoadResponse(
                loaded=True,
                rows=prepared.height,
                columns=prepared.width,
                files=self._files,
                message="raw 配下 CSV を読み込みました。",
            )

    async def load_uploads(
        self,
        csv_files: list[UploadFile],
        metadata_files: dict[str, UploadFile | None],
    ) -> LoadResponse:
        if not csv_files:
            return LoadResponse(
                loaded=False,
                rows=0,
                columns=0,
                files=[],
                message="CSV ファイルが指定されていません。",
            )

        with self._lock:
            inbound_obj = self._read_json_upload(metadata_files.get("inbound_survey_metadata"))
            places_obj = self._read_json_upload(metadata_files.get("places"))
            prefectures_obj = self._read_json_upload(metadata_files.get("prefectures"))

            self._metadata = load_metadata_from_objects(
                inbound_metadata=inbound_obj or self._default_metadata.variables,
                places=places_obj or self._default_metadata.places,
                prefectures=prefectures_obj or self._default_metadata.prefectures,
            )

            frames: list[pl.DataFrame] = []
            file_names: list[str] = []
            for upload in csv_files:
                content = await upload.read()
                if not content:
                    continue
                frame = self._read_single_csv_bytes(content, upload.filename or "upload.csv")
                frames.append(frame)
                file_names.append(upload.filename or "upload.csv")

            if not frames:
                return LoadResponse(
                    loaded=False,
                    rows=0,
                    columns=0,
                    files=[],
                    message="有効な CSV を読み込めませんでした。",
                )

            merged = self._align_and_concat(frames)
            prepared = self._prepare_dataset(merged)
            self._df = prepared
            self._files = file_names

            return LoadResponse(
                loaded=True,
                rows=prepared.height,
                columns=prepared.width,
                files=self._files,
                message="アップロード CSV を読み込みました。",
            )

    def filter_options(self) -> FilterOptionsResponse:
        with self._lock:
            if self._df is None:
                return FilterOptionsResponse(
                    survey_rounds=[],
                    nationalities=[],
                    entry_ports=[],
                    exit_ports=[],
                    prefectures=sorted({str(v) for v in self._metadata.prefectures.values()}),
                )

            df = self._df
            return FilterOptionsResponse(
                survey_rounds=self._unique_text(df, "survey_round_label"),
                nationalities=self._unique_text(df, "nationality_label"),
                entry_ports=self._unique_text(df, "entry_port_label"),
                exit_ports=self._unique_text(df, "exit_port_label"),
                prefectures=sorted({str(v) for v in self._metadata.prefectures.values()}),
            )

    def analyze_flow(self, req: RouteRequest) -> dict[str, Any]:
        with self._lock:
            if self._df is None:
                return {"nodes": [], "links": [], "records": 0, "source_credit": SOURCE_CREDIT}

            filtered = self._apply_filters(self._df, req.filters)
            if filtered.is_empty():
                return {"nodes": [], "links": [], "records": 0, "source_credit": SOURCE_CREDIT}

            edge_counter: Counter[tuple[str, str]] = Counter()
            route_cols = self._route_columns
            node_label_map: dict[str, str] = {}

            for row in filtered.iter_rows(named=True):
                nodes: list[str] = []
                entry = self._clean_text(row.get("entry_port_label"))
                exit_port = self._clean_text(row.get("exit_port_label"))

                if entry:
                    nodes.append(entry)

                for col in route_cols:
                    value = row.get(col)
                    label = self._decode_location(col, value)
                    if not label:
                        continue
                    if not nodes or nodes[-1] != label:
                        nodes.append(label)

                if exit_port and (not nodes or nodes[-1] != exit_port):
                    nodes.append(exit_port)

                nodes = [n for n in nodes if n and n != "不明"]
                if len(nodes) < 2:
                    continue

                if req.direction == "exit":
                    nodes = list(reversed(nodes))

                staged_nodes = [self._stage_node_name(idx, label) for idx, label in enumerate(nodes)]
                for idx, label in enumerate(nodes):
                    node_label_map[self._stage_node_name(idx, label)] = label

                for i in range(len(staged_nodes) - 1):
                    edge_counter[(staged_nodes[i], staged_nodes[i + 1])] += 1

            top_edges = edge_counter.most_common(max(req.top_n_links, 1))
            if not top_edges:
                return {"nodes": [], "links": [], "records": filtered.height, "source_credit": SOURCE_CREDIT}

            unique_nodes = sorted(
                {src for (src, _), _ in top_edges} | {dst for (_, dst), _ in top_edges},
                key=self._stage_node_sort_key,
            )
            node_index = {name: idx for idx, name in enumerate(unique_nodes)}

            links = [
                {
                    "source": node_index[src],
                    "target": node_index[dst],
                    "value": count,
                    "source_name": src,
                    "target_name": dst,
                    "source_label": node_label_map.get(src, src),
                    "target_label": node_label_map.get(dst, dst),
                }
                for (src, dst), count in top_edges
            ]

            return {
                "nodes": [{"name": name} for name in unique_nodes],
                "links": links,
                "records": filtered.height,
                "source_credit": SOURCE_CREDIT,
            }

    def analyze_spending(self, req: SpendingRequest) -> dict[str, Any]:
        with self._lock:
            if self._df is None:
                return {"items": [], "records": 0, "source_credit": SOURCE_CREDIT}

            filtered = self._apply_filters(self._df, req.filters)
            if filtered.is_empty():
                return {"items": [], "records": 0, "source_credit": SOURCE_CREDIT}

            group_col = {
                "nationality": "nationality_label",
                "prefecture": "first_prefecture_name",
                "survey_round": "survey_round_label",
            }[req.group_by]

            grouped = (
                filtered.group_by(group_col)
                .agg(
                    pl.len().alias("respondents"),
                    pl.sum("spending_accommodation").alias("宿泊費"),
                    pl.sum("spending_food").alias("飲食費"),
                    pl.sum("spending_transport").alias("交通費"),
                    pl.sum("spending_entertainment").alias("娯楽等サービス費"),
                    pl.sum("spending_shopping").alias("買物代"),
                    pl.sum("total_spending").alias("総消費額"),
                    pl.mean("total_spending").alias("平均消費額"),
                )
                .rename({group_col: "group"})
                .sort("総消費額", descending=True)
                .head(max(req.top_n, 1))
            )

            return {
                "records": filtered.height,
                "items": grouped.to_dicts(),
                "source_credit": SOURCE_CREDIT,
            }

    def analyze_satisfaction(self, req: SatisfactionRequest) -> dict[str, Any]:
        with self._lock:
            if self._df is None:
                return {"groups": [], "top_reasons": [], "records": 0, "source_credit": SOURCE_CREDIT}

            filtered = self._apply_filters(self._df, req.filters)
            if filtered.is_empty() or not self._satisfaction_columns:
                return {"groups": [], "top_reasons": [], "records": filtered.height, "source_credit": SOURCE_CREDIT}

            group_col = {
                "nationality": "nationality_label",
                "prefecture": "first_prefecture_name",
                "survey_round": "survey_round_label",
            }[req.group_by]

            top_groups = (
                filtered.group_by(group_col)
                .agg(pl.len().alias("respondents"))
                .rename({group_col: "group"})
                .sort("respondents", descending=True)
                .head(max(req.top_n_groups, 1))
            )

            selected_groups = top_groups.get_column("group").to_list()
            reduced = filtered.filter(pl.col(group_col).is_in(selected_groups))

            long_df = reduced.select([group_col] + self._satisfaction_columns).unpivot(
                index=[group_col],
                on=self._satisfaction_columns,
                variable_name="reason_col",
                value_name="value",
            )
            long_df = long_df.with_columns(
                pl.when(pl.col("value").cast(pl.Float64, strict=False).fill_null(0.0) > 0)
                .then(1)
                .otherwise(0)
                .alias("flag")
            )

            reason_counts = (
                long_df.group_by([group_col, "reason_col"])
                .agg(pl.sum("flag").alias("count"))
                .rename({group_col: "group"})
            )

            reason_meta = self._reason_label_map()

            groups_payload: list[dict[str, Any]] = []
            for group_row in top_groups.to_dicts():
                group_name = group_row["group"]
                rows = (
                    reason_counts.filter(pl.col("group") == group_name)
                    .sort("count", descending=True)
                    .head(8)
                    .to_dicts()
                )
                reasons = [
                    {
                        "reason_key": r["reason_col"],
                        "reason": reason_meta.get(r["reason_col"], r["reason_col"]),
                        "count": int(r["count"]),
                    }
                    for r in rows
                    if int(r["count"]) > 0
                ]
                groups_payload.append(
                    {
                        "group": group_name,
                        "respondents": int(group_row["respondents"]),
                        "reasons": reasons,
                    }
                )

            top_reason_rows = (
                reason_counts.group_by("reason_col")
                .agg(pl.sum("count").alias("count"))
                .sort("count", descending=True)
                .head(10)
                .to_dicts()
            )

            top_reasons = [
                {
                    "reason_key": row["reason_col"],
                    "reason": reason_meta.get(row["reason_col"], row["reason_col"]),
                    "count": int(row["count"]),
                }
                for row in top_reason_rows
                if int(row["count"]) > 0
            ]

            return {
                "groups": groups_payload,
                "top_reasons": top_reasons,
                "records": filtered.height,
                "source_credit": SOURCE_CREDIT,
            }

    def analyze_timeseries(self, req: TimeSeriesRequest) -> dict[str, Any]:
        with self._lock:
            if self._df is None:
                return {"items": [], "records": 0, "source_credit": SOURCE_CREDIT}

            filtered = self._apply_filters(self._df, req.filters)
            if filtered.is_empty():
                return {"items": [], "records": 0, "source_credit": SOURCE_CREDIT}

            ts = (
                filtered.group_by(["year", "quarter", "survey_round_label"])
                .agg(
                    pl.len().alias("訪問者数"),
                    pl.mean("total_spending").alias("平均消費額"),
                    pl.sum("total_spending").alias("総消費額"),
                    pl.mean("satisfaction_score").alias("平均満足度指標"),
                )
                .sort(["year", "quarter"])
                .with_columns(
                    pl.when(pl.col("survey_round_label").is_null())
                    .then(
                        pl.format(
                            "{}年{}Q",
                            pl.col("year").fill_null(-1),
                            pl.col("quarter").fill_null(-1),
                        )
                    )
                    .otherwise(pl.col("survey_round_label"))
                    .alias("period")
                )
            )

            return {
                "records": filtered.height,
                "items": ts.to_dicts(),
                "source_credit": SOURCE_CREDIT,
            }

    def analyze_attributes(self, req: AttributesRequest) -> dict[str, Any]:
        with self._lock:
            if self._df is None:
                return {"records": 0, "sex_age": [], "gender": [], "age": [], "source_credit": SOURCE_CREDIT}

            filtered = self._apply_filters(self._df, req.filters)
            if filtered.is_empty():
                return {"records": 0, "sex_age": [], "gender": [], "age": [], "source_credit": SOURCE_CREDIT}

            if "sex_age_label" in filtered.columns:
                sex_age_col = pl.col("sex_age_label").cast(pl.Utf8)
            elif "性年代" in filtered.columns:
                sex_age_col = pl.col("性年代").cast(pl.Utf8)
            else:
                sex_age_col = pl.lit(None, dtype=pl.Utf8)

            base = filtered.with_columns(
                pl.coalesce([sex_age_col, pl.lit("不明")]).alias("sex_age")
            )

            sex_age = (
                base.group_by("sex_age")
                .agg(pl.len().alias("count"))
                .sort("count", descending=True)
                .head(max(req.top_n, 1))
                .to_dicts()
            )

            gender = (
                base.with_columns(
                    pl.when(pl.col("sex_age").str.contains("男"))
                    .then(pl.lit("男性"))
                    .when(pl.col("sex_age").str.contains("女"))
                    .then(pl.lit("女性"))
                    .otherwise(pl.lit("不明"))
                    .alias("gender")
                )
                .group_by("gender")
                .agg(pl.len().alias("count"))
                .sort("count", descending=True)
                .to_dicts()
            )

            age = (
                base.with_columns(
                    pl.when(pl.col("sex_age").str.contains("10代"))
                    .then(pl.lit("10代"))
                    .when(pl.col("sex_age").str.contains("20代"))
                    .then(pl.lit("20代"))
                    .when(pl.col("sex_age").str.contains("30代"))
                    .then(pl.lit("30代"))
                    .when(pl.col("sex_age").str.contains("40代"))
                    .then(pl.lit("40代"))
                    .when(pl.col("sex_age").str.contains("50代"))
                    .then(pl.lit("50代"))
                    .when(pl.col("sex_age").str.contains("60代"))
                    .then(pl.lit("60代"))
                    .when(pl.col("sex_age").str.contains("70代"))
                    .then(pl.lit("70代以上"))
                    .otherwise(pl.lit("不明"))
                    .alias("age")
                )
                .group_by("age")
                .agg(pl.len().alias("count"))
                .sort("count", descending=True)
                .to_dicts()
            )

            return {
                "records": filtered.height,
                "sex_age": sex_age,
                "gender": gender,
                "age": age,
                "source_credit": SOURCE_CREDIT,
            }

    def analyze_drilldown(
        self,
        req: DrilldownRequest,
        *,
        small_n_threshold: int = DEFAULT_SMALL_N_THRESHOLD,
    ) -> dict[str, Any]:
        """個票ドリルダウン（集計の裏付け確認用・上限100件・識別子/自由記述非表示・小標本抑制）。"""
        effective_limit = min(max(int(req.limit), 1), DRILLDOWN_MAX_LIMIT)
        notice = (
            "個票ドリルダウンは集計の裏付け確認用であり、個人の特定には使用できません。"
            f"上限{DRILLDOWN_MAX_LIMIT}件、識別子（record_id・source_file等）および"
            "自由記述列（F1・F2・F3の生テキスト）は表示しません。"
        )
        # 識別子列・自由記述列での絞り込みはデータロード有無に関わらず拒否する
        if req.conditions:
            for key in req.conditions:
                if _is_forbidden_identifier_col(key):
                    raise ValueError(
                        f"識別子列（{key}）によるドリルダウン絞り込みは禁止されています"
                    )
                if _is_free_text_col(key):
                    raise ValueError(
                        f"自由記述列（{key}）によるドリルダウン絞り込みは禁止されています。"
                        "集計結果（F1_c・F2_c構成等）で確認してください"
                    )

        with self._lock:
            if self._df is None:
                return {
                    "rows": [],
                    "records": 0,
                    "suppressed": False,
                    "small_n_threshold": small_n_threshold,
                    "limit": effective_limit,
                    "message": "",
                    "notice": notice,
                    "source_credit": SOURCE_CREDIT,
                }

            filtered = self._apply_filters(self._df, req.filters)
            if req.conditions:
                for key, value in req.conditions.items():
                    if key not in filtered.columns:
                        continue
                    if isinstance(value, list):
                        filtered = filtered.filter(
                            pl.col(key).cast(pl.Utf8).is_in([str(v) for v in value])
                        )
                    else:
                        filtered = filtered.filter(pl.col(key).cast(pl.Utf8) == str(value))

            matched_count = filtered.height
            if matched_count == 0:
                return {
                    "rows": [],
                    "records": 0,
                    "suppressed": False,
                    "small_n_threshold": small_n_threshold,
                    "limit": effective_limit,
                    "message": "",
                    "notice": notice,
                    "source_credit": SOURCE_CREDIT,
                }

            # 小標本時は個票行を返さず「標本不足のため表示しない」旨と該当件数のみ返す（仕様書第7節）
            if matched_count < small_n_threshold:
                return {
                    "rows": [],
                    "records": matched_count,
                    "suppressed": True,
                    "small_n_threshold": small_n_threshold,
                    "limit": effective_limit,
                    "message": (
                        f"該当件数（{matched_count}件）が小標本閾値（{small_n_threshold}件）未満のため、"
                        "標本不足のため表示しない（該当件数のみ表示）。"
                    ),
                    "notice": notice,
                    "source_credit": SOURCE_CREDIT,
                }

            # 識別子（record_id・source_file等）や自由記述（F1・F2・F3系）を除外した許可列のみ出力
            display_cols = [
                c for c in DRILLDOWN_ALLOWED_COLS
                if c in filtered.columns
                and not _is_forbidden_identifier_col(c)
                and not _is_free_text_col(c)
            ]

            limited = filtered.select(display_cols).head(effective_limit)
            rows = limited.to_dicts()

            return {
                "rows": rows,
                "records": matched_count,
                "suppressed": False,
                "small_n_threshold": small_n_threshold,
                "limit": effective_limit,
                "message": (
                    f"該当{matched_count}件のうち上限{effective_limit}件を表示しています。"
                    if matched_count > effective_limit else ""
                ),
                "notice": notice,
                "source_credit": SOURCE_CREDIT,
            }

    def export_csv(
        self,
        req: ExportRequest,
        *,
        settings: AggregateSettings | None = None,
    ) -> tuple[str, str]:
        active_settings = settings or AggregateSettings()
        suppressed_note = ""
        if req.report == "flow":
            direction_raw = str(req.params.get("direction", "entry"))
            direction: Literal["entry", "exit"] = "exit" if direction_raw == "exit" else "entry"
            top_n = int(req.params.get("top_n_links", 120))
            payload = self.analyze_flow(
                RouteRequest(filters=req.filters, direction=direction, top_n_links=top_n)
            )
            table = payload.get("links", [])
            file_name = f"flow_{direction}.csv"
        elif req.report == "spending":
            group_by_raw = str(req.params.get("group_by", "nationality"))
            group_by: Literal["nationality", "prefecture", "survey_round"]
            if group_by_raw == "prefecture":
                group_by = "prefecture"
            elif group_by_raw == "survey_round":
                group_by = "survey_round"
            else:
                group_by = "nationality"
            top_n = int(req.params.get("top_n", 15))
            payload = self.analyze_spending(
                SpendingRequest(filters=req.filters, group_by=group_by, top_n=top_n)
            )
            table = payload.get("items", [])
            file_name = f"spending_{group_by}.csv"
        elif req.report == "satisfaction":
            group_by_raw = str(req.params.get("group_by", "nationality"))
            group_by: Literal["nationality", "prefecture", "survey_round"]
            if group_by_raw == "prefecture":
                group_by = "prefecture"
            elif group_by_raw == "survey_round":
                group_by = "survey_round"
            else:
                group_by = "nationality"
            top_n = int(req.params.get("top_n_groups", 8))
            payload = self.analyze_satisfaction(
                SatisfactionRequest(filters=req.filters, group_by=group_by, top_n_groups=top_n)
            )
            rows: list[dict[str, Any]] = []
            for group in payload.get("groups", []):
                for reason in group.get("reasons", []):
                    rows.append(
                        {
                            "group": group.get("group"),
                            "respondents": group.get("respondents"),
                            "reason": reason.get("reason"),
                            "count": reason.get("count"),
                        }
                    )
            table = rows
            file_name = f"satisfaction_{group_by}.csv"
        elif req.report == "timeseries":
            payload = self.analyze_timeseries(TimeSeriesRequest(filters=req.filters))
            table = payload.get("items", [])
            file_name = "timeseries.csv"
        else:
            raw_limit = int(req.params.get("limit", DRILLDOWN_MAX_LIMIT))
            limit = min(max(raw_limit, 1), DRILLDOWN_MAX_LIMIT)
            payload = self.analyze_drilldown(
                DrilldownRequest(
                    filters=req.filters,
                    conditions=req.params.get("conditions", {}),
                    limit=limit,
                ),
                small_n_threshold=active_settings.small_n_threshold,
            )
            table = payload.get("rows", [])
            if payload.get("suppressed"):
                suppressed_note = (
                    f"# 注記: 標本不足のため表示しない（該当件数: {payload.get('records', 0)}件、"
                    f"小標本閾値: {active_settings.small_n_threshold}件）\n"
                )
            file_name = "drilldown.csv"

        now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        missing_th_str = f"{active_settings.missing_rate_threshold * 100:.1f}%"
        meta_lines = (
            f"# {SOURCE_CREDIT}（旧試作画面・非加重参考値）\n"
            f"# 生成日時: {now_iso}\n"
            f"# 小標本閾値: {active_settings.small_n_threshold}\n"
            f"# 欠損率警告閾値: {missing_th_str}\n"
            + suppressed_note
        )
        if not table:
            return file_name, meta_lines

        buf = io.StringIO()
        buf.write(meta_lines)
        base_cols = list(table[0].keys())
        extra_cols = ["小標本閾値", "欠損率警告閾値", "出典"]
        header = base_cols + [c for c in extra_cols if c not in base_cols]
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow([csv_safe(h) for h in header])
        for row in table:
            enriched = dict(row)
            enriched["小標本閾値"] = active_settings.small_n_threshold
            enriched["欠損率警告閾値"] = missing_th_str
            enriched["出典"] = SOURCE_CREDIT
            writer.writerow([
                csv_safe("" if enriched.get(col) is None else str(enriched.get(col)))
                for col in header
            ])
        return file_name, buf.getvalue()

    def _find_default_csv_files(self) -> list[Path]:
        files = sorted(self.default_raw_dir.glob("**/*.csv"))
        return [p for p in files if "変数リスト" not in p.name]

    def _read_many_paths(self, paths: list[Path]) -> pl.DataFrame:
        frames = [self._read_single_csv_path(path) for path in paths]
        return self._align_and_concat(frames)

    def _read_single_csv_path(self, path: Path) -> pl.DataFrame:
        frame = pl.read_csv(
            path,
            encoding="utf8-lossy",
            ignore_errors=True,
            infer_schema_length=2000,
            null_values=["", "NA", "N/A", "-", "-99", "-999"],
        )
        frame = self._normalize_first_column_name(frame)
        frame = frame.with_columns(pl.lit(str(path.relative_to(self.project_root))).alias("source_file"))
        return frame

    def _read_single_csv_bytes(self, content: bytes, source_name: str) -> pl.DataFrame:
        frame = pl.read_csv(
            io.BytesIO(content),
            encoding="utf8-lossy",
            ignore_errors=True,
            infer_schema_length=2000,
            null_values=["", "NA", "N/A", "-", "-99", "-999"],
        )
        frame = self._normalize_first_column_name(frame)
        frame = frame.with_columns(pl.lit(source_name).alias("source_file"))
        return frame

    def _align_and_concat(self, frames: list[pl.DataFrame]) -> pl.DataFrame:
        all_columns: list[str] = []
        seen = set()
        for frame in frames:
            for col in frame.columns:
                if col in seen:
                    continue
                seen.add(col)
                all_columns.append(col)

        aligned: list[pl.DataFrame] = []
        for frame in frames:
            missing = [c for c in all_columns if c not in frame.columns]
            if missing:
                frame = frame.with_columns([pl.lit(None).alias(c) for c in missing])
            aligned.append(frame.select(all_columns))

        return pl.concat(aligned, how="vertical_relaxed")

    def _normalize_first_column_name(self, frame: pl.DataFrame) -> pl.DataFrame:
        if not frame.columns:
            return frame

        first = frame.columns[0]
        normalized = first.lstrip("\ufeff")
        if normalized != first and normalized not in frame.columns:
            frame = frame.rename({first: normalized})
        return frame

    def _prepare_dataset(self, df: pl.DataFrame) -> pl.DataFrame:
        round_map = self._metadata.category_map("調査回")
        survey_map = self._metadata.category_map("調査種別")
        nationality_map = self._metadata.category_map("A1")
        nationality_map_21 = self._metadata.category_map("国籍･地域_c")
        port_map = self._metadata.category_map("FS1")
        sex_age_map = self._metadata.category_map("性年代")

        round_code = self._coalesce_utf8(df, ["調査回"])
        survey_code = self._coalesce_utf8(df, ["調査種別"])
        nationality_code_a1 = self._coalesce_utf8(df, ["A1"])
        nationality_code_21 = self._coalesce_utf8(df, ["国籍･地域_c"])
        sex_age_code = self._coalesce_utf8(df, ["性年代"])

        entry_port_code = self._coalesce_utf8(df, ["入国港", "FS1_2", "FS1"])
        exit_port_code = self._coalesce_utf8(df, ["出国港", "FS1_1", "FS1"])

        route_cols = self._detect_route_columns(df)
        self._route_columns = route_cols

        pref_code_cols = [c for c in df.columns if c.endswith("_pref")]
        self._pref_code_columns = pref_code_cols
        self._pref_flag_columns = {
            col.split("D1_pref_")[-1]: col
            for col in df.columns
            if col.startswith("D1_pref_")
        }

        satisfaction_cols = self._detect_satisfaction_columns(df)
        self._satisfaction_columns = satisfaction_cols

        expense_cols = {
            "spending_accommodation": self._find_columns_by_prefix(df, ["C4a_"]),
            "spending_food": self._find_columns_by_prefix(df, ["C4b_"]),
            "spending_transport": self._find_columns_by_prefix(
                df,
                ["C4c_", "C4d_", "C4e_", "C4f_", "C4g_", "C4h_"],
            ),
            "spending_entertainment": self._find_columns_by_prefix(df, ["C4i_"]),
            "spending_shopping": self._find_columns_by_prefix(df, ["C4j_"]),
        }
        f2_total_columns = [c for c in df.columns if re.match(r"^F2[a-j]_\d+$", c)]

        prepared = df.with_columns(
            pl.int_range(0, pl.len()).alias("record_id"),
            round_code.alias("survey_round_code"),
            survey_code.alias("survey_type_code"),
            nationality_code_a1.alias("nationality_code_a1"),
            nationality_code_21.alias("nationality_code_21"),
            sex_age_code.alias("sex_age_code"),
            entry_port_code.alias("entry_port_code"),
            exit_port_code.alias("exit_port_code"),
            self._coalesce_numeric(df, ["滞在日数", "滞在日数_c"]).alias("travel_days"),
        )

        prepared = prepared.with_columns(
            self._map_with_fallback(pl.col("survey_round_code"), round_map).alias("survey_round_label"),
            self._map_with_fallback(pl.col("survey_type_code"), survey_map).alias("survey_type_label"),
            self._map_nationality(
                pl.col("nationality_code_a1"),
                pl.col("nationality_code_21"),
                nationality_map,
                nationality_map_21,
            ).alias("nationality_label"),
            self._map_with_fallback(pl.col("sex_age_code"), sex_age_map).alias("sex_age_label"),
            self._map_with_fallback(pl.col("entry_port_code"), port_map).alias("entry_port_label"),
            self._map_with_fallback(pl.col("exit_port_code"), port_map).alias("exit_port_label"),
        )

        first_pref_code_expr = self._first_prefecture_expr(df)
        prepared = prepared.with_columns(
            first_pref_code_expr.alias("first_prefecture_code"),
            self._map_prefecture(first_pref_code_expr).alias("first_prefecture_name"),
        )

        prepared = prepared.with_columns(
            *[
                self._sum_numeric_expr(columns, name)
                for name, columns in expense_cols.items()
            ]
        )

        base_total_expr = (
            pl.col("spending_accommodation")
            + pl.col("spending_food")
            + pl.col("spending_transport")
            + pl.col("spending_entertainment")
            + pl.col("spending_shopping")
        )
        if f2_total_columns:
            f2_total_expr: pl.Expr = pl.sum_horizontal(
                [pl.col(c).cast(pl.Float64, strict=False).fill_null(0.0) for c in f2_total_columns]
            ).cast(pl.Float64)
        else:
            f2_total_expr = pl.lit(None, dtype=pl.Float64)

        fallback_total_expr = pl.coalesce(
            [
                self._coalesce_numeric(df, ["C4総額_全国", "F_g"]),
                f2_total_expr,
            ]
        )

        prepared = prepared.with_columns(
            pl.when(base_total_expr > 0)
            .then(base_total_expr)
            .otherwise(pl.coalesce([fallback_total_expr, base_total_expr]))
            .alias("total_spending")
        )

        if satisfaction_cols:
            prepared = prepared.with_columns(
                pl.sum_horizontal(
                    [
                        pl.when(pl.col(c).cast(pl.Float64, strict=False).fill_null(0.0) > 0)
                        .then(1)
                        .otherwise(0)
                        for c in satisfaction_cols
                    ]
                )
                .cast(pl.Float64)
                .alias("satisfaction_score")
            )
        else:
            prepared = prepared.with_columns(pl.lit(None, dtype=pl.Float64).alias("satisfaction_score"))

        prepared = prepared.with_columns(
            pl.col("survey_round_label")
            .str.extract(r"(\\d{4})年", 1)
            .cast(pl.Int32, strict=False)
            .alias("year"),
            pl.when(pl.col("survey_round_label").str.contains("1-3"))
            .then(1)
            .when(pl.col("survey_round_label").str.contains("4-6"))
            .then(2)
            .when(pl.col("survey_round_label").str.contains("7-9"))
            .then(3)
            .when(pl.col("survey_round_label").str.contains("10-12"))
            .then(4)
            .otherwise(None)
            .cast(pl.Int32)
            .alias("quarter"),
        )

        return prepared

    def _coalesce_utf8(self, df: pl.DataFrame, candidates: list[str]) -> pl.Expr:
        exprs = [pl.col(c).cast(pl.Utf8) for c in candidates if c in df.columns]
        if not exprs:
            return pl.lit(None, dtype=pl.Utf8)
        return pl.coalesce(exprs)

    def _coalesce_numeric(self, df: pl.DataFrame, candidates: list[str]) -> pl.Expr:
        exprs = [pl.col(c).cast(pl.Float64, strict=False) for c in candidates if c in df.columns]
        if not exprs:
            return pl.lit(None, dtype=pl.Float64)
        return pl.coalesce(exprs)

    def _sum_numeric_expr(self, columns: list[str], alias: str) -> pl.Expr:
        if not columns:
            return pl.lit(0.0).alias(alias)

        return pl.sum_horizontal(
            [pl.col(c).cast(pl.Float64, strict=False).fill_null(0.0) for c in columns]
        ).alias(alias)

    def _map_with_fallback(self, expr: pl.Expr, mapping: dict[str, str]) -> pl.Expr:
        return expr.map_elements(
            lambda v: self._map_value(v, mapping),
            return_dtype=pl.Utf8,
        )

    def _map_nationality(
        self,
        a1_expr: pl.Expr,
        c21_expr: pl.Expr,
        a1_map: dict[str, str],
        c21_map: dict[str, str],
    ) -> pl.Expr:
        return pl.struct(a1_expr.alias("a1"), c21_expr.alias("c21")).map_elements(
            lambda row: self._lookup_mapping(row.get("a1"), a1_map)
            or self._lookup_mapping(row.get("c21"), c21_map)
            or self._clean_text(row.get("c21"))
            or self._safe_free_text(row.get("a1"))
            or "不明",
            return_dtype=pl.Utf8,
        )

    def _map_prefecture(self, expr: pl.Expr) -> pl.Expr:
        pref_map = {str(k): str(v) for k, v in self._metadata.prefectures.items()}
        return expr.map_elements(lambda v: self._map_value(v, pref_map), return_dtype=pl.Utf8)

    def _first_prefecture_expr(self, df: pl.DataFrame) -> pl.Expr:
        ordered = self._ordered_prefecture_columns(df)
        if not ordered:
            return pl.lit(None, dtype=pl.Utf8)
        return pl.coalesce([pl.col(c).cast(pl.Utf8) for c in ordered])

    def _ordered_prefecture_columns(self, df: pl.DataFrame) -> list[str]:
        patterns = [
            re.compile(r"^C1_(入国_pref|\d+_pref|出国_pref)$"),
            re.compile(r"^D1_(入国_pref|\d+_pref|出国_pref)$"),
            re.compile(r"^F1_\d+_pref$"),
        ]
        candidates = [c for c in df.columns if any(pattern.match(c) for pattern in patterns)]

        def key(col: str) -> tuple[int, int, int]:
            if col.startswith("C1_"):
                family = 0
            elif col.startswith("D1_"):
                family = 1
            else:
                family = 2

            if "_入国_pref" in col:
                return (family, 0, 0)
            if "_出国_pref" in col:
                return (family, 2, 999)

            m = re.search(r"_(\d+)_pref$", col)
            idx = int(m.group(1)) if m else 500
            return (family, 1, idx)

        return sorted(candidates, key=key)

    def _detect_route_columns(self, df: pl.DataFrame) -> list[str]:
        patterns = [
            re.compile(r"^C1_(入国_pref|\d+_pref|出国_pref)$"),
            re.compile(r"^D1_(入国_pref|\d+_pref|出国_pref)$"),
            re.compile(r"^F1_\d+_pref$"),
        ]

        cols = [
            col
            for col in df.columns
            if any(pattern.match(col) for pattern in patterns)
        ]

        def key(col: str) -> tuple[int, int, str]:
            if col.startswith("C1_"):
                family = 0
            elif col.startswith("D1_"):
                family = 1
            else:
                family = 2

            if "入国" in col:
                return (family, 0, col)
            if "出国" in col:
                return (family, 999, col)
            m = re.search(r"_(\d+)", col)
            idx = int(m.group(1)) if m else 500
            return (family, idx, col)

        return sorted(cols, key=key)

    def _stage_node_name(self, stage: int, label: str) -> str:
        return f"{stage:02d}|{label}"

    def _stage_node_sort_key(self, node_name: str) -> tuple[int, str]:
        m = re.match(r"^(\d+)\|(.*)$", node_name)
        if not m:
            return (999, node_name)
        return (int(m.group(1)), m.group(2))

    def _detect_satisfaction_columns(self, df: pl.DataFrame) -> list[str]:
        variables = self._metadata.variable_defs
        cols: list[str] = []
        for key, item in variables.items():
            label = str(item.get("label", ""))
            if "満足した理由" not in label:
                continue
            if key.endswith("FA") or key.endswith("NA"):
                continue
            if key in df.columns:
                cols.append(key)

        return cols

    def _find_columns_by_prefix(self, df: pl.DataFrame, prefixes: list[str]) -> list[str]:
        return [c for c in df.columns if any(c.startswith(prefix) for prefix in prefixes)]

    def _apply_filters(self, df: pl.DataFrame, filters: GlobalFilters) -> pl.DataFrame:
        filtered = df

        if filters.survey_rounds:
            filtered = filtered.filter(pl.col("survey_round_label").is_in(filters.survey_rounds))

        if filters.nationalities:
            filtered = filtered.filter(pl.col("nationality_label").is_in(filters.nationalities))

        if filters.entry_ports:
            filtered = filtered.filter(pl.col("entry_port_label").is_in(filters.entry_ports))

        if filters.exit_ports:
            filtered = filtered.filter(pl.col("exit_port_label").is_in(filters.exit_ports))

        if filters.prefectures:
            pref_map = {str(k): str(v) for k, v in self._metadata.prefectures.items()}
            reverse_pref = {v: k for k, v in pref_map.items()}

            selected_names = set(filters.prefectures)
            selected_codes = {
                reverse_pref[name]
                for name in selected_names
                if name in reverse_pref
            }

            for item in filters.prefectures:
                if item in pref_map:
                    selected_codes.add(item)

            exprs: list[pl.Expr] = []
            for col in self._pref_code_columns:
                exprs.append(pl.col(col).cast(pl.Utf8).is_in(list(selected_codes)))

            for code in selected_codes:
                flag_col = self._pref_flag_columns.get(code)
                if flag_col:
                    exprs.append(pl.col(flag_col).cast(pl.Float64, strict=False).fill_null(0.0) > 0)

            if exprs:
                filtered = filtered.filter(pl.any_horizontal(exprs))

        return filtered

    def _reason_label_map(self) -> dict[str, str]:
        labels: dict[str, str] = {}
        for key in self._satisfaction_columns:
            item = self._metadata.variable_defs.get(key, {})
            raw = str(item.get("label", key))
            label = raw.split("】")[-1]
            labels[key] = label
        return labels

    def _unique_text(self, df: pl.DataFrame, column: str) -> list[str]:
        if column not in df.columns:
            return []

        values = (
            df.select(pl.col(column).cast(pl.Utf8).alias(column))
            .drop_nulls()
            .unique()
            .to_series()
            .to_list()
        )
        cleaned_values = [self._clean_text(v) for v in values]
        cleaned = sorted({v for v in cleaned_values if v is not None})
        return cleaned

    def _decode_location(self, column: str, value: Any) -> str | None:
        val = self._clean_text(value)
        if not val:
            return None

        if column.endswith("_pref"):
            return self._map_value(val, {str(k): str(v) for k, v in self._metadata.prefectures.items()}) or val

        if column.startswith("D1_"):
            place = self._metadata.places.get(val)
            if isinstance(place, dict):
                return str(place.get("name") or place.get("prefecture") or val)
            return val

        return val

    def _map_value(self, value: Any, mapping: dict[str, str]) -> str | None:
        val = self._clean_text(value)
        if not val:
            return None

        if val in mapping:
            return mapping[val]

        trimmed = val.rstrip(".0") if re.match(r"^-?\d+\.0$", val) else val
        if trimmed in mapping:
            return mapping[trimmed]

        return val

    def _lookup_mapping(self, value: Any, mapping: dict[str, str]) -> str | None:
        val = self._clean_text(value)
        if not val:
            return None

        if val in mapping:
            return mapping[val]

        trimmed = val.rstrip(".0") if re.match(r"^-?\d+\.0$", val) else val
        if trimmed in mapping:
            return mapping[trimmed]

        return None

    def _safe_free_text(self, value: Any) -> str | None:
        val = self._clean_text(value)
        if not val:
            return None
        # A1 全国調査では日付値が入る場合があるため、国籍ラベルとして使わない
        if "/" in val and re.search(r"\d", val):
            return None
        return val

    def _clean_text(self, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        if text.lower() in {"nan", "none", "null"}:
            return None
        return text

    def _read_json_upload(self, upload: UploadFile | None) -> dict[str, Any] | None:
        if upload is None:
            return None

        content = upload.file.read()
        if not content:
            return None
        return json.loads(content.decode("utf-8"))
