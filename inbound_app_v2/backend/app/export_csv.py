"""サーバー強制の集計表CSVエクスポート（V-05・付記2-7）。

出典表記・メタデータ行・必須列（有効n、欠損n、欠損率、使用閾値、フラグ、
出典、値・単位・分母定義）をサーバー側で強制付与し、表示抑制セルの値が
CSVへ漏れないことを保証する。文字コードはExcel対応のUTF-8 BOM付き。
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timezone
from typing import Any

from .aggregate.core import AggregateSettings
from .ingest.registry import SOURCE_CREDIT

SUPPRESSED_FLAG = "表示抑制（標本不足）"

_NUMERIC_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?%?$")


def csv_safe(value):
    """Excelの数式インジェクション防止。数値文字列はそのまま、= + - @ 等で
    始まる文字列には先頭にアポストロフィを付けて文字列として開かせる。"""
    if not isinstance(value, str) or not value:
        return value
    stripped = value.lstrip("\t\r")
    if stripped[:1] in ("=", "+", "-", "@", "|", "%") and not _NUMERIC_RE.match(stripped):
        return "'" + value
    return value


def _fmt_num(val: Any) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, bool):
        return ""
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return f"{val:.6g}" if abs(val) >= 1e9 else f"{val:.6f}".rstrip("0").rstrip(".")
    return str(val)


def _fmt_rate(val: Any) -> str:
    if val is None or val == "":
        return ""
    try:
        return f"{float(val) * 100:.1f}%"
    except (TypeError, ValueError):
        return ""


def _fmt_int(val: Any) -> str:
    if val is None or val == "":
        return ""
    try:
        return str(int(val))
    except (TypeError, ValueError):
        return ""


def _int_or_none(val: Any) -> int | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _extract_cell_fields(cell: dict[str, Any] | None,
                         settings: AggregateSettings) -> dict[str, Any]:
    """セル辞書を正規化し、表示抑制時は必ず値を空にしてフラグを保証する。"""
    c = cell or {}
    flags = [str(f) for f in (c.get("flags") or []) if f]
    unit = str(c.get("unit") or "")
    denominator = str(c.get("denominator") or "")
    n_total = _int_or_none(c.get("n_total"))
    n_valid = _int_or_none(c.get("n_valid"))
    n_matched = _int_or_none(c.get("n_matched"))
    n_unknown = _int_or_none(c.get("n_unknown"))
    n_not_applicable = _int_or_none(c.get("n_not_applicable"))
    n_unspent = _int_or_none(c.get("n_unspent"))
    n_blank = _int_or_none(c.get("n_blank"))

    # 欠損n（不明＋空欄）
    n_missing: int | None
    if c.get("n_missing") is not None:
        n_missing = _int_or_none(c.get("n_missing"))
    elif n_unknown is not None or n_blank is not None:
        n_missing = (n_unknown or 0) + (n_blank or 0)
    else:
        n_missing = None

    # サーバー側での表示抑制の再強制（呼び出し側が誤って値を渡しても漏らさない）
    suppressed = bool(c.get("suppressed")) or (SUPPRESSED_FLAG in flags)
    if not suppressed and settings.small_n_mode == "suppress":
        if n_valid is not None and n_valid < settings.small_n_threshold:
            suppressed = True
        elif (n_matched is not None and n_matched < settings.small_n_threshold
              and "小標本警告" in flags):
            suppressed = True

    value = None if suppressed else c.get("value")
    if suppressed and SUPPRESSED_FLAG not in flags:
        flags.append(SUPPRESSED_FLAG)

    return {
        "value": value,
        "suppressed": suppressed,
        "unit": unit,
        "denominator": denominator,
        "n_total": n_total,
        "n_valid": n_valid,
        "n_matched": n_matched,
        "n_missing": n_missing,
        "n_unknown": n_unknown,
        "n_not_applicable": n_not_applicable,
        "n_unspent": n_unspent,
        "n_blank": n_blank,
        "missing_rate": c.get("missing_rate"),
        "missing_rate_weighted": c.get("missing_rate_weighted"),
        "flags": flags,
        "note": str(c.get("note") or ""),
    }


def _metadata_header_lines(title: str, settings: AggregateSettings,
                           metadata: dict[str, Any] | None = None) -> list[str]:
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    weighted_label = "ウェイトバック集計" if settings.weighted else "非加重（参考）"
    mode_label = "表示抑制（suppress）" if settings.small_n_mode == "suppress" else "警告付き表示（warn）"
    clean_title = str(title or "").replace("\r", " ").replace("\n", " ")
    lines = [
        f"# 出典: {SOURCE_CREDIT}",
        f"# 表題: {clean_title}",
        f"# 生成日時: {now_iso}",
        f"# 集計方式: {weighted_label}",
        f"# 小標本閾値: {settings.small_n_threshold}",
        f"# 小標本挙動: {mode_label}",
        f"# 欠損率警告閾値: {settings.missing_rate_threshold * 100:.1f}%",
    ]
    for k, v in (metadata or {}).items():
        if v is None or v == "":
            continue
        clean_k = str(k).replace("\n", " ").replace("\r", " ")
        clean_v = str(v).replace("\n", " ").replace("\r", " ")
        lines.append(f"# {clean_k}: {clean_v}")
    return lines


def build_cells_csv(
    title: str,
    rows: list[dict[str, Any]],
    settings: AggregateSettings,
    *,
    mode: str = "single",
    extra_columns: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    target_label: str = "対象",
    comparison_label: str = "比較",
) -> str:
    """集計結果行からUTF-8 CSV文字列（メタデータ行＋必須列＋出典列）を生成する。

    BOM（\\ufeff）付き文字列を返す。Excelで文字化けせず開ける。
    """
    extra_cols = [str(c) for c in (extra_columns or []) if str(c).strip()]
    threshold_str = str(settings.small_n_threshold)
    missing_th_str = f"{settings.missing_rate_threshold * 100:.1f}%"

    buf = io.StringIO()
    for line in _metadata_header_lines(title, settings, metadata):
        buf.write(line + "\n")

    writer = csv.writer(buf, lineterminator="\n")

    if mode == "compare":
        header = (
            ["セクション", "項目"]
            + extra_cols
            + [
                f"{target_label}_値",
                f"{comparison_label}_値",
                "差",
                "比（対象÷比較）",
                "構成比差（pt）",
                "単位",
                "分母定義",
                "有効n",
                "該当n",
                "欠損n",
                "不明n",
                "非該当n",
                "未支出n",
                "空欄n",
                "欠損率",
                "欠損率（加重）",
                f"{comparison_label}_有効n",
                f"{comparison_label}_該当n",
                f"{comparison_label}_欠損n",
                f"{comparison_label}_欠損率",
                "欠損率差（pt）",
                "小標本閾値",
                "欠損率警告閾値",
                "フラグ",
                "注記",
                "出典",
            ]
        )
        writer.writerow([csv_safe(h) for h in header])
        for row in rows:
            t_info = _extract_cell_fields(row.get("target"), settings)
            c_info = _extract_cell_fields(row.get("comparison"), settings)
            any_suppressed = t_info["suppressed"] or c_info["suppressed"]

            # どちらかが抑制された場合は差・比・構成比差も空欄にし逆算を防ぐ
            diff_val = "" if any_suppressed else _fmt_num(row.get("diff"))
            ratio_val = "" if any_suppressed else _fmt_num(row.get("ratio"))
            share_diff = "" if any_suppressed else _fmt_num(row.get("share_diff_points"))
            mr_diff = row.get("missing_rate_diff")
            mr_diff_str = "" if mr_diff is None else f"{float(mr_diff) * 100:.1f}"

            merged_flags: list[str] = []
            for f in (row.get("flags") or []):
                fs = str(f)
                if fs and fs not in merged_flags:
                    merged_flags.append(fs)
            if t_info["suppressed"] and f"対象：{SUPPRESSED_FLAG}" not in merged_flags \
                    and SUPPRESSED_FLAG not in merged_flags:
                merged_flags.append(f"対象：{SUPPRESSED_FLAG}")
            if c_info["suppressed"] and f"比較：{SUPPRESSED_FLAG}" not in merged_flags \
                    and SUPPRESSED_FLAG not in merged_flags:
                merged_flags.append(f"比較：{SUPPRESSED_FLAG}")
            # 必須要件: 表示抑制されたセルはフラグに「表示抑制（標本不足）」を含む
            if any_suppressed and not any(SUPPRESSED_FLAG in f for f in merged_flags):
                merged_flags.append(SUPPRESSED_FLAG)

            extra_map = row.get("extra") or {}
            note_bits = [x for x in (row.get("note"), t_info["note"], c_info["note"]) if x]
            writer.writerow([csv_safe(v) for v in (
                [
                    str(row.get("section") or ""),
                    str(row.get("label") or ""),
                ]
                + [str(extra_map.get(col, "") if extra_map.get(col) is not None else "") for col in extra_cols]
                + [
                    _fmt_num(t_info["value"]),
                    _fmt_num(c_info["value"]),
                    diff_val,
                    ratio_val,
                    share_diff,
                    t_info["unit"] or c_info["unit"],
                    t_info["denominator"] or c_info["denominator"],
                    _fmt_int(t_info["n_valid"]),
                    _fmt_int(t_info["n_matched"]),
                    _fmt_int(t_info["n_missing"]),
                    _fmt_int(t_info["n_unknown"]),
                    _fmt_int(t_info["n_not_applicable"]),
                    _fmt_int(t_info["n_unspent"]),
                    _fmt_int(t_info["n_blank"]),
                    _fmt_rate(t_info["missing_rate"]),
                    _fmt_rate(t_info["missing_rate_weighted"]),
                    _fmt_int(c_info["n_valid"]),
                    _fmt_int(c_info["n_matched"]),
                    _fmt_int(c_info["n_missing"]),
                    _fmt_rate(c_info["missing_rate"]),
                    mr_diff_str,
                    threshold_str,
                    missing_th_str,
                    " / ".join(merged_flags),
                    "；".join(dict.fromkeys(note_bits)),
                    SOURCE_CREDIT,
                ])])
    else:
        header = (
            ["セクション", "項目"]
            + extra_cols
            + [
                "値",
                "単位",
                "分母定義",
                "全体n",
                "有効n",
                "該当n",
                "欠損n",
                "不明n",
                "非該当n",
                "未支出n",
                "空欄n",
                "欠損率",
                "欠損率（加重）",
                "小標本閾値",
                "欠損率警告閾値",
                "フラグ",
                "注記",
                "出典",
            ]
        )
        writer.writerow([csv_safe(h) for h in header])
        for row in rows:
            cell_raw = row.get("cell") if isinstance(row.get("cell"), dict) else row
            info = _extract_cell_fields(cell_raw, settings)
            merged_flags = list(info["flags"])
            for f in (row.get("flags") or []):
                fs = str(f)
                if fs and fs not in merged_flags:
                    merged_flags.append(fs)
            if info["suppressed"] and SUPPRESSED_FLAG not in merged_flags:
                merged_flags.append(SUPPRESSED_FLAG)

            extra_map = row.get("extra") or {}
            note = str(row.get("note") or info["note"] or "")
            writer.writerow([csv_safe(v) for v in (
                [
                    str(row.get("section") or ""),
                    str(row.get("label") or ""),
                ]
                + [str(extra_map.get(col, "") if extra_map.get(col) is not None else "") for col in extra_cols]
                + [
                    _fmt_num(info["value"]),
                    info["unit"] or str(row.get("unit") or ""),
                    info["denominator"] or str(row.get("denominator") or ""),
                    _fmt_int(info["n_total"]),
                    _fmt_int(info["n_valid"]),
                    _fmt_int(info["n_matched"]),
                    _fmt_int(info["n_missing"]),
                    _fmt_int(info["n_unknown"]),
                    _fmt_int(info["n_not_applicable"]),
                    _fmt_int(info["n_unspent"]),
                    _fmt_int(info["n_blank"]),
                    _fmt_rate(info["missing_rate"]),
                    _fmt_rate(info["missing_rate_weighted"]),
                    threshold_str,
                    missing_th_str,
                    " / ".join(merged_flags),
                    note,
                    SOURCE_CREDIT,
                ])])

    return "\ufeff" + buf.getvalue()
