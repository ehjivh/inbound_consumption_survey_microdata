"""Phase 1 取り込み基盤: 変数リスト駆動スキーマ解決と期×調査レジストリ。"""
from .missing import MissingBreakdown, MissingSpec
from .registry import DatasetRegistry, IngestError
from .variable_list import VariableList, parse_variable_list

__all__ = ["DatasetRegistry", "IngestError", "MissingBreakdown", "MissingSpec",
           "VariableList", "parse_variable_list"]
