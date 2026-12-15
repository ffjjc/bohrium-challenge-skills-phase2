#!/usr/bin/env python3
"""M6 - Source-Preserving Editing (SPE).

Edits an existing SVG in place, at object level, and proves what it did not
touch. The proof is threefold:

  1. snapshot: every object id / tag / text / key attributes before the edit;
  2. object diff: exactly which ids were added, removed or modified, and which
     attribute changed;
  3. render diff: the before and after images agree outside the bounding box of
     the modified objects (when a renderer is available).

A file-level hash change alone is never used as evidence of a faithful edit,
because reformatting the XML changes the hash without changing the science.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

try:                                    # optional dependency: report, do not crash
    from lxml import etree  # noqa: E402
except Exception:                       # pragma: no cover - exercised by the lxml test
    etree = None

SVG_NS = "http://www.w3.org/2000/svg"
KEEP_ATTRS = ("x", "y", "width", "height", "cx", "cy", "r", "rx", "ry", "d", "fill", "style",
              "stroke", "stroke-width", "transform", "font-size", "font-family",
              "text-anchor", "opacity", "points", "x1", "y1", "x2", "y2", "class",
              "data-value", "data-bar-value", "data-measurement-id")


def _sync_bar_geometry(label_el, new_text, by_id):
    """A quantitative label edit has to move the bar, not only the text.

    Bars carry their value, axis baseline and pixels-per-unit as data
    attributes; the height and y of the rect are recomputed from the new value
    with the same scale the figure was drawn with.
    """
    nid = label_el.get("id") or ""
    bar_id = label_el.get("data-bar-id") or ""
    if not bar_id and "barval" in nid:
        bar_id = nid.replace("text-barval-", "rect-bar-")
    if not bar_id:
        return None
    bar = by_id.get(bar_id)
    if bar is None:
        return {"status": "bar_not_found", "bar_id": bar_id}
    base, ppu = bar.get("data-baseline"), bar.get("data-px-per-unit")
    try:
        v = float(str(new_text).replace(",", "").strip())
        base_f, ppu_f = float(base), float(ppu)
    except (TypeError, ValueError):
        return {"status": "not_numeric_or_missing_scale", "bar_id": bar_id, "value": new_text,
                "has_baseline": base is not None, "has_px_per_unit": ppu is not None}
    if ppu_f <= 0:
        return {"status": "non_positive_scale", "bar_id": bar_id, "px_per_unit": ppu_f}
    old_y, old_h = float(bar.get("y", 0)), float(bar.get("height", 0))
    new_h = abs(v) * ppu_f
    new_y = base_f - new_h if v >= 0 else base_f
    bar.set("y", core._num(new_y))
    bar.set("height", core._num(new_h))
    bar.set("data-bar-value", core._num(v))
    label_el.set("y", core._num(min(new_y, base_f) - 5))
    return {"status": "synced", "bar_id": bar_id, "value": v, "px_per_unit": ppu_f,
            "baseline": base_f, "old_y": old_y, "new_y": round(new_y, 3),
            "old_height": old_h, "new_height": round(new_h, 3)}


def inventory(tree):
    root = tree.getroot()
    parent_of = {}
    for parent in root.iter():
        for child in parent:
            parent_of[child] = parent
    items = {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        eid = el.get("id")
        if not eid:
            continue
        tag = etree.QName(el).localname
        parent = parent_of.get(el)
        items[eid] = {
            "tag": tag,
            "text": "".join(el.itertext()).strip() if tag in ("text", "tspan") else "",
            "attrs": {k: v for k, v in el.attrib.items() if k in KEEP_ATTRS or k == "href"},
            "parent": parent.get("id") if (parent is not None and isinstance(parent.tag, str)) else None,
            "children": [c.get("id") for c in el if isinstance(c.tag, str) and c.get("id")],
        }
    return items


def diff(before, after):
    added = [k for k in after if k not in before]
    removed = [k for k in before if k not in after]
    modified = []
    for k in before:
        if k not in after:
            continue
        b, a = before[k], after[k]
        changes = {}
        if b["text"] != a["text"]:
            changes["text"] = {"from": b["text"], "to": a["text"]}
        for attr in set(b["attrs"]) | set(a["attrs"]):
            if b["attrs"].get(attr) != a["attrs"].get(attr):
                changes.setdefault("attrs", {})[attr] = {"from": b["attrs"].get(attr),
                                                         "to": a["attrs"].get(attr)}
        if b["parent"] != a["parent"]:
            changes["parent"] = {"from": b["parent"], "to": a["parent"]}
        if changes:
            modified.append({"id": k, "tag": a["tag"], "changes": changes})
    return {"added": added, "removed": removed, "modified": modified,
            "n_before": len(before), "n_after": len(after)}


def apply_edits(tree, edits, records):
    root = tree.getroot()
    by_id = {el.get("id"): el for el in root.iter() if isinstance(el.tag, str) and el.get("id")}
    for ed in edits:
        op = ed.get("op")
        tid = ed.get("target_id") or ed.get("id")
        el = by_id.get(tid)
        if el is None:
            records.append({"edit": ed, "status": "target_not_found",
                            "candidates": sorted(by_id)[:12]})
            continue
        before_text = "".join(el.itertext()).strip()
        if op in ("replace_text", "set_text"):
            new = str(ed.get("text", ""))
            tspans = [c for c in el if isinstance(c.tag, str) and etree.QName(c).localname == "tspan"]
            if tspans:
                first = tspans[0]
                first.text = new
                for extra in tspans[1:]:
                    el.remove(extra)
                records.append({"edit": ed, "status": "applied", "structural": "tspans_collapsed",
                                "before": before_text, "after": new})
            else:
                el.text = new
                records.append({"edit": ed, "status": "applied", "before": before_text, "after": new})
        elif op == "set_attr":
            attr = ed.get("attr")
            old = el.get(attr)
            if attr:
                el.set(attr, str(ed.get("value")))
            records.append({"edit": ed, "status": "applied", "attr": attr,
                            "before": old, "after": el.get(attr)})
        elif op in ("replace_value", "replace_numbers"):
            if "value" in ed and "old" not in ed:
                # documented form: set the whole numeric label to a new value and
                # keep the data-value attribute in step with the visible text
                new = str(ed.get("value"))
                tspans = [c for c in el if isinstance(c.tag, str) and etree.QName(c).localname == "tspan"]
                if tspans:
                    tspans[0].text = new
                    for extra in tspans[1:]:
                        el.remove(extra)
                else:
                    el.text = new
                if el.get("data-value") is not None:
                    el.set("data-value", new)
                rec = {"edit": ed, "status": "applied", "before": before_text,
                       "after": new, "data_value": el.get("data-value")}
                sync = _sync_bar_geometry(el, new, by_id)
                if sync is not None:
                    rec["geometry_sync"] = sync
                records.append(rec)
                continue
            old = ed.get("old")
            new = str(ed.get("new"))
            touched = 0
            for node in [el] + [d for d in el.iter() if isinstance(d.tag, str)]:
                if node.text and old is not None and str(old) in node.text:
                    node.text = node.text.replace(str(old), new)
                    touched += 1
            rec = {"edit": ed, "status": "applied" if touched else "no_match",
                   "occurrences": touched, "before": old, "after": new}
            # a numeric replacement on a bar value label is a quantitative edit too:
            # the label, data-value and the bar geometry move together
            new_text = "".join(el.itertext()).strip()
            if touched and re.fullmatch(r"[-+]?\d+(?:\.\d+)?", new_text or ""):
                if el.get("data-value") is not None:
                    el.set("data-value", new_text)
                rec["data_value"] = el.get("data-value")
                sync = _sync_bar_geometry(el, new_text, by_id)
                if sync is not None:
                    rec["geometry_sync"] = sync
            records.append(rec)
        elif op == "set_style":
            style = el.get("style") or ""
            pairs = dict(p.split(":", 1) for p in style.split(";") if ":" in p)
            pairs.update(ed.get("style") or {})
            el.set("style", ";".join("%s:%s" % (k.strip(), str(v).strip()) for k, v in pairs.items()))
            # keep the presentation attribute in step: some renderers honour the
            # style attribute, others the attribute, and both must agree
            for k, v in (ed.get("style") or {}).items():
                if el.get(k) is not None:
                    el.set(k, str(v))
            records.append({"edit": ed, "status": "applied", "style": pairs})
        else:
            records.append({"edit": ed, "status": "unsupported_op"})
    return tree, records


def _subset_digest(inv, ids):
    """Canonical fingerprint of an explicit set of objects."""
    blob = json.dumps([{"id": k, **inv[k]} for k in sorted(ids)],
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def check_bar_consistency(tree):
    """Verify every bar in the edited SVG, not only the edited one.

    A source-preserving edit must not leave one bar with the new value and a
    label or geometry that still reflects another value.
    """
    root = tree.getroot()
    bars = []
    labels_by_bar = {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        eid = el.get("id") or ""
        if el.get("data-bar-id"):
            labels_by_bar[el.get("data-bar-id")] = el
        if eid.startswith("rect-bar-") or el.get("data-bar-value") is not None:
            bars.append(el)
    failures = []
    for bar in bars:
        bid = bar.get("id") or "(no-id)"
        try:
            base = float(bar.get("data-baseline"))
            ppu = float(bar.get("data-px-per-unit"))
            val = float(bar.get("data-bar-value"))
            y = float(bar.get("y", 0))
            h = float(bar.get("height", 0))
        except (TypeError, ValueError):
            failures.append({"bar_id": bid, "reason": "missing_scale_or_value"})
            continue
        exp_h = abs(val) * ppu
        exp_y = base - exp_h if val >= 0 else base
        tol = max(0.05, abs(exp_h) * 1e-4)
        if abs(h - exp_h) > tol or abs(y - exp_y) > tol:
            failures.append({"bar_id": bid, "reason": "geometry_mismatch",
                             "expected_height": round(exp_h, 4), "height": h,
                             "expected_y": round(exp_y, 4), "y": y})
        lab = labels_by_bar.get(bid)
        if lab is not None:
            try:
                lv = float("".join(lab.itertext()).replace(",", "").strip())
                if abs(lv - val) > 1e-9:
                    failures.append({"bar_id": bid, "reason": "label_value_mismatch",
                                     "label": lv, "bar_value": val})
            except (TypeError, ValueError):
                failures.append({"bar_id": bid, "reason": "label_not_numeric"})
    return {"checked": len(bars), "passed": len(failures) == 0, "failures": failures}


def _bbox_of_ids(tree, ids):
    root = tree.getroot()
    boxes = []
    for el in root.iter():
        if not isinstance(el.tag, str) or el.get("id") not in ids:
            continue
        tag = etree.QName(el).localname
        try:
            if tag == "rect":
                boxes.append(core.rect(float(el.get("x", 0)), float(el.get("y", 0)),
                                       float(el.get("width", 0)), float(el.get("height", 0))))
            elif tag in ("circle", "ellipse"):
                cx, cy = float(el.get("cx", 0)), float(el.get("cy", 0))
                r = float(el.get("r", 0)) if tag == "circle" else max(float(el.get("rx", 0)), float(el.get("ry", 0)))
                boxes.append(core.rect(cx - r, cy - r, 2 * r, 2 * r))
            elif tag == "text":
                x, y = float(el.get("x", 0)), float(el.get("y", 0))
                size = float(el.get("font-size", 12) or 12)
                width = max(10.0, len("".join(el.itertext())) * size * 0.55)
                boxes.append(core.rect(x, y - size, width, size * 1.4))
        except Exception:
            continue
    if not boxes:
        return None
    x0 = min(b["x"] for b in boxes)
    y0 = min(b["y"] for b in boxes)
    x1 = max(b["x"] + b["w"] for b in boxes)
    y1 = max(b["y"] + b["h"] for b in boxes)
    return core.rect(x0, y0, x1 - x0, y1 - y0)


def pixel_compare(before_png, after_png, allow_box=None):
    try:
        from PIL import Image, ImageChops
    except Exception as exc:
        return {"available": False, "reason": str(exc)}
    if not (os.path.exists(before_png) and os.path.exists(after_png)):
        return {"available": False, "reason": "one of the renders is missing"}
    a = Image.open(before_png).convert("RGB")
    b = Image.open(after_png).convert("RGB")
    if a.size != b.size:
        return {"available": True, "same_canvas": False, "sizes": [a.size, b.size]}
    d = ImageChops.difference(a, b).convert("L")
    hist = d.histogram()
    changed = sum(hist[8:])
    total = a.size[0] * a.size[1]
    out = {"available": True, "same_canvas": True, "changed_pixels": changed,
           "changed_ratio": round(changed / total, 5)}
    if allow_box:
        mask = d.point(lambda v: 255 if v > 8 else 0)
        outside = 0
        w, h = a.size
        sx = w / float(allow_box.get("canvas_w", w)) if allow_box.get("canvas_w") else 1.0
        sy = h / float(allow_box.get("canvas_h", h)) if allow_box.get("canvas_h") else 1.0
        bx0 = int(allow_box["x"] * sx) - 2
        by0 = int(allow_box["y"] * sy) - 2
        bx1 = int((allow_box["x"] + allow_box["w"]) * sx) + 2
        by1 = int((allow_box["y"] + allow_box["h"]) * sy) + 2
        px = mask.load()
        for yy in range(0, h, 2):
            for xx in range(0, w, 2):
                if px[xx, yy]:
                    if not (bx0 <= xx <= bx1 and by0 <= yy <= by1):
                        outside += 1
        out["outside_changed_samples"] = outside
        out["outside_ratio"] = round(outside / max(1, (w // 2) * (h // 2)), 5)
    return out


def run(svg_in, edit_spec_path, out_dir, render=True):
    if etree is None:
        return {"ok": False, "error": "lxml_missing",
                "detail": "object-level SVG editing needs lxml; install lxml or run the "
                          "generation path, which works without it",
                "applied": 0}
    if not os.path.exists(svg_in):
        return {"ok": False, "error": "input svg not found", "path": svg_in}
    spec = core.load_json(edit_spec_path) or {}
    edits = spec.get("edits", [])
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, remove_blank_text=False)
    tree = etree.parse(svg_in, parser)
    before = inventory(copy.deepcopy(tree))
    src_sha = core.sha256_file(svg_in)
    raw_before = core.read_text(svg_in)

    records = []
    tree, records = apply_edits(tree, edits, records)
    after = inventory(tree)

    applied = sum(1 for r in records if r.get("status") == "applied")
    geom_fail = [r for r in records if r.get("geometry_sync") is not None
                 and r["geometry_sync"].get("status") != "synced"]
    if edits and applied == 0:
        # nothing was applied: leave no half-finished artifact behind
        core.save_json(os.path.join(out_dir, "change_records.json"),
                       {"schema": "scigraph.change_records/1", "source_svg": svg_in,
                        "requested_edits": len(edits), "applied": 0, "records": records,
                        "ok": False,
                        "reason": "no edit could be applied; every target id was missing or unmatched"})
        return {"ok": False, "applied": 0, "requested_edits": len(edits), "records": records,
                "error": "no edit applied",
                "missing_ids": [r["edit"].get("id") or r["edit"].get("target_id")
                                for r in records if r.get("status") == "target_not_found"]}

    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_in))[0]
    out_svg = os.path.join(out_dir, "%s_edited.svg" % base)
    tree.write(out_svg, encoding="utf-8", xml_declaration=True, pretty_print=False)
    d = diff(before, after)

    modified_ids = {m["id"] for m in d["modified"]} | set(d["added"])
    requested_ids = {ed.get("target_id") or ed.get("id") for ed in edits}
    coupled_ids = {r["geometry_sync"].get("bar_id") for r in records
                   if isinstance(r.get("geometry_sync"), dict) and r["geometry_sync"].get("bar_id")}
    expected_scope = {k for k in requested_ids | coupled_ids if k}
    protected_ids = set(before) - expected_scope
    digest_before = _subset_digest(before, protected_ids)
    digest_after = _subset_digest(after, protected_ids & set(after))
    protected_unchanged = (protected_ids <= set(after) and digest_before == digest_after)
    bar_check = check_bar_consistency(tree)
    bbox = _bbox_of_ids(tree, modified_ids) if modified_ids else None

    # formatting-only comparison
    def norm(s):
        return "".join(s.split())
    formatting_only = norm(raw_before) == norm(core.read_text(out_svg))

    render_info = {"available": False}
    if render and modified_ids:
        import export_artifacts as ex
        tmp = os.path.join(out_dir, "_render_cmp")
        os.makedirs(tmp, exist_ok=True)
        canvas = {"width": 1200, "height": 750}
        try:
            root = tree.getroot()
            vb = root.get("viewBox")
            if vb:
                parts = [float(x) for x in vb.replace(",", " ").split()]
                if len(parts) == 4:
                    canvas = {"width": parts[2], "height": parts[3]}
        except Exception:
            pass
        b = ex.run(svg_in, tmp, "before.png", "before.pdf", scale=1.0, canvas=canvas)
        a = ex.run(out_svg, tmp, "after.png", "after.pdf", scale=1.0, canvas=canvas)
        if b.get("ok") and a.get("ok"):
            allow = dict(bbox or {})
            allow["canvas_w"] = canvas["width"]
            allow["canvas_h"] = canvas["height"]
            render_info = pixel_compare(os.path.join(tmp, "before.png"),
                                        os.path.join(tmp, "after.png"), allow)
            render_info["renderer"] = a.get("backend")
        else:
            render_info = {"available": False, "reason": "no renderer for before/after comparison",
                           "before_attempts": b.get("attempts", []), "after_attempts": a.get("attempts", [])}
        shutil.rmtree(tmp, ignore_errors=True)

    change_records = {
        "schema": "scigraph.change_records/1",
        "source_svg": svg_in,
        "source_sha256": src_sha,
        "output_svg": out_svg,
        "output_sha256": core.sha256_file(out_svg),
        "requested_edits": len(edits),
        "applied": sum(1 for r in records if r.get("status") == "applied"),
        "records": records,
        "object_diff": d,
        "modified_object_ids": sorted(modified_ids),
        "modified_bbox": bbox,
        "formatting_only_change": formatting_only,
        "render_diff": render_info,
        "non_target_objects_preserved": len([k for k in before if k in after and k not in modified_ids]),
        "protected_scope": {
            "excluded_requested_ids": sorted(k for k in requested_ids if k),
            "excluded_coupled_bar_ids": sorted(k for k in coupled_ids if k),
            "object_count": len(protected_ids),
            "sha256_before": digest_before,
            "sha256_after": digest_after,
            "unchanged": protected_unchanged,
        },
        "bar_geometry_consistency": bar_check,
    }
    ok = (change_records["applied"] == len(edits)
          and not d["removed"]
          and protected_unchanged
          and bar_check["passed"]
          and (bbox is not None or not modified_ids))
    if geom_fail:
        # the label moved but the bar could not be recomputed: report it instead
        # of presenting a half-done quantitative edit as success
        change_records["geometry_sync_failed"] = [r["geometry_sync"] for r in geom_fail]
        ok = False
    if render_info.get("available") and render_info.get("outside_ratio") is not None:
        if render_info["outside_ratio"] > 0.004:
            ok = False
    change_records["ok"] = ok
    core.save_json(os.path.join(out_dir, "change_records.json"), change_records)
    return change_records


def main(argv=None):
    ap = argparse.ArgumentParser(description="M6 source-preserving SVG editing")
    ap.add_argument("--svg", required=True)
    ap.add_argument("--spec", default="")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--inventory-only", action="store_true",
                    help="list editable objects and exit; writes nothing")
    a = ap.parse_args(argv)
    if a.inventory_only:
        tree = etree.parse(a.svg)
        inv = inventory(tree)
        print(json.dumps({"objects": len(inv), "items": inv}, ensure_ascii=False, indent=2))
        return 0
    if not a.spec:
        ap.error("--spec is required unless --inventory-only is used")
    r = run(a.svg, a.spec, a.out, render=not a.no_render)
    print(json.dumps({k: r.get(k) for k in ("ok", "applied", "requested_edits", "modified_object_ids",
                                            "formatting_only_change", "render_diff", "error",
                                            "missing_ids", "protected_scope",
                                            "bar_geometry_consistency")},
                     ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
