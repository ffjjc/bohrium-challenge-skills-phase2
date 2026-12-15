"""Task constraints read from the real case definition.

The constraint object is created once, before planning, and the same instance is
used by layout matching, deck building and final validation, so a hard requirement
cannot drift between stages. Conflicts are recorded, never silently satisfied.
"""
from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional

PAGE_KEYS = ("fixed_pages", "slide_count", "page_count", "pages", "slide_pages")
LANG_KEYS = ("language", "lang", "output_language")


class TaskConstraints:
    def __init__(self) -> None:
        self.fixed_pages: Optional[int] = None
        self.language: Optional[str] = None
        self.audience: Optional[str] = None
        self.duration_minutes: Optional[float] = None
        self.must_keep: List[str] = []
        self.must_not_change: List[str] = []
        self.source: Dict[str, object] = {}
        self.conflicts: List[Dict[str, object]] = []

    def to_dict(self) -> Dict[str, object]:
        return {
            "fixed_pages": self.fixed_pages,
            "language": self.language,
            "audience": self.audience,
            "duration_minutes": self.duration_minutes,
            "must_keep": self.must_keep,
            "must_not_change": self.must_not_change,
            "source": self.source,
            "conflicts": self.conflicts,
        }

    def check_plan(self, planned_pages: int, source_pages: Optional[int]) -> List[Dict[str, object]]:
        conflicts = []
        if self.fixed_pages is not None and planned_pages != self.fixed_pages:
            conflicts.append({"code": "page_count_unmet", "required": self.fixed_pages,
                              "planned": planned_pages, "source_pages": source_pages})
        self.conflicts.extend(conflicts)
        return conflicts

    def check_deck(self, slide_count: int) -> List[Dict[str, object]]:
        conflicts = []
        if self.fixed_pages is not None and slide_count != self.fixed_pages:
            conflicts.append({"code": "deck_page_count_unmet", "required": self.fixed_pages,
                              "actual": slide_count})
        self.conflicts.extend(conflicts)
        return conflicts

    def apply_policy(self, policy: Dict[str, object]) -> Dict[str, object]:
        if self.fixed_pages is not None:
            policy["fixed_page_count"] = self.fixed_pages
            policy["allow_add_pages"] = False
        return policy


def _first_int(data: Dict[str, object], keys) -> Optional[int]:
    for key in keys:
        value = data.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    return None


def from_case(case_path: Optional[str], task_path: Optional[str] = None) -> TaskConstraints:
    constraints = TaskConstraints()
    data: Dict[str, object] = {}
    if case_path and os.path.exists(case_path):
        with open(case_path, "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if isinstance(loaded, dict):
            data = loaded
            constraints.source["case_json"] = os.path.abspath(case_path)
            block = loaded.get("constraints")
            if isinstance(block, dict):
                merged = dict(loaded)
                merged.update(block)
                data = merged
    if task_path and os.path.exists(task_path):
        text = open(task_path, "r", encoding="utf-8", errors="replace").read()
        constraints.source["task_md"] = os.path.abspath(task_path)
        match = re.search(r"(?:固定|不超过|限制为)\s*(\d+)\s*页", text)
        if match and constraints.fixed_pages is None:
            constraints.fixed_pages = int(match.group(1))
            constraints.source["fixed_pages_from"] = "task.md"
    fixed = _first_int(data, PAGE_KEYS)
    if fixed is not None:
        constraints.fixed_pages = fixed
        constraints.source["fixed_pages_from"] = constraints.source.get("fixed_pages_from") or "case.json"
    for key in LANG_KEYS:
        if isinstance(data.get(key), str):
            constraints.language = data[key]
            break
    if isinstance(data.get("audience"), str):
        constraints.audience = data["audience"]
    duration = data.get("duration_minutes")
    if isinstance(duration, (int, float)):
        constraints.duration_minutes = float(duration)
    for key, target in (("must_keep", constraints.must_keep),
                        ("must_not_change", constraints.must_not_change)):
        value = data.get(key)
        if isinstance(value, list):
            target.extend(str(item) for item in value)
    return constraints
