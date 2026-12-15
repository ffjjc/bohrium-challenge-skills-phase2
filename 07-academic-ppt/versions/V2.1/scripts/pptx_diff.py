"""Semantic diff between two decks.

Compares the object index rather than raw XML, so re-serialisation is never
mistaken for a content change. Reports authorised changes and unauthorised
changes separately.
"""
from __future__ import annotations

import json


def _shape_key(sh):
    return (sh.get("name"), sh.get("shape_id"))


def diff_indexes(before, after):
    changes = {"slides_added": [], "slides_removed": [], "slide_changes": [], "master_or_theme_changes": [],
               "part_changes": [], "counts": {}}
    before_slides = {s["index"]: s for s in before["slides"]}
    after_slides = {s["index"]: s for s in after["slides"]}

    for idx in sorted(set(after_slides) - set(before_slides)):
        changes["slides_added"].append(idx)
    for idx in sorted(set(before_slides) - set(after_slides)):
        changes["slides_removed"].append(idx)

    if before.get("slide_size") != after.get("slide_size"):
        changes["master_or_theme_changes"].append({
            "what": "slide_size", "before": before.get("slide_size"), "after": after.get("slide_size")})

    # structural parts (masters, layouts, theme, presentation, notes master)
    bparts = before.get("structural_parts") or {}
    aparts = after.get("structural_parts") or {}
    if bparts or aparts:
        for name in sorted(set(bparts) | set(aparts)):
            if name not in bparts:
                kind = _part_kind(name)
                changes["part_changes"].append({"part": name, "what": "added", "kind": kind})
                changes["master_or_theme_changes"].append({"what": "part_added", "part": name, "kind": kind})
            elif name not in aparts:
                kind = _part_kind(name)
                changes["part_changes"].append({"part": name, "what": "removed", "kind": kind})
                changes["master_or_theme_changes"].append({"what": "part_removed", "part": name, "kind": kind})
            elif bparts[name] != aparts[name]:
                kind = _part_kind(name)
                changes["part_changes"].append({"part": name, "what": "changed", "kind": kind})
                changes["master_or_theme_changes"].append({"what": "part_changed", "part": name, "kind": kind})

    for idx in sorted(set(before_slides) & set(after_slides)):
        b, a = before_slides[idx], after_slides[idx]
        entry = {"slide_index": idx, "layout_changed": b.get("layout_sha256") != a.get("layout_sha256"),
                 "notes_changed": b.get("notes_hash") != a.get("notes_hash"),
                 "objects_added": [], "objects_removed": [], "objects_changed": []}
        bmap = {_shape_key(s): s for s in b["shapes"]}
        amap = {_shape_key(s): s for s in a["shapes"]}
        for k in amap:
            if k not in bmap:
                entry["objects_added"].append({"name": k[0], "shape_id": k[1]})
        for k in bmap:
            if k not in amap:
                entry["objects_removed"].append({"name": k[0], "shape_id": k[1]})
        for k in set(bmap) & set(amap):
            bs, as_ = bmap[k], amap[k]
            fields = []
            if bs.get("text_hash") != as_.get("text_hash"):
                fields.append("text")
            if bs.get("style_hash") != as_.get("style_hash"):
                fields.append("style")
            for geo in ("left", "top", "width", "height", "rotation"):
                if bs.get(geo) != as_.get(geo):
                    fields.append(geo)
            if (bs.get("image") or {}).get("sha256") != (as_.get("image") or {}).get("sha256"):
                fields.append("image")
            if (bs.get("image") or {}).get("crop") != (as_.get("image") or {}).get("crop"):
                fields.append("image_crop")
            if (bs.get("chart") or {}).get("data_hash") != (as_.get("chart") or {}).get("data_hash"):
                fields.append("chart_data")
            if (bs.get("table") or {}).get("table_hash") != (as_.get("table") or {}).get("table_hash"):
                fields.append("table")
            if bs.get("placeholder_kind") != as_.get("placeholder_kind"):
                fields.append("placeholder_kind")
            if bs.get("z") != as_.get("z"):
                fields.append("z_order")
            if bs.get("equations_hash") != as_.get("equations_hash"):
                fields.append("equation")
            if fields:
                detail = {"name": k[0], "shape_id": k[1], "fields": fields}
                if "text" in fields:
                    detail["text_before"] = (bs.get("text") or "")[:200]
                    detail["text_after"] = (as_.get("text") or "")[:200]
                if "image" in fields:
                    detail["image_before"] = (bs.get("image") or {}).get("sha256")
                    detail["image_after"] = (as_.get("image") or {}).get("sha256")
                entry["objects_changed"].append(detail)
        if entry["objects_added"] or entry["objects_removed"] or entry["objects_changed"] or entry["notes_changed"] or entry["layout_changed"]:
            changes["slide_changes"].append(entry)

    changes["counts"] = {
        "slides_added": len(changes["slides_added"]),
        "slides_removed": len(changes["slides_removed"]),
        "slides_with_changes": len(changes["slide_changes"]),
        "objects_changed": sum(len(s["objects_changed"]) for s in changes["slide_changes"]),
        "objects_added": sum(len(s["objects_added"]) for s in changes["slide_changes"]),
        "objects_removed": sum(len(s["objects_removed"]) for s in changes["slide_changes"]),
        "notes_changed_slides": sum(1 for s in changes["slide_changes"] if s["notes_changed"]),
        "layout_changed_slides": sum(1 for s in changes["slide_changes"] if s["layout_changed"]),
        "structural_parts_changed": len(changes["part_changes"]),
        "structural_fingerprint_changed": before.get("deck_fingerprint") != after.get("deck_fingerprint"),
        "container_sha_changed": before.get("sha256") != after.get("sha256"),
    }
    return changes


