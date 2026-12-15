"""Task constraints read from the real case definition.

The constraint object is created once, before planning, and the same instance is
used by layout matching, deck building and final validation, so a hard requirement
cannot drift between stages. Conflicts are recorded, never silently satisfied.

Page count rules are typed: exact / maximum / minimum / range / preferred. A phrase
like "不超过8页" is a maximum, not a fixed count; only exact rules forbid other counts.
"""
from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional

PAGE_KEYS = ("fixed_pages", "slide_count", "page_count", "pages", "slide_pages")
MAX_KEYS = ("max_pages", "maximum_pages", "max_slides", "max_slide_count")
MIN_KEYS = ("min_pages", "minimum_pages", "min_slides", "min_slide_count")
PREF_KEYS = ("preferred_pages", "suggested_pages", "target_pages_suggested")
LANG_KEYS = ("language", "lang", "output_language")

CN_NUM_PAGE = r"(\d+)\s*(?:页|张幻灯片|页幻灯片)"
RULES = (
    ("range", re.compile(r"(\d+)\s*(?:-|–|—|~|～|到|至)\s*(\d+)\s*(?:页|张幻灯片)")),
    ("maximum", re.compile(r"(?:不超过|最多|至多|不超出|不得超过|上限(?:为|是)?|不能超过)\s*(\d+)\s*(?:页|张幻灯片)")),
    ("maximum", re.compile(r"(?i)(?:no more than|at most|up to|maximum(?: of)?|max)\s*(\d+)\s*(?:pages?|slides?)")),
    ("minimum", re.compile(r"(?:至少|不少于|不低于|最少|不少于)\s*(\d+)\s*(?:页|张幻灯片)")),
    ("minimum", re.compile(r"(?i)(?:at least|no fewer than|minimum(?: of)?|min)\s*(\d+)\s*(?:pages?|slides?)")),
    ("exact", re.compile(r"(?:固定|正好|恰好|整|共(?:计)?|一共|总共)\s*(?:为|是|有)?\s*(\d+)\s*(?:页|张幻灯片)")),
    ("exact", re.compile(r"(?i)(?:exactly|fixed(?: at)?|exactly)\s*(\d+)\s*(?:pages?|slides?)")),
    ("preferred", re.compile(r"(?:建议|大约|约|大概|最好)\s*(\d+)\s*(?:页|张幻灯片)|(\d+)\s*(?:页|张幻灯片)\s*(?:左右|上下)")),
)


class TaskConstraints:
    def __init__(self) -> None:
        self.page_rule: Dict[str, object] = {"kind": None, "exact": None, "min": None,
                                             "max": None, "preferred": None, "text": None}
        self.language: Optional[str] = None
        self.audience: Optional[str] = None
        self.duration_minutes: Optional[float] = None
        self.must_keep: List[str] = []
        self.must_not_change: List[str] = []
        self.source: Dict[str, object] = {}
        self.conflicts: List[Dict[str, object]] = []

    @property
    def fixed_pages(self) -> Optional[int]:
        return self.page_rule.get("exact")  # type: ignore[return-value]

    def to_dict(self) -> Dict[str, object]:
        return {
            "fixed_pages": self.fixed_pages,
            "page_rule": self.page_rule,
            "language": self.language,
            "audience": self.audience,
            "duration_minutes": self.duration_minutes,
            "must_keep": self.must_keep,
            "must_not_change": self.must_not_change,
            "source": self.source,
            "conflicts": self.conflicts,
        }

    def evaluate(self, count: int) -> List[Dict[str, object]]:
        rule = self.page_rule
        kind = rule.get("kind")
        conflicts: List[Dict[str, object]] = []
        if kind == "exact" and count != int(rule["exact"]):  # type: ignore[arg-type]
            conflicts.append({"code": "page_count_unmet", "kind": kind, "required": rule["exact"],
                              "actual": count})
        elif kind == "maximum" and count > int(rule["max"]):  # type: ignore[arg-type]
            conflicts.append({"code": "page_count_exceeded", "kind": kind, "maximum": rule["max"],
                              "actual": count})
        elif kind == "minimum" and count < int(rule["min"]):  # type: ignore[arg-type]
            conflicts.append({"code": "page_count_short", "kind": kind, "minimum": rule["min"],
                              "actual": count})
        elif kind == "range" and not (int(rule["min"]) <= count <= int(rule["max"])):  # type: ignore[arg-type]
            conflicts.append({"code": "page_count_out_of_range", "kind": kind, "min": rule["min"],
                              "max": rule["max"], "actual": count})
        return conflicts

    def check_plan(self, planned_pages: int, source_pages: Optional[int]) -> List[Dict[str, object]]:
        conflicts = [dict(item, planned=planned_pages, source_pages=source_pages)
                     for item in self.evaluate(planned_pages)]
        self.conflicts.extend(conflicts)
        return conflicts

    def check_deck(self, slide_count: int) -> List[Dict[str, object]]:
        conflicts = [dict(item, code="deck_" + str(item["code"])) for item in self.evaluate(slide_count)]
        self.conflicts.extend(conflicts)
        return conflicts

    def apply_policy(self, policy: Dict[str, object]) -> Dict[str, object]:
        rule = self.page_rule
        if rule.get("kind") == "exact":
            policy["fixed_page_count"] = rule["exact"]
            policy["allow_add_pages"] = False
        elif rule.get("kind") in ("maximum", "range"):
            policy["max_page_count"] = rule["max"]
            policy["allow_add_pages"] = False
        elif rule.get("kind") == "minimum":
            policy["min_page_count"] = rule["min"]
        elif rule.get("kind") == "preferred":
            policy["preferred_page_count"] = rule["preferred"]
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


