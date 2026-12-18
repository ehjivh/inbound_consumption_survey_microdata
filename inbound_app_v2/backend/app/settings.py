"""集計設定の検証と永続化（D-08・付記2-3）。

保存先は利用者環境内 data_local/settings.json（registry.root 配下、
環境変数 INBOUND_DATA_DIR に追随）。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .aggregate.core import AggregateSettings, DEFAULT_SMALL_N_THRESHOLD
from .ingest.missing import DEFAULT_MISSING_RATE_THRESHOLD

VALID_SMALL_N_MODES = ("warn", "suppress")
MIN_SMALL_N_THRESHOLD = 1
MAX_SMALL_N_THRESHOLD = 1000


class SettingsError(ValueError):
    """設定値の検証エラー（APIではHTTP 400に変換する）。"""


def default_settings() -> AggregateSettings:
    return AggregateSettings(
        weighted=True,
        small_n_threshold=DEFAULT_SMALL_N_THRESHOLD,
        small_n_mode="warn",
        missing_rate_threshold=DEFAULT_MISSING_RATE_THRESHOLD,
    )


def validate_settings(raw: dict[str, Any],
                      base: AggregateSettings | None = None) -> AggregateSettings:
    """設定辞書を検証し AggregateSettings を返す。範囲外・不正型は SettingsError。"""
    if not isinstance(raw, dict):
        raise SettingsError("設定はJSONオブジェクトで指定してください")
    current = base or default_settings()

    # weighted
    if "weighted" in raw and raw["weighted"] is not None:
        w = raw["weighted"]
        if not isinstance(w, bool):
            raise SettingsError("weighted は真偽値（true / false）で指定してください")
        weighted = w
    else:
        weighted = current.weighted

    # small_n_threshold: 1〜1000 の整数（bool・floatは拒否）
    if "small_n_threshold" in raw and raw["small_n_threshold"] is not None:
        val = raw["small_n_threshold"]
        if isinstance(val, bool) or not isinstance(val, int):
            raise SettingsError("小標本閾値（small_n_threshold）は1〜1000の整数で指定してください")
        if not (MIN_SMALL_N_THRESHOLD <= val <= MAX_SMALL_N_THRESHOLD):
            raise SettingsError("小標本閾値（small_n_threshold）は1〜1000の整数で指定してください")
        small_n_threshold = val
    else:
        small_n_threshold = current.small_n_threshold

    # small_n_mode: warn / suppress
    if "small_n_mode" in raw and raw["small_n_mode"] is not None:
        mode = raw["small_n_mode"]
        if not isinstance(mode, str) or mode not in VALID_SMALL_N_MODES:
            raise SettingsError("小標本挙動（small_n_mode）は 'warn' または 'suppress' を指定してください")
        small_n_mode = mode
    else:
        small_n_mode = current.small_n_mode

    # missing_rate_threshold: 0〜1 の数値（bool・NaN・Infは拒否）
    if "missing_rate_threshold" in raw and raw["missing_rate_threshold"] is not None:
        mrt = raw["missing_rate_threshold"]
        if isinstance(mrt, bool) or not isinstance(mrt, (int, float)):
            raise SettingsError("欠損率警告閾値（missing_rate_threshold）は0〜1の数値で指定してください")
        mrt_f = float(mrt)
        if not math.isfinite(mrt_f) or not (0.0 <= mrt_f <= 1.0):
            raise SettingsError("欠損率警告閾値（missing_rate_threshold）は0〜1の範囲で指定してください")
        missing_rate_threshold = mrt_f
    else:
        missing_rate_threshold = current.missing_rate_threshold

    return AggregateSettings(
        weighted=weighted,
        small_n_threshold=small_n_threshold,
        small_n_mode=small_n_mode,  # type: ignore[arg-type]
        missing_rate_threshold=missing_rate_threshold,
    )


class SettingsStore:
    """利用者環境内 data_local/settings.json の読み書き。"""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "settings.json"

    def load(self) -> AggregateSettings:
        if not self.path.exists():
            return default_settings()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return default_settings()
        try:
            return validate_settings(data, base=default_settings())
        except SettingsError:
            return default_settings()

    def save(self, raw: dict[str, Any]) -> AggregateSettings:
        current = self.load()
        validated = validate_settings(raw, base=current)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(validated.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return validated

    def reset(self) -> AggregateSettings:
        defaults = default_settings()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(defaults.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return defaults
