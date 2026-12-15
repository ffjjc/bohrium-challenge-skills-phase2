"""Source-preserving SVG editing.

Two edit paths, both recorded:

``dom``  Text/styling edits are applied to the existing SVG elements in place.
         Untouched subtrees are serialised back unchanged (modulo whitespace), so
         a label change cannot silently re-layout the figure.  This path also
         works on SVG files this project did not produce.

``ir``   Structural edits (move / add / remove / data refresh / legend) cannot be
         done safely by string surgery.  They are applied to the IR, then the
         figure is re-rendered with *pinned* node positions, and the before/after
         element maps are diffed.  Any element that changed without being in the
         declared dependency set is reported as an unexpected change.

The result carries a per-operation record and an element-level diff, so a
reviewer can verify that non-target content was preserved.
"""

from __future__ import annotations

import copy
import json
import re

from . import ir as irmod
from . import util

SHAPE_TAGS = {"rect", "circle", "ellipse", "polygon", "polyline", "path"}


# --------------------------------------------------------------------------- #
# Element maps and diffing
# --------------------------------------------------------------------------- #


def _local(tag):
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def canonical_elements(svg_text):
    """Map element id -> canonical representation (tag, sorted attrs, text).

    Elements without an id get a structural key ("nodeB/text[0]") so changes
    inside an un-annotated group (hand-made SVG) are still visible to the diff.
    """
    from . import safety

    root = safety.etree_parse(svg_text)
    out = {}

    def walk(el, path):
        for i, child in enumerate(el):
            if not isinstance(child, str) and not isinstance(child.tag, str):
                continue
            if not isinstance(child.tag, str):
                continue
            eid = child.get("id")
            key = eid or "%s/%s[%d]" % (path, _local(child.tag), i)
            attrs = {k: v for k, v in child.attrib.items()}
            tag = _local(child.tag)
            # aggregate text of containers duplicates their children
            text = "" if tag in ("g", "svg", "defs", "metadata", "symbol") else \
                re.sub(r"\s+", " ", "".join(child.itertext())).strip()
            out[key] = {"tag": tag, "attrs": attrs, "text": text}
            walk(child, key)

    walk(root, "")
    return out


def diff_elements(before, after, allowed_ids=None):
    allowed = set(allowed_ids or [])
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = []
    unchanged = []
    for k in sorted(set(before) & set(after)):
        b, a = before[k], after[k]
        if b["tag"] != a["tag"]:
            changed.append({"id": k, "reason": "tag changed"})
        else:
            diffs = {}
            for attr in sorted(set(b["attrs"]) | set(a["attrs"])):
                if b["attrs"].get(attr) != a["attrs"].get(attr):
                    diffs[attr] = [b["attrs"].get(attr), a["attrs"].get(attr)]
            if b["text"] != a["text"]:
                diffs["#text"] = [b["text"][:80], a["text"][:80]]
            if diffs:
                changed.append({"id": k, "reason": "attributes", "diff": diffs})
            else:
                unchanged.append(k)
    unexpected = [c for c in changed if c["id"] not in allowed]
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged_count": len(unchanged),
        "unchanged_ratio": round(len(unchanged) / max(1, len(before)), 4),
        "unexpected_changes": unexpected,
        "allowed_ids": sorted(allowed),
    }


# --------------------------------------------------------------------------- #
# Target resolution
# --------------------------------------------------------------------------- #


def _find_target(root, target):
    """Resolve an element by id, data-entity-id, data-relation-id or 'ent:<id>'.

    Labels live in their own layer group (so they stay legible above the
    shapes), so a request for the owner group falls back to its text element.
    """
    if not target:
        return None
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if el.get("id") == target:
            return el
        if el.get("data-entity-id") == target or el.get("data-relation-id") == target:
            return el
        if el.get("data-group-id") == target:
            return el
    # ent-<slug> convenience form
    for prefix in ("ent-", "rel-", "grp-"):
        cand = prefix + util.safe_id(target)
        for el in root.iter():
            if isinstance(el.tag, str) and el.get("id") == cand:
                return el
    for cand in (target + "-label", "ent-%s-label" % util.safe_id(target),
                 "rel-%s-label" % util.safe_id(target)):
        for el in root.iter():
            if isinstance(el.tag, str) and el.get("id") == cand:
                return el
    return None