def _part_kind(name):
    if "/slideMasters/" in name:
        return "slide_master"
    if "/slideLayouts/" in name:
        return "slide_layout"
    if "/theme/" in name:
        return "theme"
    if "/notesMasters/" in name:
        return "notes_master"
    if name.endswith("presentation.xml"):
        return "presentation"
    return "structural"


def classify(changes, authorised, authorised_notes=None):
    """Split observed changes into authorised and unauthorised given the operation plan.

    Authorisation is per object *and per attribute*: when the plan names the fields an
    operation may touch (replace_text -> ["text"], replace_image -> ["image"]), any other
    changed attribute on the same object is reported as an unauthorised change.
    Notes are authorised only for the slides named by a set_notes operation. Structural
    parts (masters, layouts, theme, presentation, notes master) are never authorised by
    a content edit and any change to them is unauthorised.
    """
    allowed = {}
    for a in authorised or []:
        allowed[(int(a.get("slide_index", -1)), str(a.get("shape_id")))] = set(a.get("fields") or [])
    notes_ok = set(int(i) for i in (authorised_notes or []))
    unauthorised = []
    confirmed = []
    for slide in changes["slide_changes"]:
        idx = slide["slide_index"]
        if slide["layout_changed"]:
            unauthorised.append({"slide_index": idx, "what": "layout_changed"})
        for obj in slide["objects_changed"]:
            key = (idx, str(obj["shape_id"]))
            if key in allowed:
                fields = obj["fields"]
                if isinstance(fields, str):
                    fields = [fields]
                permit = allowed[key]
                extra = [f for f in fields if permit and f not in permit]
                if extra:
                    unauthorised.append({"slide_index": idx, "what": "attribute_changed_outside_authorisation",
                                         "name": obj["name"], "shape_id": obj["shape_id"], "fields": extra,
                                         "authorised_fields": sorted(permit)})
                confirmed.append({"slide_index": idx, "shape_id": obj["shape_id"], "name": obj["name"],
                                  "fields": obj["fields"]})
            else:
                unauthorised.append({"slide_index": idx, "what": "object_changed", "name": obj["name"],
                                     "shape_id": obj["shape_id"], "fields": obj["fields"]})
        for obj in slide["objects_added"]:
            unauthorised.append({"slide_index": idx, "what": "object_added", "name": obj["name"]})
        for obj in slide["objects_removed"]:
            unauthorised.append({"slide_index": idx, "what": "object_removed", "name": obj["name"]})
        if slide["notes_changed"]:
            if idx in notes_ok:
                confirmed.append({"slide_index": idx, "what": "notes", "fields": ["notes"]})
            else:
                unauthorised.append({"slide_index": idx, "what": "notes_changed"})
    for idx in changes["slides_added"]:
        unauthorised.append({"slide_index": idx, "what": "slide_added"})
    for idx in changes["slides_removed"]:
        unauthorised.append({"slide_index": idx, "what": "slide_removed"})
    for structural in changes.get("master_or_theme_changes") or []:
        unauthorised.append({"what": "structural_change", "change": structural.get("what"),
                             "part": structural.get("part"), "kind": structural.get("kind")})
    return {
        "authorised_changes": confirmed,
        "unauthorised_changes": unauthorised,
        "target_completed": bool(confirmed),
        "clean": not unauthorised,
    }


def report(before, after, authorised=None, authorised_notes=None):
    ch = diff_indexes(before, after)
    cls = classify(ch, authorised, authorised_notes)
    return {
        "schema": "scislideguard/diff-report/v1",
        "before": {"path": before.get("path"), "sha256": before.get("sha256"), "slides": before.get("slide_count")},
        "after": {"path": after.get("path"), "sha256": after.get("sha256"), "slides": after.get("slide_count")},
        "note": "comparison is semantic (object index), so XML re-serialisation and ZIP compression differences are not reported as content changes; structural parts (masters, layouts, theme, notes master, presentation) are compared by canonical-XML hash",
        "counts": ch["counts"],
        "master_or_theme_changes": ch["master_or_theme_changes"],
        "part_changes": ch["part_changes"],
        "slides_added": ch["slides_added"],
        "slides_removed": ch["slides_removed"],
        "slide_changes": ch["slide_changes"],
        **cls,
    }
