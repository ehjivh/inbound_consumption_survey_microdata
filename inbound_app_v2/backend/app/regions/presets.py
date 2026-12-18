"""地域プリセットと都道府県別目標標準誤差率区分（仕様書第3.2節・第7節）。

泉州定義は正本 src/preprocessor.py（SENSHU_PLACE_CODES、関西空港2790005除外、
is_kix、visited_osaka、kix_only_no_senshu）と同一とする。
目標標準誤差率は観光庁資料（B1地域調査の目標精度）に基づく:
5%が11都道府県、10%が11県、20%が25県。
"""
from __future__ import annotations

from ..aggregate.indicators import PREFECTURE_NAMES

# 目標標準誤差率区分（B1地域調査）
SE_RATE_5 = {1, 12, 13, 14, 23, 26, 27, 28, 29, 40, 47}
SE_RATE_10 = {9, 16, 17, 19, 20, 21, 22, 34, 42, 43, 44}


def target_se_rate(prefecture_no: int) -> float:
    """都道府県別目標標準誤差率（5/10/20%）。"""
    if prefecture_no in SE_RATE_5:
        return 0.05
    if prefecture_no in SE_RATE_10:
        return 0.10
    return 0.20


# 泉州地域の訪問地コード17件（正本 src/preprocessor.py と同一）
SENSHU_PLACES = [
    ("2710002", "堺市"), ("2710003", "岸和田市"), ("2710007", "泉大津市"),
    ("2710009", "貝塚市"), ("2710014", "泉佐野市"), ("2710020", "和泉市"),
    ("2710026", "高石市"), ("2710029", "泉南市"), ("2710033", "阪南市"),
    ("2710037", "忠岡町"), ("2710038", "熊取町"), ("2710039", "田尻町"),
    ("2710040", "岬町"),
    ("2780002", "堺"), ("2780007", "泉佐野"), ("2780008", "りんくうタウン"),
    ("2790003", "堺泉北港"),
]
KANSAI_AIRPORT_PLACE_CODE = "2790005"  # 関西空港（泉州訪問とみなさない）


def _place(code: str, name: str, prefecture_no: int | None = 27) -> dict:
    return {"code": code, "name": name, "prefecture_no": prefecture_no}


def preset_definitions() -> list[dict]:
    """プリセット地域定義（読み取り専用）。"""
    senshu_codes = [_place(c, n) for c, n in SENSHU_PLACES]
    presets = [
        {
            "id": "preset:senshu", "name": "泉州地域訪問者",
            "description": "泉州エリア（市町13＋スポット4）を訪問・滞在した旅行者。"
                           "関西空港（2790005）の通過のみは含めない（正本定義）。",
            "prefecture_nos": [], "places": senshu_codes,
            "airport_codes": [], "exclude_place_codes": [KANSAI_AIRPORT_PLACE_CODE],
            "must_match_airport_codes": [], "exclude_if_place_codes": [],
            "preset": True,
        },
        {
            "id": "preset:kix_users", "name": "KIX利用者",
            "description": "関西空港を出発空港として利用した旅行者（FS1にKIXまたは関西を含む、正本定義）。",
            "prefecture_nos": [], "places": [],
            "airport_codes": ["KIX", "関西"], "exclude_place_codes": [],
            "must_match_airport_codes": [], "exclude_if_place_codes": [],
            "preset": True,
        },
        {
            "id": "preset:osaka_visitors", "name": "大阪府訪問者",
            "description": "KIX利用者、または大阪府を訪問・滞在した旅行者（正本定義）。",
            "prefecture_nos": [27], "places": [],
            "airport_codes": ["KIX", "関西"], "exclude_place_codes": [],
            "must_match_airport_codes": [], "exclude_if_place_codes": [],
            "preset": True,
        },
        {
            "id": "preset:kix_only", "name": "KIX通過のみ",
            "description": "KIX利用者のうち泉州への実訪問がない旅行者（正本定義）。",
            "prefecture_nos": [], "places": [],
            "airport_codes": [], "exclude_place_codes": [],
            "must_match_airport_codes": ["KIX", "関西"],
            "exclude_if_place_codes": [c for c, _ in SENSHU_PLACES],
            "preset": True,
        },
    ]
    for no, name in enumerate(PREFECTURE_NAMES, start=1):
        presets.append({
            "id": f"preset:prefecture:{no}", "name": name,
            "description": f"{name}を訪問した旅行者。"
                           f"B1目標標準誤差率{target_se_rate(no):.0%}区分。",
            "prefecture_nos": [no], "places": [],
            "airport_codes": [], "exclude_place_codes": [],
            "must_match_airport_codes": [], "exclude_if_place_codes": [],
            "preset": True, "target_se_rate": target_se_rate(no),
        })
    return presets