def list_targets(svg_text):
    from . import safety

    root = safety.etree_parse(svg_text)
    out = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if el.get("data-entity-id"):
            out.append({"kind": "entity", "id": el.get("data-entity-id"), "element_id": el.get("id")})
        elif el.get("data-relation-id"):
            out.append({"kind": "relation", "id": el.get("data-relation-id"), "element_id": el.get("id")})
        elif el.get("data-group-id"):
            out.append({"kind": "group", "id": el.get("data-group-id"), "element_id": el.get("id")})
        elif el.get("id") and _local(el.tag) == "g":
            out.append({"kind": "element", "id": el.get("id"), "element_id": el.get("id")})
    return out


# --------------------------------------------------------------------------- #
# DOM edits
# --------------------------------------------------------------------------- #

DOM_OPS = {"set_label", "set_style", "set_text_attribute", "move", "delete_element", "set_font_size"}


def dom_apply(svg_text, ops, fonts=None):
    """Apply text/style edits in place.  Returns (new_text, records, warnings)."""
    from . import safety

    root = safety.etree_parse(svg_text)
    records, warnings, touched = [], [], []
    for i, op in enumerate(ops, 1):
        kind = op.get("op")
        target = op.get("target")
        rec = {"op": kind, "target": target, "index": i}
        if kind not in DOM_OPS:
            rec.update({"status": "error", "error": "unsupported DOM op '%s'" % kind})
            records.append(rec)
            continue
        el = _find_target(root, target)
        if el is None:
            rec.update({"status": "error",
                        "error": "target '%s' not found" % target,
                        "available": [t["id"] for t in list_targets(svg_text)][:20]})
            records.append(rec)
            continue
        touched.append(el.get("id"))
        try:
            if kind == "set_label":
                new = str(op.get("text", "")).strip()
                text_el = next((d for d in el.iter() if isinstance(d.tag, str) and _local(d.tag) == "text"), None)
                if text_el is None and el.get("id"):
                    # labels sit in their own layer group, outside the owner group
                    alt = _find_target(root, el.get("id") + "-label")
                    if alt is not None:
                        text_el = next((d for d in alt.iter()
                                        if isinstance(d.tag, str) and _local(d.tag) == "text"), None)
                        if text_el is not None and text_el.get("id"):
                            touched.append(text_el.get("id"))
                if text_el is None:
                    rec.update({"status": "error", "error": "no <text> element inside the target"})
                    records.append(rec)
                    continue
                old = "".join(text_el.itertext()).strip()
                for child in list(text_el):
                    text_el.remove(child)
                text_el.text = new
                rec.update({"status": "applied", "field": "label", "before": old, "after": new})
                # overflow estimate against the owning shape box
                box = None
                if el.get("data-w") and el.get("data-h"):
                    box = (float(el.get("data-x", 0)), float(el.get("data-y", 0)),
                           float(el.get("data-w")), float(el.get("data-h")))
                else:
                    shape = next((d for d in el.iter() if isinstance(d.tag, str) and _local(d.tag) in SHAPE_TAGS), None)
                    if shape is not None and _local(shape.tag) == "rect":
                        box = (float(shape.get("x", 0)), float(shape.get("y", 0)),
                               float(shape.get("width", 0)), float(shape.get("height", 0)))
                if box and fonts is not None:
                    size = float(text_el.get("font-size") or 10.4)
                    w = fonts.measure(new, size, "sans", text_el.get("font-weight", "normal"))
                    rec["measured_width"] = round(w, 1)
                    rec["available_width"] = round(box[2], 1)
                    if w > box[2] - 4:
                        warnings.append("Edited label '%s' is wider (%.0f px) than its box (%.0f px); "
                                        "consider a shorter label or an IR relayout." % (new, w, box[2]))
                        rec["overflow"] = True
            elif kind == "set_style":
                attrs = op.get("attributes") or op.get("style") or {}
                if isinstance(attrs, str):
                    attrs = {}

                if not attrs:
                    attrs = {k: v for k, v in op.items() if k in ("fill", "stroke", "stroke-width", "opacity", "font-weight", "font-style")}
                shape = next((d for d in el.iter() if isinstance(d.tag, str) and _local(d.tag) in SHAPE_TAGS), el)
                applied = {}
                for k, v in attrs.items():
                    if k in ("fill", "stroke"):
                        applied[k] = [shape.get(k), str(v)]
                        shape.set(k, str(v))
                    elif k in ("stroke-width", "opacity", "font-weight", "font-style"):
                        applied[k] = [shape.get(k), str(v)]
                        shape.set(k, str(v))
                rec.update({"status": "applied", "field": "style", "changed": applied})
                if applied:
                    # a stylesheet rule (.box { fill: ... }) beats a presentation
                    # attribute, so mirror the change into the inline style as well
                    existing = shape.get("style") or ""
                    decls = "; ".join("%s: %s" % (k, v[-1]) for k, v in applied.items())
                    shape.set("style", (existing.strip().rstrip(";") + "; " + decls).strip("; ") + ";")
                    rec["inline_style"] = shape.get("style")
            elif kind == "set_font_size":
                text_el = next((d for d in el.iter() if isinstance(d.tag, str) and _local(d.tag) == "text"), None)
                if text_el is None:
                    rec.update({"status": "error", "error": "no <text> element inside the target"})
                else:
                    before = text_el.get("font-size")
                    text_el.set("font-size", str(op.get("size")))
                    rec.update({"status": "applied", "field": "font-size", "before": before, "after": str(op.get("size"))})
            elif kind == "set_text_attribute":
                attr = op.get("name")
                if not attr:
                    rec.update({"status": "error", "error": "no attribute name"})
                else:
                    before = el.get(attr)
                    el.set(attr, str(op.get("value")))
                    rec.update({"status": "applied", "field": attr, "before": before, "after": str(op.get("value"))})
            elif kind == "move":
                dx = float(op.get("dx", 0)); dy = float(op.get("dy", 0))
                old_t = el.get("transform") or ""
                el.set("transform", ("translate(%s,%s) " % (round(dx, 2), round(dy, 2)) + old_t).strip())
                if el.get("data-x") is not None:
                    el.set("data-x", str(round(float(el.get("data-x")) + dx, 2)))
                    el.set("data-y", str(round(float(el.get("data-y")) + dy, 2)))
                rec.update({"status": "applied", "field": "transform", "dx": dx, "dy": dy,
                            "note": "connected edges are not re-routed in DOM mode"})
                warnings.append("DOM move only translates '%s'; use the IR edit path to re-route its edges." % target)
            elif kind == "delete_element":
                parent = el.getparent()
                if parent is None:
                    rec.update({"status": "error", "error": "cannot delete the root element"})
                else:
                    parent.remove(el)
                    rec.update({"status": "applied", "field": "element removed"})
        except Exception as exc:
            rec.update({"status": "error", "error": str(exc)})
        records.append(rec)
    new_text = safety.etree_tostring(root)
    return new_text, records, warnings, touched