def _rule_from_text(text: str) -> Optional[Dict[str, object]]:
    for kind, pattern in RULES:
        match = pattern.search(text)
        if not match:
            continue
        groups = [g for g in match.groups() if g]
        values = [int(g) for g in groups]
        rule: Dict[str, object] = {"kind": kind, "exact": None, "min": None, "max": None,
                                   "preferred": None, "text": match.group(0)}
        if kind == "range":
            rule["min"], rule["max"] = min(values), max(values)
        elif kind == "maximum":
            rule["max"] = values[0]
            rule["min"] = 1
        elif kind == "minimum":
            rule["min"] = values[0]
        elif kind == "exact":
            rule["exact"] = values[0]
            rule["min"] = rule["max"] = values[0]
        elif kind == "preferred":
            rule["preferred"] = values[0]
        return rule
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
    explicit = None
    for keys, kind in ((PAGE_KEYS, "exact"), (MAX_KEYS, "maximum"),
                       (MIN_KEYS, "minimum"), (PREF_KEYS, "preferred")):
        value = _first_int(data, keys)
        if value is not None:
            rule: Dict[str, object] = {"kind": kind, "exact": None, "min": None, "max": None,
                                       "preferred": None, "text": None}
            if kind == "exact":
                rule.update({"exact": value, "min": value, "max": value})
            elif kind == "maximum":
                rule.update({"max": value, "min": 1})
            elif kind == "minimum":
                rule.update({"min": value})
            else:
                rule.update({"preferred": value})
            explicit = (rule, "case.json")
            break
    range_value = data.get("page_range") or data.get("slide_range")
    if explicit is None and isinstance(range_value, (list, tuple)) and len(range_value) == 2:
        low, high = int(range_value[0]), int(range_value[1])
        explicit = ({"kind": "range", "exact": None, "min": min(low, high), "max": max(low, high),
                     "preferred": None, "text": None}, "case.json:page_range")
    if explicit is not None:
        constraints.page_rule = explicit[0]
        constraints.source["page_rule_from"] = explicit[1]
    if task_path and os.path.exists(task_path):
        text = open(task_path, "r", encoding="utf-8", errors="replace").read()
        constraints.source["task_md"] = os.path.abspath(task_path)
        text_rule = _rule_from_text(text)
        if text_rule is not None:
            if explicit is None:
                constraints.page_rule = text_rule
                constraints.source["page_rule_from"] = "task.md"
            elif explicit[0]["kind"] != text_rule["kind"] or explicit[0].get("exact") != text_rule.get("exact"):
                constraints.source["task_md_page_rule_ignored"] = text_rule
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
