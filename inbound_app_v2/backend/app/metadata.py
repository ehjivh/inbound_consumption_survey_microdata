from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class MetadataBundle:
    def __init__(self, variables: dict[str, Any], places: dict[str, Any], prefectures: dict[str, Any]):
        self.variables = variables
        self.places = places
        self.prefectures = prefectures

    @property
    def variable_defs(self) -> dict[str, Any]:
        return self.variables.get("variables", self.variables)

    def category_map(self, variable: str) -> dict[str, str]:
        entry = self.variable_defs.get(variable)
        if not entry:
            return {}
        categories = entry.get("categories", {})
        return {str(k): str(v) for k, v in categories.items()}


def load_metadata_files(
    metadata_dir: Path,
    inbound_json: str = "inbound_survey_metadata.json",
    places_json: str = "places.json",
    prefectures_json: str = "prefectures.json",
) -> MetadataBundle:
    with (metadata_dir / inbound_json).open("r", encoding="utf-8") as f:
        variables = json.load(f)

    with (metadata_dir / places_json).open("r", encoding="utf-8") as f:
        places = json.load(f)

    with (metadata_dir / prefectures_json).open("r", encoding="utf-8") as f:
        prefectures = json.load(f)

    return MetadataBundle(variables=variables, places=places, prefectures=prefectures)


def load_metadata_from_objects(
    inbound_metadata: dict[str, Any],
    places: dict[str, Any],
    prefectures: dict[str, Any],
) -> MetadataBundle:
    return MetadataBundle(variables=inbound_metadata, places=places, prefectures=prefectures)
