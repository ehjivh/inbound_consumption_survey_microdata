"""ファイル名・フォルダ名からの調査種別・四半期・速報区分の判定。

表記揺れを吸収する: 「2024年4-6月期」「2024年04-06月期」、調査名の空白有無、
「（2次）」の有無。判定結果は利用者確認フローを経て確定する前提で、
確度（根拠）を併記する。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

_PERIOD_RE = re.compile(r"(20\d{2})年\s*0?(\d{1,2})\s*[-－~〜]\s*0?(\d{1,2})月期")
_SURVEY_RE = re.compile(r"(A1|B1|B2)\s*(全国調査|地域調査|クルーズ調査|クルーズ)?")
_SURVEY_NAMES = {"A1": "全国調査", "B1": "地域調査", "B2": "クルーズ調査"}


@dataclass
class Identity:
    survey: str | None        # A1 / B1 / B2
    year: int | None
    quarter: int | None       # 1..4（開始月から算出）
    period_label: str | None  # 例: 2024年4-6月期
    release: str | None       # 1次速報 / 2次速報 / 確報 / None
    evidence: list[str]

    @property
    def dataset_id(self) -> str | None:
        if self.survey and self.year and self.quarter:
            return f"{self.survey}_{self.year}Q{self.quarter}"
        return None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["dataset_id"] = self.dataset_id
        return d


def detect_identity(*names: str) -> Identity:
    text = " / ".join(names)
    evidence: list[str] = []
    survey = None
    m = _SURVEY_RE.search(text)
    if m:
        survey = m.group(1)
        evidence.append(f"調査種別={survey}（「{m.group(0)}」）")
    year = quarter = None
    period_label = None
    m = _PERIOD_RE.search(text)
    if m:
        year, start, end = int(m.group(1)), int(m.group(2)), int(m.group(3))
        quarter = (start - 1) // 3 + 1
        period_label = f"{year}年{start}-{end}月期"
        evidence.append(f"期間={period_label}（Q{quarter}）")
    release = None
    for key, label in [("2次", "2次速報"), ("1次", "1次速報"), ("確報", "確報")]:
        if key in text:
            release = label
            evidence.append(f"速報区分={label}")
            break
    return Identity(survey, year, quarter, period_label, release, evidence)


@dataclass
class Candidate:
    csv_path: str
    xlsx_path: str | None
    identity: Identity

    def to_dict(self) -> dict:
        return {"csv_path": self.csv_path, "xlsx_path": self.xlsx_path,
                "identity": self.identity.to_dict()}


def scan_folder(root: str | Path) -> list[Candidate]:
    """フォルダ一括配置の走査。個票CSVごとに同フォルダの変数リストxlsxを対応付ける。"""
    root = Path(root)
    candidates: list[Candidate] = []
    for csv in sorted(root.rglob("*.csv")):
        xlsx_list = sorted(csv.parent.glob("*.xlsx"))
        xlsx = next((x for x in xlsx_list if "変数リスト" in x.name), None)
        rel_parts = csv.relative_to(root).parts
        identity = detect_identity(*rel_parts, xlsx.name if xlsx else "")
        candidates.append(Candidate(str(csv), str(xlsx) if xlsx else None, identity))
    return candidates
