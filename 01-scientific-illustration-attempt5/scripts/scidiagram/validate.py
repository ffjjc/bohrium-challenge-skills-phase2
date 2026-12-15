"""Structural, semantic and visual validation.

What the program can decide deterministically is checked here: id integrity,
evidence resolution against the original files, numeric support, legend/data
agreement, geometry, text overflow, collision, and editable-structure presence.
Scientific interpretation (is this really an activation?) is *not* decided by a
regex; the report says so explicitly and leaves it to the agent, with the
evidence table attached.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import ir as irmod
from . import materials, safety, svgimport, util

SEV = {"P0": 0, "P1": 1, "P2": 2}


def _f(code, severity, message, refs=None, source="validation"):
    return {"code": code, "severity": severity, "message": message,
            "refs": refs or [], "source": source}


# --------------------------------------------------------------------------- #
# IR-level checks
# --------------------------------------------------------------------------- #


def _norm_num(s):
    return (str(s).replace("\u2212", "-").replace("\u00a0", " ")
            .replace("\u03bc", "\u00b5").replace("\u2013", "-"))


def _num_or_none(cell):
    if cell is None:
        return None
    s = str(cell).strip().replace(",", "")
    if not s or s.lower() in {"na", "n/a", "nan", "nd", "-", "\u2014"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _number_variants(value):
    out = set()
    try:
        f = float(value)
    except (TypeError, ValueError):
        return out
    if f.is_integer():
        out.add(str(int(f)))
        out.add("%d.0" % int(f))
    out.add(("%g" % f))
    out.add(("%.1f" % f))
    if 0 < abs(f) < 1:
        out.add(("%g" % f).lstrip("0"))
    return {v for v in out if v}


def check_ir(ir, ev_index=None, input_dir=None):
    findings = []
    metrics = {}
    ent_ids = [e["id"] for e in ir["entities"]]
    rel_ids = [r["id"] for r in ir["relations"]]
    dup = {i for i in ent_ids if ent_ids.count(i) > 1}
    for d in dup:
        findings.append(_f("IR001", "P0", "Duplicate entity id '%s'." % d, [d]))
    dup = {i for i in rel_ids if rel_ids.count(i) > 1}
    for d in dup:
        findings.append(_f("IR001", "P0", "Duplicate relation id '%s'." % d, [d]))

    by_id = {e["id"]: e for e in ir["entities"]}
    for r in ir["relations"]:
        if r["source"] not in by_id:
            findings.append(_f("IR002", "P0", "Relation %s starts at missing entity '%s'." % (r["id"], r["source"]), [r["id"]]))
        if r["target"] not in by_id:
            findings.append(_f("IR002", "P0", "Relation %s ends at missing entity '%s'." % (r["id"], r["target"]), [r["id"]]))
        if r["type"] not in irmod.RELATION_POLICY:
            findings.append(_f("IR003", "P0", "Relation %s has unknown type '%s'." % (r["id"], r["type"]), [r["id"]]))
        if r["source"] == r["target"] and r["type"] != "feedback":
            findings.append(_f("IR012", "P1", "Self-loop %s is not typed as feedback." % r["id"], [r["id"]]))
        if r["type"] == "association" and r.get("directed"):
            findings.append(_f("IR016", "P1",
                               "Relation %s is an association but is drawn as directed; correlation must not imply causation."
                               % r["id"], [r["id"]]))
        if r["type"] == "containment":
            ent = by_id.get(r["source"])
            if ent and ent.get("group") == r["target"]:
                findings.append(_f("IR010", "P2",
                                   "Containment of '%s' in '%s' is expressed both as a group and as a relation."
                                   % (r["source"], r["target"]), [r["id"]]))

    # evidence resolution and quote verification
    checked = 0
    verified = 0
    unresolved = []
    entity_ok = 0
    for e in ir["entities"]:
        if not e["evidence"]:
            if e["confidence"] == "supported":
                findings.append(_f("IR004", "P0",
                                   "Entity '%s' is marked supported but cites no evidence." % e["label"], [e["id"]]))
            else:
                findings.append(_f("IR004", "P1",
                                   "Entity '%s' has no source evidence (confidence=%s)." % (e["label"], e["confidence"]), [e["id"]]))
            continue
        ok_any = False
        for evid in e["evidence"]:
            checked += 1
            if ev_index is None:
                continue
            status, detail = ev_index.verify(evid)
            if status == "ok":
                verified += 1
                ok_any = True
            elif status == "unverifiable":
                findings.append(_f("IR006", "P2", "Evidence %s for '%s' cannot be quote-verified: %s"
                                   % (evid, e["label"], detail), [e["id"], evid]))
            else:
                unresolved.append(evid)
                findings.append(_f("IR006", "P0", "Evidence %s for '%s' failed verification: %s"
                                   % (evid, e["label"], detail), [e["id"], evid]))
        if ok_any:
            entity_ok += 1
        # numeric support
        if e.get("value") not in (None, ""):
            quotes = " ".join((ev_index.resolve(x) or {}).get("quote", "") for x in e["evidence"]) if ev_index else ""
            nums = _number_variants(e["value"])
            if nums and ev_index is not None and quotes:
                if not any(n in _norm_num(quotes) for n in nums):
                    findings.append(_f("IR007", "P0",
                                       "Value %s%s for '%s' does not appear in any cited evidence."
                                       % (e["value"], (" " + e["unit"]) if e.get("unit") else "", e["label"]),
                                       [e["id"]] + list(e["evidence"])))
                else:
                    metrics.setdefault("numbers_supported", 0)
                    metrics["numbers_supported"] += 1
            if e.get("unit") and ev_index is not None and quotes:
                unit = _norm_num(e["unit"]).strip()
                if unit and unit not in _norm_num(quotes) and unit.lower() not in _norm_num(quotes).lower():
                    findings.append(_f("IR008", "P1",
                                       "Unit '%s' for '%s' is not visible in the cited evidence." % (unit, e["label"]),
                                       [e["id"]]))

    rel_ok = 0
    for r in ir["relations"]:
        if not r["evidence"]:
            sev = "P0" if r["confidence"] == "supported" else "P1"
            findings.append(_f("IR004", sev, "Relation %s (%s) cites no evidence." % (r["id"], r["type"]), [r["id"]]))
            continue
        ok_any = False
        for evid in r["evidence"]:
            checked += 1
            if ev_index is None:
                continue
            status, detail = ev_index.verify(evid)
            if status == "ok":
                verified += 1
                ok_any = True
            elif status == "unverifiable":
                findings.append(_f("IR006", "P2", "Evidence %s for relation %s unverifiable: %s"
                                   % (evid, r["id"], detail), [r["id"], evid]))
            else:
                unresolved.append(evid)
                findings.append(_f("IR006", "P0", "Evidence %s for relation %s failed verification: %s"
                                   % (evid, r["id"], detail), [r["id"], evid]))
        if ok_any:
            rel_ok += 1

    # confidence coherence
    has_uncertainty = {u["statement"] for u in ir.get("uncertainties", [])}
    for e in ir["entities"] + ir["relations"]:
        conf = e.get("confidence")
        if conf not in irmod.CONFIDENCE:
            findings.append(_f("IR009", "P1", "Invalid confidence '%s' on %s." % (conf, e["id"]), [e["id"]]))
        if conf in ("inferred", "unsupported", "conflict", "unknown") and not ir.get("uncertainties"):
            findings.append(_f("IR015", "P1",
                               "%s is marked %s but no uncertainty statement is recorded." % (e["id"], conf), [e["id"]]))

    # relation type coverage in legend
    legend_items = (ir.get("legends") or [{}])[0].get("items", [])
    legend_rel = {i["key"] for i in legend_items if i.get("kind") == "relation"}
    for t in sorted({r["type"] for r in ir["relations"]}):
        if t not in legend_rel:
            findings.append(_f("IR024", "P1", "Relation type '%s' has no legend entry." % t))

    # datasets
    for ds in ir["datasets"]:
        if ds.get("unsupported_chart"):
            findings.append(_f("IR036", "P0",
                               "Chart type '%s' is requested but not supported (bar, line, scatter); "
                               "no chart was drawn instead of substituting another type."
                               % ds["unsupported_chart"], [ds.get("id")]))
            continue
        if ds.get("error"):
            findings.append(_f("IR030", "P0", "Dataset %s failed to load: %s" % (ds.get("id"), ds["error"]), [ds.get("id")]))
            continue
        cats = ds.get("categories", [])
        if len(set(cats)) != len(cats):
            findings.append(_f("IR014", "P0", "Dataset %s has duplicate categories: %s"
                               % (ds["id"], ", ".join(sorted({c for c in cats if cats.count(c) > 1}))), [ds["id"]]))
        for w in ds.get("warnings", []):
            findings.append(_f("IR013", "P2", "Dataset %s: %s" % (ds["id"], w), [ds["id"]]))
        if ds.get("series") and not ds.get("y_unit") and not all(s.get("unit") for s in ds["series"]):
            findings.append(_f("IR017", "P2", "Dataset %s has no unit; the axis will be unitless." % ds["id"], [ds["id"]]))
        # legend series must match data series exactly
        ds_keys = [s["key"] for s in ds.get("series", [])]
        legend_series = {i["key"] for i in legend_items if i.get("kind") == "series"}
        missing = [k for k in ds_keys if k not in legend_series]
        if missing:
            findings.append(_f("IR025", "P1", "Dataset %s series missing from legend: %s" % (ds["id"], ", ".join(missing)), [ds["id"]]))
        # values must still match the file on disk
        if input_dir and ds.get("resolved_path"):
            table = materials.read_csv_table(Path(ds["resolved_path"]))
            if not table.get("error"):
                mismatch = 0
                hdr = table["header"]
                cat_idx = hdr.index(ds["category_column"]) if ds.get("category_column") in hdr else 0
                for ri, row in enumerate(table["rows"]):
                    if ri >= len(ds["categories"]):
                        break
                    if cat_idx < len(row) and row[cat_idx].strip() != ds["categories"][ri]:
                        mismatch += 1
                    for s in ds.get("series", []):
                        ci = hdr.index(s["key"]) if s["key"] in hdr else -1
                        if ci >= 0 and ri < len(ds["values"].get(s["key"], [])):
                            raw = _num_or_none(row[ci]) if ci < len(row) else None
                            val = ds["values"][s["key"]][ri]
                            if raw is None and val is not None:
                                mismatch += 1
                            elif raw is not None and val is not None and abs(raw - val) > 1e-9:
                                mismatch += 1
                if mismatch:
                    findings.append(_f("IR031", "P0",
                                       "Dataset %s in the IR diverges from %s in %d cell(s)."
                                       % (ds["id"], Path(ds["resolved_path"]).name, mismatch), [ds["id"]]))

    # structure completeness
    if not ir.get("title"):
        findings.append(_f("IR018", "P1", "Figure has no title."))
    if not ir["entities"] and not ir["datasets"]:
        findings.append(_f("IR032", "P0", "Nothing to draw: no entities and no datasets."))
    for g in ir["groups"]:
        if not g.get("members"):
            findings.append(_f("IR033", "P2", "Group '%s' has no members and will not be drawn." % g["id"], [g["id"]]))

    total_ent = len(ir["entities"])
    metrics.update({
        "evidence_citations": checked,
        "evidence_verified": verified,
        "evidence_resolution_rate": round(verified / checked, 3) if checked else None,
        "entities_with_verified_evidence": entity_ok,
        "relations_with_verified_evidence": rel_ok,
        "entity_evidence_coverage": round(entity_ok / total_ent, 3) if total_ent else None,
        "unresolved_evidence_ids": sorted(set(unresolved)),
    })
    return findings, metrics


# --------------------------------------------------------------------------- #
# Scene / SVG checks
# --------------------------------------------------------------------------- #


def _parse_svg(path):
    text = Path(path).read_text(encoding="utf-8")
    try:
        from lxml import etree

        root = safety.etree_parse(text)
        return root, text, "lxml"
    except Exception:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(text)
        return root, text, "ElementTree"


def check_svg(scene, ir, svg_path, fonts=None):
    findings = []
    metrics = {}
    if not Path(svg_path).exists():
        return [_f("SV001", "P0", "SVG source file is missing: %s" % svg_path)], {"svg_parsed": False}
    try:
        root, text, parser = _parse_svg(svg_path)
    except Exception as exc:
        return [_f("SV001", "P0", "SVG is not well-formed XML: %s" % exc)], {"svg_parsed": False}

    def local(tag):
        return tag.split("}")[-1] if isinstance(tag, str) else ""

    ids = []
    tags = {}
    images = 0
    texts = []
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        t = local(el.tag)
        tags[t] = tags.get(t, 0) + 1
        if t == "image":
            images += 1
        if el.get("id"):
            ids.append(el.get("id"))
        if t == "text":
            texts.append("".join(el.itertext()).strip())
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        findings.append(_f("SV002", "P0", "Duplicate SVG ids: %s" % ", ".join(dup[:10]), dup[:10]))
    if images and tags.get("image", 0) > 0:
        findings.append(_f("SV003", "P1", "SVG embeds %d raster image(s); editable vector elements are still present, "
                                          "but check that the raster is not carrying scientific content." % images))

    vp = svgimport.viewport(root)
    width, height = vp["width_px"], vp["height_px"]
    if width is None:
        width = float(scene["width"])
    if height is None:
        height = float(scene["height"])
    vb = vp["viewBox"]
    if vb:
        vw, vh = vb[2], vb[3]
        if abs(vp["scale_x"] - vp["scale_y"]) > 0.01:
            findings.append(_f("SV004", "P1",
                               "SVG width/height and viewBox are scaled differently (%.3f x %.3f); "
                               "the drawing is distorted when it is opened." %
                               (vp["scale_x"], vp["scale_y"])))
    else:
        findings.append(_f("SV004", "P1", "SVG has no usable viewBox."))
    for issue in vp["issues"]:
        findings.append(_f("SV016", "P2", issue))

    # entity / relation presence in the DOM
    ent_ids = {e["id"] for e in ir["entities"]}
    rel_ids = {r["id"] for r in ir["relations"]}
    dom_ents = set(re.findall(r'data-entity-id="([^"]+)"', text))
    dom_rels = set(re.findall(r'data-relation-id="([^"]+)"', text))
    missing_e = ent_ids - dom_ents
    missing_r = rel_ids - dom_rels
    if missing_e:
        findings.append(_f("SV005", "P0", "Entities absent from the SVG: %s" % ", ".join(sorted(missing_e)), sorted(missing_e)))
    if missing_r:
        findings.append(_f("SV006", "P0", "Relations absent from the SVG: %s" % ", ".join(sorted(missing_r)), sorted(missing_r)))

    # geometry checks
    W, H = width, height
    over_canvas = []
    for e in ir["entities"]:
        box = scene.get("nodes", {}).get(e["id"])
        if not box:
            continue
        if box["x"] < -0.5 or box["y"] < -0.5 or box["x"] + box["w"] > W + 0.5 or box["y"] + box["h"] > H + 0.5:
            over_canvas.append(e["id"])
    if over_canvas:
        findings.append(_f("SV007", "P0", "Elements outside the canvas: %s" % ", ".join(over_canvas), over_canvas))

    # text overflow inside entity boxes
    overflow = []
    if fonts is not None:
        pad = 2 * 11.0 - 2
        for p in scene["primitives"]:
            if p.get("role") not in ("entity-label", "entity-note"):
                continue
            eid = (p.get("meta") or {}).get("entity_id")
            box = scene.get("nodes", {}).get(eid)
            if not box:
                continue
            limit = box["w"] - 2
            for line in p.get("lines", []):
                w = fonts.measure(line, p["size"], p.get("family", "sans"), p.get("weight", "normal"))
                if w > limit:
                    overflow.append((eid, line, round(w, 1), round(limit, 1)))
    if overflow:
        findings.append(_f("SV008", "P1", "Label text wider than its box in %d place(s), e.g. %s"
                           % (len(overflow), overflow[0][0]), [o[0] for o in overflow]))

    # node overlap
    boxes = [(k, v) for k, v in scene.get("nodes", {}).items()]
    overlaps = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            a, b = boxes[i][1], boxes[j][1]
            area = util.bbox_overlap_area((a["x"], a["y"], a["w"], a["h"]), (b["x"], b["y"], b["w"], b["h"]))
            if area > 4:
                overlaps.append((boxes[i][0], boxes[j][0], round(area, 1)))
    if overlaps:
        findings.append(_f("SV009", "P1", "%d overlapping node pair(s), e.g. %s/%s"
                           % (len(overlaps), overlaps[0][0], overlaps[0][1]), [o[0] for o in overlaps[:6]]))

    # a compartment box must not enclose nodes that are not its members
    false_containment = []
    for gid, g in (scene.get("groups") or {}).items():
        if g.get("chip"):
            continue
        members = set(g.get("members", []))
        for nid, box in (scene.get("nodes") or {}).items():
            if nid in members:
                continue
            cx, cy = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
            if g["x"] < cx < g["x"] + g["w"] and g["y"] < cy < g["y"] + g["h"]:
                false_containment.append((gid, nid))
    if false_containment:
        findings.append(_f("SV013", "P1",
                           "%d node(s) sit inside a compartment they do not belong to, e.g. %s in %s"
                           % (len(false_containment), false_containment[0][1], false_containment[0][0]),
                           [f[0] for f in false_containment]))

    # legend integrity: a symbol that drifted away from its label means the
    # path transform used one offset for x and another for y.
    legend_labels, legend_symbols = [], []
    for p in scene.get("primitives", []):
        role = p.get("role") or ""
        if role == "legend-label" and p.get("kind") == "text":
            legend_labels.append(p["y"])
        elif role == "legend-symbol":
            if p.get("kind") == "rect":
                legend_symbols.append(p["y"] + p["h"] / 2)
            elif p.get("kind") == "ellipse":
                legend_symbols.append(p["cy"])
            elif p.get("kind") == "polygon" and p.get("points"):
                legend_symbols.append(sum(q[1] for q in p["points"]) / len(p["points"]))
            elif p.get("kind") == "path" and p.get("d"):
                ys = [v for c in p["d"] for v in c[2::2]]
                if ys:
                    legend_symbols.append(sum(ys) / len(ys))
            elif p.get("kind") == "text":
                legend_symbols.append(p["y"])
    if legend_labels and legend_symbols:
        rows = sorted(legend_labels)
        stray = [y for y in legend_symbols
                 if min(abs(y - r) for r in rows) > 14.0]
        if stray:
            findings.append(_f("SV015", "P1",
                               "%d legend symbol(s) are detached from their label row (y=%.0f vs label rows %s)"
                               % (len(stray), stray[0], [round(r) for r in rows[:4]])))

    # edge labels must not sit on a node or on each other
    label_boxes, node_boxes = [], []
    for p in scene.get("primitives", []):
        role = p.get("role")
        kind = p.get("kind")
        if role == "edge-label-bg" and kind == "rect":
            label_boxes.append((p["x"], p["y"], p["w"], p["h"], p.get("id")))
        elif role == "entity":
            if kind == "rect":
                node_boxes.append((p["x"], p["y"], p["w"], p["h"],
                                   (p.get("meta") or {}).get("entity_id")))
            elif kind == "ellipse":
                node_boxes.append((p["cx"] - p["rx"], p["cy"] - p["ry"], 2 * p["rx"], 2 * p["ry"],
                                   (p.get("meta") or {}).get("entity_id")))
            elif kind == "polygon" and p.get("points"):
                xs = [q[0] for q in p["points"]]
                ys = [q[1] for q in p["points"]]
                node_boxes.append((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys),
                                   (p.get("meta") or {}).get("entity_id")))

    def _overlap(a, b, pad=0.0):
        return (a[0] + pad < b[0] + b[2] and a[0] + a[2] - pad > b[0]
                and a[1] + pad < b[1] + b[3] and a[1] + a[3] - pad > b[1])

    label_hits = []
    for i, lb in enumerate(label_boxes):
        for nb in node_boxes:
            if _overlap(lb, nb, pad=1.0):
                label_hits.append((lb[4], "node %s" % nb[4]))
        for other in label_boxes[i + 1:]:
            if _overlap(lb, other, pad=1.0):
                label_hits.append((lb[4], "label %s" % other[4]))
    if label_hits:
        findings.append(_f("SV018", "P1",
                           "%d edge label(s) overlap a node or another label: %s"
                           % (len(label_hits),
                              "; ".join("%s vs %s" % h for h in label_hits[:3])),
                           [h[0] for h in label_hits if h[0]][:6]))

    # chart labels: category labels must not overlap each other, and a value
    # label must not sit on an error bar that belongs to another bar
    def _tw(s, size, weight="normal"):
        if fonts is None:
            return len(s) * size * 0.55
        try:
            return fonts.measure(s, size, "sans", weight)
        except Exception:
            return len(s) * size * 0.55

    cat_boxes, val_boxes, err_segs = [], [], []
    for p in scene.get("primitives", []):
        role = p.get("role")
        if role == "chart-tick" and p.get("kind") == "text":
            txt = "".join(p.get("lines") or [])
            w = _tw(txt, p.get("size", 10), p.get("weight", "normal"))
            cat_boxes.append((p["x"] - w / 2, p["y"] - p.get("size", 10) * 0.8, w,
                              p.get("size", 10) * 1.15, p.get("id"), txt))
        elif role == "chart-value" and p.get("kind") == "text":
            txt = "".join(p.get("lines") or [])
            w = _tw(txt, p.get("size", 10), "normal")
            val_boxes.append((p["x"] - w / 2, p["y"] - p.get("size", 10) * 0.8, w,
                              p.get("size", 10) * 1.1, p.get("id"), txt))
        elif role == "chart-error" and p.get("kind") == "line" and abs(p["x1"] - p["x2"]) < 0.01:
            err_segs.append((p["x1"], min(p["y1"], p["y2"]), max(p["y1"], p["y2"]), p.get("id")))

    chart_hits = []
    for i, a in enumerate(cat_boxes):
        for b in cat_boxes[i + 1:]:
            if _overlap(a, b, pad=0.5):
                chart_hits.append("category labels %r and %r overlap" % (a[5], b[5]))
                break
    for vb in val_boxes:
        for ex, ey0, ey1, eid in err_segs:
            if vb[0] - 1 < ex + 1 and vb[0] + vb[2] + 1 > ex - 1 and \
                    vb[1] - 1 < ey1 and vb[1] + vb[3] + 1 > ey0:
                own = (vb[4] or "").replace("-val-", "-err-").split("-err-")
                if not (vb[4] and own and vb[4].replace("-val-", "-err-") == eid):
                    chart_hits.append("value label %r sits on an error bar" % vb[5])
                    break
    if chart_hits:
        findings.append(_f("SV019", "P1",
                           "%d chart label collision(s): %s" % (len(chart_hits), "; ".join(chart_hits[:3]))))

    # edge collisions with nodes
    collisions = 0
    edge_detail = []
    for rid, geo in scene.get("edges", {}).items():
        pts = geo["points"]
        ends = {geo["src"], geo["tgt"]}
        for nid, box in scene.get("nodes", {}).items():
            if nid in ends:
                continue
            b = (box["x"], box["y"], box["w"], box["h"])
            if any(util.segment_intersects_bbox(p1, p2, b, pad=0) for p1, p2 in zip(pts, pts[1:])):
                collisions += 1
                edge_detail.append((rid, nid))
                break
    if collisions:
        findings.append(_f("SV010", "P1", "%d relation(s) cross an unrelated node, e.g. %s over %s"
                           % (collisions, edge_detail[0][0], edge_detail[0][1]),
                           [d[0] for d in edge_detail]))

    # arrowhead at target end
    missing_arrow = []
    for r in ir["relations"]:
        pol = irmod.RELATION_POLICY.get(r["type"], {})
        if pol.get("marker") in (None, "none"):
            continue
        eid = "rel-%s-arrow" % util.safe_id(r["id"])
        if eid not in ids and not any(x.startswith("rel-%s-" % util.safe_id(r["id"])) and
                                     x.split("-")[-1] in ("arrow", "tbar", "open", "diamond", "q") for x in ids):
            missing_arrow.append(r["id"])
    if missing_arrow:
        findings.append(_f("SV011", "P1", "Relations without their semantic marker: %s" % ", ".join(missing_arrow), missing_arrow))

    # legend coherence with data
    legend_ok, legend_metrics = _legend_check(scene, ir)
    metrics.update(legend_metrics)
    for msg in legend_ok:
        findings.append(_f("SV012", "P1", msg))

    id_set = set(ids)
    label_ids = {i for i in id_set if i.endswith("-label")}
    ent_labels = {util.safe_id(e["id"]): ("ent-%s-label" % util.safe_id(e["id"])) in id_set
                  for e in ir["entities"]}
    text_objects = len(texts)
    metrics.update({
        "svg_parsed": True, "parser": parser,
        "svg_width": width, "svg_height": height,
        "svg_viewport": {"units": vp["units"], "viewBox": vp["viewBox"],
                         "scale": [round(vp["scale_x"], 4), round(vp["scale_y"], 4)],
                         "issues": vp["issues"]},
        "text_elements": len(texts),
        "distinct_text_labels": len(set(t for t in texts if t)),
        "ids": len(ids), "duplicate_ids": len(dup),
        "raster_images": images,
        "node_count": len(ir["entities"]),
        "relation_count": len(ir["relations"]),
        "overlaps": len(overlaps), "text_overflow": len(overflow),
        "edge_node_collisions": collisions, "outside_canvas": len(over_canvas),
        # "editable" means the words are <text> objects a user can select and
        # retype, not pixels inside a bitmap; the second number says how many
        # entities actually carry their label as text.
        "editable_text_ratio": round(text_objects / max(1, text_objects + images), 2),
        "entity_label_coverage": round(sum(ent_labels.values()) / max(1, len(ent_labels)), 2),
    })
    return findings, metrics


def _legend_check(scene, ir):
    """Check that the legend in the drawing matches the data actually plotted."""
    msgs = []
    m = {"legend_items": 0, "legend_missing": 0}
    legends = ir.get("legends") or []
    if not legends:
        return msgs, m
    items = legends[0].get("items", [])
    m["legend_items"] = len(items)
    keys = {(i.get("kind"), i.get("key")) for i in items}
    for r in ir["relations"]:
        if ("relation", r["type"]) not in keys:
            msgs.append("Legend misses relation type '%s'." % r["type"])
            m["legend_missing"] += 1
    for ds in ir["datasets"]:
        for s in ds.get("series", []):
            if ("series", s["key"]) not in keys:
                msgs.append("Legend misses data series '%s'." % s["key"])
                m["legend_missing"] += 1
        # bar fills must equal the series colour used in the legend
        for s in ds.get("series", []):
            color = None
            for i in items:
                if i.get("kind") == "series" and i.get("key") == s["key"]:
                    color = i.get("fill")
            if not color:
                continue
            bars = [p for p in scene["primitives"] if p.get("role") == "chart-bar"
                    and (p.get("meta") or {}).get("series") == s["key"]]
            if bars and {p["fill"] for p in bars} != {color}:
                msgs.append("Bar colour for series '%s' does not match the legend swatch." % s["key"])
                m["legend_missing"] += 1
    return msgs, m


# --------------------------------------------------------------------------- #
# Export checks
# --------------------------------------------------------------------------- #


def check_exports(export_info):
    findings = []
    metrics = {}
    for fmt, res in (export_info or {}).items():
        if fmt == "svg":
            ok = res.get("exists")
            metrics["svg"] = {"ok": bool(ok), "bytes": res.get("bytes")}
            if not ok:
                findings.append(_f("EX001", "P0", "SVG source missing or empty."))
            continue
        insp = res.get("inspection") or {}
        metrics[fmt] = {"ok": bool(res.get("ok")), "backend": res.get("backend"),
                        "bytes": insp.get("bytes")}
        if not res.get("ok"):
            findings.append(_f("EX002", "P0", "%s export failed: %s" % (fmt.upper(), res.get("error", "unknown"))))
            continue
        if fmt == "png":
            metrics[fmt].update({"width": insp.get("width"), "height": insp.get("height"),
                                 "ink_coverage": insp.get("ink_coverage"), "dpi": insp.get("dpi")})
            if insp.get("ink_coverage", 0) < 0.01:
                findings.append(_f("EX003", "P1", "PNG has almost no ink (coverage %.3f); check for a blank render."
                                   % insp.get("ink_coverage", 0)))
        if fmt == "pdf":
            metrics[fmt].update({"page_mm": insp.get("page_mm"), "fonts": insp.get("fonts"),
                                 "font_files": insp.get("font_files"),
                                 "text_chars": insp.get("text_chars_extracted")})
            if not insp.get("font_files"):
                findings.append(_f("EX004", "P1", "PDF has no embedded font file; fonts may be substituted on another machine."))
            if insp.get("text_ok") is False:
                findings.append(_f("EX005", "P1", "Text could not be extracted from the PDF; labels may be outlines."))
    return findings, metrics


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def _check_chart_geometry(scene):
    """Compare drawn primitives against the declared data-to-pixel mapping.

    A value can be right in the IR and still be drawn on the wrong side of the
    axis; this check reads the SVG-bound geometry, not the IR.
    """
    findings, checked, mismatches = [], 0, []
    prims = {(p.get("id") or ""): p for p in scene.get("primitives", [])}
    for chart in scene.get("charts") or []:
        m = chart.get("mapping") or {}
        if not m:
            continue
        lo, hi = m["lo"], m["hi"]
        if hi <= lo:
            continue
        axis_y = m["axis_y"]
        span = m["plot_h"] / (hi - lo)
        zero_y = m["zero_y"]

        def y_of(v):
            return axis_y - (v - lo) * span

        values = chart.get("values") or {}
        for si, key in enumerate(chart.get("series") or []):
            for ci, v in enumerate(values.get(key) or []):
                if v is None or not isinstance(v, (int, float)):
                    continue
                checked += 1
                dy = abs(y_of(v) - zero_y)
                if chart.get("chart") == "bar":
                    prim = prims.get("chart-%s-bar-%d-%d" % (chart["dataset"], ci + 1, si + 1))
                    if prim is None:
                        mismatches.append((key, ci, "bar missing"))
                        continue
                    want_top, want_bottom = sorted((y_of(v), zero_y))
                    got_top, got_bottom = prim["y"], prim["y"] + prim["h"]
                    if abs(want_top - got_top) > 1.2 or abs(want_bottom - got_bottom) > 1.2:
                        mismatches.append((key, ci, "bar geometry %.1f/%.1f vs %.1f/%.1f"
                                           % (got_top, got_bottom, want_top, want_bottom)))
                    elif dy > 1.5:
                        # sign check: positive values grow upward from zero
                        if v > 0 and prim["y"] + prim["h"] > zero_y + 1.2:
                            mismatches.append((key, ci, "positive bar drawn below zero"))
                        if v < 0 and prim["y"] < zero_y - 1.2:
                            mismatches.append((key, ci, "negative bar drawn above zero"))
                else:
                    prim = prims.get("chart-%s-pt-%d-%d" % (chart["dataset"], ci + 1, si + 1))
                    if prim is None:
                        mismatches.append((key, ci, "point missing"))
                        continue
                    if abs(prim["cy"] - y_of(v)) > 1.2:
                        mismatches.append((key, ci, "point y %.1f vs %.1f" % (prim["cy"], y_of(v))))
    if mismatches:
        findings.append(_f("CH001", "P0",
                           "%d plotted value(s) disagree with their data position, e.g. %s category %d: %s"
                           % (len(mismatches), mismatches[0][0], mismatches[0][1] + 1, mismatches[0][2])))
    return findings, {"chart_values_checked": checked, "chart_mapping_errors": len(mismatches)}


def _check_fonts(ir, fonts):
    """CJK text without a resolved CJK font renders as blanks or boxes."""
    if not fonts:
        return []
    from .textmetrics import _CJK

    texts = [str(e.get("label") or "") for e in (ir.get("entities") or [])]
    texts += [str(r.get("label") or "") for r in (ir.get("relations") or [])]
    texts.append(str(ir.get("title") or ""))
    if not any(_CJK.search(t) for t in texts):
        return []
    if getattr(fonts, "disabled", False):
        return [_f("SV014", "P1",
                   "CJK text is present but font discovery was disabled; glyphs may be missing from the exports.")]
    if not getattr(fonts, "cjk_font", None):
        return [_f("SV014", "P1",
                   "CJK text is present but no CJK font file was found; the exports may show missing glyphs.")]
    return []


def validate(ir, scene, svg_path, ev_index=None, input_dir=None, fonts=None, exports=None,
             skip_layout_checks=False, skip_evidence=False, skip_ir=False, skip_relation_checks=False):
    f1, m1 = check_ir(ir, ev_index, input_dir)
    f2, m2 = check_svg(scene, ir, svg_path, fonts)
    f3, m3 = check_exports(exports or {})
    from . import semantics

    f4, semantic = ([], None) if skip_evidence else semantics.check_relations(ir, ev_index)
    f5 = _check_fonts(ir, fonts)
    f6, m6 = _check_chart_geometry(scene)
    findings = f1 + f2 + f3 + f4 + f5 + f6
    if skip_ir:
        # external SVG: there is no semantic model to check
        findings = [f for f in findings if not f["code"].startswith(("IR", "SE", "CH"))]
        m1 = {}
        semantic = None
    if skip_relation_checks:
        findings = [f for f in findings if f["code"] not in ("SV006", "SV011", "SV012")]
    if skip_evidence:
        drop = {"IR004", "IR005", "IR006", "IR007", "IR008", "SE001", "SE002", "SE003"}
        findings = [f for f in findings if f["code"] not in drop]
        m1 = {k: (None if "evidence" in k else v) for k, v in m1.items()}
    if skip_layout_checks:
        drop = {"SV007", "SV008", "SV009", "SV010"}
        findings = [f for f in findings if f["code"] not in drop]
        for k in ("overlaps", "text_overflow", "edge_node_collisions", "outside_canvas"):
            m2[k] = None
    counts = {"P0": 0, "P1": 0, "P2": 0}
    for f in findings:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    metrics = {}
    metrics.update(m1)
    metrics.update(m2)
    metrics.update(m3)
    metrics.update(m6)
    # geometry totals
    if scene:
        metrics["canvas"] = {"width": scene.get("width"), "height": scene.get("height")}
        metrics["primitives"] = len(scene.get("primitives", []))
        metrics["layout_warnings"] = scene.get("warnings", [])
    report = {
        "ok": counts["P0"] == 0,
        "counts": counts,
        "findings": [
            {"code": f["code"], "severity": f["severity"], "message": f["message"], "refs": f["refs"]}
            for f in sorted(findings, key=lambda x: (SEV[x["severity"]], x["code"]))
        ],
        "metrics": metrics,
        "semantic_review": semantic,
        "scope_note": (
            "Programmatic checks cover structure, evidence resolution, numeric support, legend/data agreement "
            "and geometry. Whether a relation is scientifically correct (e.g. activation vs inhibition) still "
            "requires the agent's reading of the cited evidence; a clean report is not proof of scientific truth."
        ),
        "validated_at": util.now_iso(),
    }
    return report


def write_report(report, path):
    util.write_json(path, report)
    md = ["# Validation report", "",
          "- status: **%s**" % ("PASS (no P0)" if report["ok"] else "BLOCKED (P0 present)"),
          "- P0: %d, P1: %d, P2: %d" % (report["counts"]["P0"], report["counts"]["P1"], report["counts"]["P2"]), ""]
    if report["findings"]:
        md.append("| severity | code | message |")
        md.append("|---|---|---|")
        for f in report["findings"]:
            md.append("| %s | %s | %s |" % (f["severity"], f["code"], f["message"].replace("|", "/")))
    else:
        md.append("No findings.")
    md += ["", "## Metrics", "", "```json", json.dumps(report["metrics"], ensure_ascii=False, indent=2), "```", "",
           "> " + report["scope_note"]]
    Path(path).with_suffix(".md").write_text("\n".join(md), encoding="utf-8")