META_ID = "scidiagram-metadata"


def sync_metadata(svg_text, records):
    """Keep the embedded IR in step with labels changed in place.

    A DOM edit changes the text of a <tspan>; the JSON inside <metadata> would
    otherwise still describe the old wording, and a reader (or the next edit)
    would see two different labels for one element.  Only fields the DOM edit
    actually touched are rewritten, and the change is logged in the metadata.
    """
    if META_ID not in svg_text:
        return svg_text, {"present": False, "updated": 0, "fields": []}
    from lxml import etree

    try:
        from . import safety
        root = safety.etree_parse(svg_text)
    except Exception as exc:
        return svg_text, {"present": True, "updated": 0, "fields": [], "error": "unparseable svg: %s" % exc}
    meta_el = None
    for el in root.iter():
        if isinstance(el.tag, str) and el.get("id") == META_ID:
            meta_el = el
            break
    if meta_el is None:
        return svg_text, {"present": False, "updated": 0, "fields": []}
    try:
        meta = json.loads(meta_el.text or "{}")
    except Exception:
        return svg_text, {"present": True, "updated": 0, "fields": [], "error": "metadata is not json"}

    ir = meta.get("ir") or {}
    entities = {e.get("id"): e for e in ir.get("entities", [])}
    relations = {r.get("id"): r for r in ir.get("relations", [])}
    datasets = {d.get("id"): d for d in ir.get("datasets", [])}
    updated, fields = 0, []
    for rec in records:
        if rec.get("status") != "applied":
            continue
        target = rec.get("target") or ""
        kind = rec.get("op")
        if kind == "set_label" and rec.get("after") is not None:
            label = rec["after"]
            if target.startswith("ent-"):
                eid = target[4:]
                hit = entities.get(eid) or next((e for e in entities.values()
                                                 if util.safe_id(e.get("id", "")) == eid), None)
                if hit is not None:
                    hit["label"] = label
                    updated += 1
                    fields.append("entities[%s].label" % hit.get("id"))
            elif target.startswith("rel-"):
                rid = target[4:]
                hit = relations.get(rid) or next((r for r in relations.values()
                                                  if util.safe_id(r.get("id", "")) == rid), None)
                if hit is not None:
                    hit["label"] = label
                    updated += 1
                    fields.append("relations[%s].label" % hit.get("id"))
            elif target.startswith("legend-"):
                updated += 1
                fields.append("legend[%s].label" % target[len("legend-"):])
        elif kind == "set_data" and rec.get("after") is not None:
            did = (rec.get("dataset") or target or "").replace("chart-", "")
            if did in datasets:
                try:
                    datasets[did]["values"] = rec["after"]
                    updated += 1
                    fields.append("datasets[%s].values" % did)
                except Exception:
                    pass
    if updated:
        meta.setdefault("edit_sync", {})
        meta["edit_sync"] = {"updated": updated, "fields": fields[:40]}
        meta_el.text = json.dumps(meta, ensure_ascii=False)
        svg_text = safety.etree_tostring(root)
    return svg_text, {"present": True, "updated": updated, "fields": fields[:40]}


