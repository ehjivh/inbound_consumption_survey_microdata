"""Phase 2 集計エンジン: ウェイトバック標準集計と基本指標セット。"""
from .core import AggregateSettings, Cell
from .service import AggregateError, aggregate_indicators

__all__ = ["AggregateError", "AggregateSettings", "Cell", "aggregate_indicators"]
