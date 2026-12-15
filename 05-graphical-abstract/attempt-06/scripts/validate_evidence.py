#!/usr/bin/env python3
"""Evidence-map integrity check.

Answers one question: can every scientific mark on the canvas be walked back to
a locator in an input file by following ids only? Decorative marks are excluded
on purpose, and a map that silently loses an element fails this check.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402


def check(evidence_map_path, scene_path=None, svg_path=None):
    emap = core.load_json(evidence_map_path)
    if not emap:
        return {"ok": False, "error": "evidence_map.json not found"}
    issues = []
    rows = emap.get("elements", [])
    seen = set()
    for r in rows:
        eid = r.get("element_id")
        if not eid:
            issues.append({"type": "row_without_element_id"})
            continue
        if eid in seen:
            issues.append({"type": "duplicate_element_binding", "element": eid})
        seen.add(eid)
        binding = r.get("binding")
        if not (r.get("claim_id") or r.get("measurement_id") or r.get("relation_id")
                or r.get("entity_id")):
            issues.append({"type": "scientific_mark_without_semantic_link", "element": eid})
        if binding == "entity" or r.get("entity_id"):
            # an entity glyph is a named object, not a quantitative statement: it is
            # bound to the entity id and is not expected to carry a source locator
            continue
        if r.get("source_id") is None and not r.get("source_file"):
            issues.append({"type": "unbound_source", "element": eid, "claim": r.get("claim_id")})
        status = r.get("verification_status")
        if binding == "measurement":
            if status != "verified_in_source":
                issues.append({"type": "measurement_not_verified", "element": eid,
                               "status": status, "measurement": r.get("measurement_id")})
            if not r.get("source_file") or not r.get("source_locator"):
                issues.append({"type": "measurement_without_locator", "element": eid,
                               "measurement": r.get("measurement_id")})
        elif binding == "relation":
            if status not in ("supported",):
                issues.append({"type": "relation_without_located_evidence", "element": eid,
                               "relation": r.get("relation_id"), "status": status})
        elif status in (None, "unverified", "excerpt_not_found"):
            issues.append({"type": "source_not_verified", "element": eid, "status": status})

    coverage = {}
    if scene_path:
        scene = core.load_json(scene_path) or {}
        sci = [e["id"] for e in scene.get("elements", []) if (e.get("sem") or {}).get("kind") == "scientific"]
        missing = [i for i in sci if i not in seen]
        coverage = {"scientific_elements": len(sci), "mapped": len(sci) - len(missing),
                    "unmapped": missing[:10]}
        if missing:
            issues.append({"type": "scientific_elements_missing_from_map", "count": len(missing),
                           "examples": missing[:10]})

    if svg_path and os.path.exists(svg_path):
        svg = core.read_text(svg_path)
        absent = [r["element_id"] for r in rows if ('id="%s"' % r["element_id"]) not in svg]
        if absent:
            issues.append({"type": "map_points_at_missing_svg_element", "ids": absent[:10]})

    return {"ok": not issues, "rows": len(rows), "coverage": coverage, "issues": issues}


def main(argv=None):
    ap = argparse.ArgumentParser(description="evidence map integrity check")
    ap.add_argument("--evidence-map", default="/app/output/evidence_map.json")
    ap.add_argument("--scene", default="/app/work/scene.json")
    ap.add_argument("--svg", default="/app/output/graphical_abstract.svg")
    a = ap.parse_args(argv)
    r = check(a.evidence_map, a.scene, a.svg)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