# --------------------------------------------------------------------------- #
# IR edits
# --------------------------------------------------------------------------- #

IR_OPS = {"set_label", "set_style", "move", "add_entity", "remove_entity",
          "add_relation", "remove_relation", "set_value", "set_data", "set_legend"}


def ir_apply(ir, ops, input_dir="."):
    ir = copy.deepcopy(ir)
    records, warnings, errors = [], [], []
    pins = {}
    for e in ir["entities"]:
        pins[e["id"]] = None  # filled by caller from the previous scene

    for i, op in enumerate(ops, 1):
        kind = op.get("op")
        target = op.get("target")
        rec = {"op": kind, "target": target, "index": i}
        if kind not in IR_OPS:
            rec.update({"status": "error", "error": "unsupported IR op '%s'" % kind})
            errors.append(rec)
            records.append(rec)
            continue
        ent = next((e for e in ir["entities"] if e["id"] == target), None)
        rel = next((r for r in ir["relations"] if r["id"] == target), None)
        if kind == "set_label":
            if not ent:
                rec.update({"status": "error", "error": "entity '%s' not found" % target,
                            "available": [e["id"] for e in ir["entities"]][:30]})
                errors.append(rec)
            else:
                rec.update({"status": "applied", "before": ent["label"], "after": op.get("text", "")})
                ent["label"] = str(op.get("text", "")).strip()
            records.append(rec)
            continue
        if kind == "set_style":
            if not ent:
                rec.update({"status": "error", "error": "entity '%s' not found" % target})
                errors.append(rec)
            else:
                ch = {}
                for k in ("fill", "stroke", "shape"):
                    if op.get(k):
                        ch[k] = [ent.get(k), op[k]]
                        ent[k] = op[k]
                rec.update({"status": "applied", "changed": ch})
            records.append(rec)
            continue
        if kind == "move":
            if not ent:
                rec.update({"status": "error", "error": "entity '%s' not found" % target})
                errors.append(rec)
            else:
                rec.update({"status": "applied", "dx": op.get("dx", 0), "dy": op.get("dy", 0)})
                ent.setdefault("attributes", {})["move"] = [op.get("dx", 0), op.get("dy", 0)]
            records.append(rec)
            continue
        if kind == "set_value":
            if not ent:
                rec.update({"status": "error", "error": "entity '%s' not found" % target})
                errors.append(rec)
            else:
                rec.update({"status": "applied", "before": [ent.get("value"), ent.get("unit")],
                            "after": [op.get("value"), op.get("unit")]})
                ent["value"] = op.get("value")
                if op.get("unit"):
                    ent["unit"] = op["unit"]
                if op.get("evidence"):
                    ent["evidence"] = irmod._as_list(op["evidence"])
            records.append(rec)
            continue
        if kind == "add_entity":
            spec = op.get("entity") or {}
            new_id = str(spec.get("id") or util.safe_id(spec.get("label", "entity"), prefix="e"))
            if any(e["id"] == new_id for e in ir["entities"]):
                rec.update({"status": "error", "error": "entity id '%s' already exists" % new_id})
                errors.append(rec)
            else:
                cat = irmod._norm_category(spec.get("category"))
                style = irmod.CATEGORY_STYLE.get(cat, irmod.CATEGORY_STYLE["process"])
                ent2 = {
                    "id": new_id, "label": spec.get("label", new_id), "category": cat,
                    "shape": spec.get("shape") or style[0],
                    "fill": spec.get("fill") or irmod.PALETTE.get(style[1], style[1]),
                    "stroke": spec.get("stroke") or irmod.PALETTE.get(style[2], style[2]),
                    "panel": spec.get("panel"), "group": spec.get("group"),
                    "note": spec.get("note", ""), "value": spec.get("value"),
                    "unit": spec.get("unit", ""), "attributes": spec.get("attributes") or {},
                    "evidence": irmod._as_list(spec.get("evidence")),
                    "confidence": spec.get("confidence", "inferred"),
                    "role": "node", "size_hint": None, "style": {},
                }
                ir["entities"].append(ent2)
                if ent2["group"]:
                    for g in ir["groups"]:
                        if g["id"] == ent2["group"]:
                            g["members"].append(new_id)
                rec.update({"status": "applied", "created": new_id})
                warnings.append("Entity '%s' added by an edit request; verify its evidence manually." % new_id)
            records.append(rec)
            continue
        if kind == "remove_entity":
            if not ent:
                rec.update({"status": "error", "error": "entity '%s' not found" % target})
                errors.append(rec)
            else:
                ir["entities"] = [e for e in ir["entities"] if e["id"] != target]
                removed_rels = [r["id"] for r in ir["relations"] if target in (r["source"], r["target"])]
                ir["relations"] = [r for r in ir["relations"] if target not in (r["source"], r["target"])]
                for g in ir["groups"]:
                    g["members"] = [m for m in g["members"] if m != target]
                rec.update({"status": "applied", "removed_relations": removed_rels})
                if removed_rels:
                    warnings.append("Removing '%s' also removed relations: %s" % (target, ", ".join(removed_rels)))
                    rec["cascaded"] = removed_rels
            records.append(rec)
            continue
        if kind in ("add_relation", "remove_relation"):
            if kind == "add_relation":
                spec = op.get("relation") or {}
                src, tgt = spec.get("source"), spec.get("target")
                ids = {e["id"] for e in ir["entities"]}
                if src not in ids or tgt not in ids:
                    rec.update({"status": "error", "error": "relation endpoints missing (%s -> %s)" % (src, tgt)})
                    errors.append(rec)
                else:
                    rid = spec.get("id") or "R%d" % (len(ir["relations"]) + 1)
                    rtype = irmod._norm_relation_type(spec.get("type"))
                    ir["relations"].append({
                        "id": rid, "source": src, "target": tgt, "type": rtype,
                        "label": spec.get("label", ""), "evidence": irmod._as_list(spec.get("evidence")),
                        "evidence_raw": irmod._as_list(spec.get("evidence")),
                        "confidence": spec.get("confidence", "inferred"),
                        "directed": spec.get("directed", irmod.RELATION_POLICY.get(rtype, {}).get("directed", True)),
                        "style": {}, "order": spec.get("order"),
                    })
                    rec.update({"status": "applied", "created": rid})
                    warnings.append("Relation '%s' added by an edit request; confirm direction and type against the source." % rid)
            else:
                if not rel:
                    rec.update({"status": "error", "error": "relation '%s' not found" % target})
                    errors.append(rec)
                else:
                    ir["relations"] = [r for r in ir["relations"] if r["id"] != target]
                    rec.update({"status": "applied", "removed": target})
            records.append(rec)
            continue
        if kind == "set_data":
            ds = next((d for d in ir["datasets"] if d["id"] == (op.get("dataset") or target)), None)
            if ds is None:
                rec.update({"status": "error", "error": "dataset not found"})
                errors.append(rec)
            else:
                new_spec = dict(ds.get("spec") or {})
                new_spec.update({k: v for k, v in op.items() if k in ("path", "category_column", "value_columns", "y_label")})
                new = irmod.load_dataset(new_spec, input_dir)
                rec.update({"status": "applied" if not new.get("error") else "error",
                            "before_rows": len(ds.get("categories", [])),
                            "after_rows": len(new.get("categories", [])),
                            "error": new.get("error")})
                if new.get("error"):
                    errors.append(rec)
                else:
                    new["id"] = ds["id"]
                    ir["datasets"] = [new if d is ds else d for d in ir["datasets"]]
                    ir["legends"] = _rebuild_series_legend(ir)
            records.append(rec)
            continue
        if kind == "set_legend":
            items = op.get("items")
            if items is not None:
                ir["legends"][0]["items"] = items
                rec.update({"status": "applied", "items": len(items)})
            else:
                ir["legends"] = _rebuild_series_legend(ir)
                rec.update({"status": "applied", "items": len(ir["legends"][0]["items"])})
            records.append(rec)
            continue
        records.append(rec)
    return ir, records, warnings, errors


def _rebuild_series_legend(ir):
    legends = ir.get("legends") or [{"id": "L1", "title": "Legend", "position": "auto", "items": [], "show": True}]
    items = [i for i in legends[0]["items"] if i.get("kind") != "series"]
    for ds in ir.get("datasets", []):
        for s in ds.get("series", []):
            items.append({"kind": "series", "key": s["key"],
                          "label": s["label"] + (" (%s)" % s["unit"] if s["unit"] else ""),
                          "fill": irmod.PALETTE.get(s["color"], s["color"]), "shape": "swatch"})
    legends[0]["items"] = items
    return legends


# --------------------------------------------------------------------------- #
# Move pins derived from a scene
# --------------------------------------------------------------------------- #


def pins_from_scene(scene, exclude=()):
    out = {}
    for eid, box in (scene or {}).get("nodes", {}).items():
        if eid in exclude:
            continue
        out[eid] = (box["x"], box["y"])
    return out


def apply_moves(pins, ops):
    """Turn 'move' operations into absolute pinned positions."""
    for op in ops:
        if op.get("op") != "move":
            continue
        t = op.get("target")
        if t in pins:
            x, y = pins[t]
            pins[t] = (x + float(op.get("dx", 0)), y + float(op.get("dy", 0)))
    return pins
