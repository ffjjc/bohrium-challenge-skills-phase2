#!/usr/bin/env python3
"""source_editor.py — object-level, source-preserving edits of an existing SVG.

The editor changes only the objects named in the edit plan. Everything else is
compared before/after and reported, so "unchanged objects stayed unchanged" is a
measured statement rather than a claim. Unsafe input (scripts, event-handler
attributes, foreign-content embeddings, external references, DTD entities) is
refused instead of executed.

V1.1 additions:
  * partial success is never reported as full success (IA04);
  * active attributes / event handlers / embedded foreign content are rejected (IA05);
  * moving an object also moves the endpoints of connectors attached to it, by
    explicit data-from/data-to attributes or by geometry, and reports what it
    moved (D07);
  * a colour change is written both as an attribute and as an inline style, so
    it also overrides a stylesheet class rule in the real render (D08).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

UNSAFE_MARKERS = (b"<!doctype", b"<!entity", b"<script", b"javascript:", b"vbscript:",
                  b"data:text/html", b"<foreignobject", b"<iframe", b"<object", b"<embed")
EVENT_ATTR = re.compile(rb"\s+on[a-z]{3,}\s*=", re.I)
EXTERNAL_REF = re.compile(rb"(?:href|src)\s*=\s*[\"']\s*(?:https?:)?//", re.I)
CSS_EXTERNAL = re.compile(rb"(?:@import|expression\s*\(|url\s*\(\s*[\"']?\s*(?:https?:)?//)", re.I)
ANIM_HREF = re.compile(rb"attributename\s*=\s*[\"']\s*(?:xlink:href|href|on[a-z]+)", re.I)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safety_scan(path: str) -> dict:
    with open(path, "rb") as fh:
        blob = fh.read()
    return scan_text(blob)


def scan_text(blob) -> dict:
    """Safety scan of SVG bytes or text (shared by input scan, post-edit scan and render gate)."""
    if isinstance(blob, str):
        blob = blob.encode("utf-8", "replace")
    found = [m.decode("latin-1") for m in UNSAFE_MARKERS if m in blob.lower()]
    if EVENT_ATTR.search(blob):
        found.append("event-handler-attribute")
    if EXTERNAL_REF.search(blob):
        found.append("external-reference")
    if CSS_EXTERNAL.search(blob):
        found.append("external-css-or-expression")
    if ANIM_HREF.search(blob):
        found.append("animation-targeting-href")
    # an xmlns declaration is not an external reference
    if found == ["http://"] or (found and set(found) <= {"http://", "https://"}):
        text = blob.decode("utf-8", "replace")
        refs = re.findall(r'(?:href|src)\s*=\s*["\'](https?://[^"\']+)', text)
        found = [] if not refs else found
    return {"safe": not found, "markers": found}


def _tag(el) -> str:
    return el.tag.split("}")[-1]


def _walk(root) -> dict:
    out = {}
    for el in root.iter():
        eid = el.get("id")
        if eid:
            out[eid] = el
    return out


def _canon(el) -> str:
    clone = ET.fromstring(ET.tostring(el, encoding="utf-8"))
    for node in clone.iter():
        node.tail = None
        if node.text is not None and not node.text.strip():
            node.text = None
    return ET.tostring(clone, encoding="unicode")


def _float(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _points(s: str | None) -> list[tuple[float, float]]:
    out = []
    for tok in re.split(r"[\s,]+", (s or "").strip()):
        if not tok:
            continue
        try:
            out.append((float(tok), 0.0))
        except ValueError:
            pass
    pts = [(out[i][0], out[i + 1][0]) for i in range(0, len(out) - 1, 2)]
    return pts


def _points_str(pts) -> str:
    return " ".join(f"{round(x, 2)},{round(y, 2)}" for x, y in pts)


def _bbox(el):
    """Union of the simple shape geometry of an element subtree (local coordinates)."""
    xs, ys = [], []
    for node in el.iter():
        tag = _tag(node)
        if tag == "rect":
            x, y = _float(node.get("x")), _float(node.get("y"))
            xs += [x, x + _float(node.get("width"))]
            ys += [y, y + _float(node.get("height"))]
        elif tag == "circle":
            cx, cy, r = _float(node.get("cx")), _float(node.get("cy")), _float(node.get("r"))
            xs += [cx - r, cx + r]
            ys += [cy - r, cy + r]
        elif tag == "ellipse":
            cx, cy = _float(node.get("cx")), _float(node.get("cy"))
            rx, ry = _float(node.get("rx")), _float(node.get("ry"))
            xs += [cx - rx, cx + rx]
            ys += [cy - ry, cy + ry]
        elif tag == "line":
            xs += [_float(node.get("x1")), _float(node.get("x2"))]
            ys += [_float(node.get("y1")), _float(node.get("y2"))]
        elif tag in ("polyline", "polygon"):
            pts = _points(node.get("points"))
            xs += [p[0] for p in pts]
            ys += [p[1] for p in pts]
        elif tag == "path":
            nums = re.findall(r"-?\d+(?:\.\d+)?", node.get("d", ""))
            vals = [float(n) for n in nums]
            xs += vals[0::2]
            ys += vals[1::2]
    if not xs or not ys:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _inside(pt, box, pad=6.0) -> bool:
    if not box:
        return False
    x, y = pt
    return box[0] - pad <= x <= box[2] + pad and box[1] - pad <= y <= box[3] + pad


def _set_fill(el, color: str) -> dict:
    """Set fill as a presentation attribute and as an inline style (overrides class rules)."""
    info = {"attribute_before": el.get("fill"), "style_before": el.get("style"), "descendants": 0}
    el.set("fill", color)
    style = el.get("style") or ""
    if re.search(r"fill\s*:[^;]+", style):
        style = re.sub(r"fill\s*:[^;]+", f"fill:{color}", style)
    else:
        style = (style.rstrip(";") + ";" if style.strip() else "") + f"fill:{color}"
    el.set("style", style)
    if _tag(el) == "g":
        for node in el.iter():
            if node is el:
                continue
            if _tag(node) in ("rect", "circle", "ellipse", "path", "polygon", "polyline", "line", "text"):
                if node.get("fill") or node.get("class") or (node.get("style") or "").find("fill") >= 0:
                    continue
                node.set("fill", color)
                st = node.get("style") or ""
                st = (st.rstrip(";") + ";" if st.strip() else "") + f"fill:{color}"
                node.set("style", st)
                info["descendants"] += 1
    return info


def _path_points(d: str):
    """Only simple absolute M/L paths with two or more coordinate pairs are supported."""
    d = (d or "").strip()
    if not d or not re.fullmatch(r"[ML0-9eE\s.,+\-]+", d):
        return None
    if not d.upper().startswith("M"):
        return None
    if re.search(r"[^ML0-9eE\s.,+\-]", d, re.I):
        return None
    nums = re.findall(r"-?\d+(?:\.\d+)?", d)
    if len(nums) < 4 or len(nums) % 2:
        return None
    vals = [float(n) for n in nums]
    return [(vals[i], vals[i + 1]) for i in range(0, len(vals), 2)]


def _path_rewrite_first_last(d: str, pts):
    """Rewrite only the first and last coordinate pairs of a simple absolute M/L path."""
    if not pts:
        return d
    nums = list(re.finditer(r"-?\d+(?:\.\d+)?", d or ""))
    if len(nums) < 4:
        return d
    out, idx = [], 0
    for i, m in enumerate(nums):
        out.append(d[idx:m.start()])
        if i == 0:
            out.append(f"{round(pts[0][0], 2)}")
        elif i == 1:
            out.append(f"{round(pts[0][1], 2)}")
        elif i == len(nums) - 2:
            out.append(f"{round(pts[-1][0], 2)}")
        elif i == len(nums) - 1:
            out.append(f"{round(pts[-1][1], 2)}")
        else:
            out.append(m.group(0))
        idx = m.end()
    out.append(d[idx:])
    return "".join(out)


def _ancestor_transforms(root, target_id: str) -> list[dict]:
    """Ancestors (including the element) that carry a transform attribute."""
    found = []

    def walk(el, chain):
        if el.get("id") == target_id or el.get("id") == "el":
            pass
        if el.get("id") == target_id:
            for anc in chain + [el]:
                tr = (anc.get("transform") or "").strip()
                if tr:
                    found.append({"id": anc.get("id") or "", "transform": tr})
            return True
        for child in list(el):
            if walk(child, chain + [el]):
                return True
        return False

    walk(root, [])
    return found


def _linked_text_ids(root, moved_id: str) -> list[str]:
    """Text objects tied to a moved component by data-for/data-owner or id convention."""
    out = []
    for el in root.iter():
        eid = el.get("id")
        if not eid or eid == moved_id:
            continue
        if el.get("data-for") == moved_id or el.get("data-owner") == moved_id:
            out.append(eid)
            continue
        if moved_id.startswith("body-"):
            suffix = moved_id[len("body-"):]
            if eid in (f"lbl-{suffix}", f"label-{suffix}", f"text-{suffix}", f"name-{suffix}"):
                out.append(eid)
        elif moved_id.endswith("-body"):
            suffix = moved_id[:-len("-body")]
            if eid in (f"{suffix}-lbl", f"{suffix}-label", f"{suffix}-text", f"{suffix}-name"):
                out.append(eid)
    return out


def edit_svg(src: str, dst: str, ops: list[dict], original_copy: str | None = None) -> dict:
    scan = safety_scan(src)
    report = {"schema": "sciworkflow/edit-report/v1", "source": src, "output": dst,
              "safety": scan, "operations": [], "status": "failed", "warnings": [],
              "limitations": [], "connectors": {"updated": [], "conflicts": []}}
    if not scan["safe"]:
        report["status"] = "refused"
        report["reason"] = "unsafe SVG input (script / event handler / embedded content / external reference / DTD); refused"
        return report
    if original_copy:
        os.makedirs(os.path.dirname(os.path.abspath(original_copy)) or ".", exist_ok=True)
        with open(src, "rb") as fh, open(original_copy, "wb") as out:
            out.write(fh.read())

    tree = ET.parse(src)
    root = tree.getroot()
    before = _walk(root)
    canon_before = {eid: _canon(el) for eid, el in before.items()}
    touched = set()
    related = set()

    unsafe_attr_name = re.compile(r"^on[a-z]{3,}$", re.I)
    unsafe_ref_value = re.compile(r"(?:javascript:|vbscript:|data\s*:\s*text/html|^\s*(?:https?:)?//)", re.I)
    unsafe_style_value = re.compile(r"(?:@import|expression\s*\(|url\s*\(\s*[\"']?\s*(?:https?:)?//)", re.I)
    forbidden_attrs = {"href", "xlink:href", "src", "action", "formaction"}
    safety_refused = False

    for op in ops:
        kind = op.get("op")
        target = op.get("id")
        rec = {"op": kind, "id": target, "applied": False}
        el = before.get(target)
        if el is None:
            rec["reason"] = "no element with that id"
            report["operations"].append(rec)
            continue
        try:
            if kind == "set_text":
                new = op.get("text", "")
                if re.search(r"<\s*/?\s*(?:script|foreignObject|iframe|object|embed|!ENTITY|!DOCTYPE)", str(new), re.I):
                    rec["reason"] = "unsafe text rejected: active markup is not allowed in a label"
                    report["operations"].append(rec)
                    safety_refused = True
                    continue
                texts = [n for n in el.iter() if _tag(n) in ("text", "tspan")]
                holder = texts[0] if texts else el
                rec["before"] = "".join(holder.itertext())
                for n in texts:
                    for child in list(n):
                        if _tag(child) in ("tspan",):
                            n.remove(child)
                holder.text = new
                rec["after"] = new
                rec["applied"] = True
            elif kind == "set_fill":
                color = str(op.get("color", "#000000"))
                if not re.fullmatch(r"#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,24}", color.strip()):
                    rec["reason"] = "unsafe colour value rejected: expected a hex code or colour name"
                    report["operations"].append(rec)
                    safety_refused = True
                    continue
                bbox0 = _bbox(el)
                if bbox0:
                    rec["bbox"] = [round(v, 2) for v in bbox0]
                rec["before"] = el.get("fill")
                finfo = _set_fill(el, color)
                rec["after"] = el.get("fill")
                rec["style_after"] = el.get("style")
                rec["style_synced"] = True
                if finfo.get("descendants"):
                    rec["descendants_recoloured"] = finfo["descendants"]
                rec["applied"] = True
            elif kind == "set_attr":
                name = op.get("name")
                if not name:
                    rec["reason"] = "missing attribute name"
                    report["operations"].append(rec)
                    continue
                raw_name = str(name).strip()
                val = str(op.get("value", ""))
                low = raw_name.lower()
                if low.startswith("xmlns"):
                    rec["reason"] = "namespace declarations cannot be changed by an edit operation"
                    report["operations"].append(rec)
                    safety_refused = True
                    continue
                if unsafe_attr_name.fullmatch(low):
                    rec["reason"] = "unsafe attribute rejected: event-handler attributes are not allowed"
                    report["operations"].append(rec)
                    safety_refused = True
                    continue
                if low in forbidden_attrs and unsafe_ref_value.search(val):
                    rec["reason"] = "unsafe attribute rejected: active or external reference value"
                    report["operations"].append(rec)
                    safety_refused = True
                    continue
                if low == "style" and unsafe_style_value.search(val):
                    rec["reason"] = "unsafe attribute rejected: external CSS or script expression"
                    report["operations"].append(rec)
                    safety_refused = True
                    continue
                if unsafe_ref_value.search(val):
                    rec["reason"] = "unsafe attribute value rejected: active or external reference"
                    report["operations"].append(rec)
                    safety_refused = True
                    continue
                rec["before"] = el.get(raw_name)
                el.set(raw_name, val)
                rec["after"] = el.get(raw_name)
                rec["applied"] = True
            elif kind == "translate":
                dx, dy = float(op.get("dx", 0)), float(op.get("dy", 0))
                bbox = _bbox(el)
                anc_tf = _ancestor_transforms(root, target)
                linked_ids = _linked_text_ids(root, target)
                linked_done = []
                for lid in linked_ids:
                    lel = before.get(lid)
                    if lel is None:
                        continue
                    lold = lel.get("transform")
                    lel.set("transform", f"translate({dx},{dy})" + (f" {lold}" if lold else ""))
                    linked_done.append(lid)
                    touched.add(lid)
                old = el.get("transform")
                el.set("transform", f"translate({dx},{dy})" + (f" {old}" if old else ""))
                rec["before"] = old
                rec["after"] = el.get("transform")
                rec["applied"] = True
                if linked_done:
                    rec["linked_text"] = linked_done
                if bbox and (dx or dy):
                    if anc_tf:
                        lim = {"id": target, "reason": "object is inside a transformed group; "
                               "connector endpoints were not shifted automatically (matrix/transform not resolved)",
                               "transforms": anc_tf}
                        report.setdefault("limitations", []).append(lim)
                        rec["limitation"] = lim["reason"]
                    else:
                        # shift attached connectors by looking at the coordinate space before the move:
                        # endpoints inside the *unmoved* bbox are the ones that were attached.
                        shift = _shift_connectors_for_move(root, target, bbox, dx, dy)
                        rec["connector_updates"] = shift["updated"]
                        if shift.get("limitations"):
                            for lim in shift["limitations"]:
                                report.setdefault("limitations", []).append(lim)
                        if shift["conflicts"]:
                            report["connectors"]["conflicts"].extend(shift["conflicts"])
                        for u in shift["updated"]:
                            report["connectors"]["updated"].append(u)
                            if u.get("id"):
                                related.add(u["id"])
            else:
                rec["reason"] = f"unsupported op {kind}"
        except Exception as exc:
            rec["reason"] = f"{type(exc).__name__}: {exc}"
        if rec.get("applied"):
            touched.add(target)
            rec["applied_to_tag"] = _tag(el)
        report["operations"].append(rec)

    # IA05: re-scan the actual edited structure before anything is written
    try:
        xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    except Exception as exc:
        report["status"] = "refused"
        report["reason"] = f"edited XML could not be serialised for the safety re-check: {exc}"
        return report
    post = scan_text(xml_bytes)
    report["post_check"] = {"safe": post["safe"], "markers": post["markers"]}
    if safety_refused or not post["safe"]:
        report["status"] = "refused"
        if not post["safe"]:
            report["reason"] = ("edited SVG failed the post-edit safety re-check (" +
                                ", ".join(post["markers"]) + "); nothing was written")
        else:
            report["reason"] = ("one or more edit operations were rejected by the safety check; "
                                "the edit was refused and nothing was written")
        report["warnings"].append("unsafe edit request refused; no output file was written")
        report["summary"] = {"operations_requested": len(ops),
                             "operations_applied": sum(1 for o in report["operations"] if o.get("applied")),
                             "all_operations_applied": False, "preservation_ok": None,
                             "connectors_updated": 0, "connector_conflicts": 0}
        return report
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    tmp_path = dst + f".tmp-{os.getpid()}"
    with open(tmp_path, "wb") as fh:
        fh.write(xml_bytes)
    os.replace(tmp_path, dst)

    after_tree = ET.parse(dst)
    after = _walk(after_tree.getroot())
    parent_of = {}
    for parent in after_tree.getroot().iter():
        for child in list(parent):
            cid = child.get("id")
            if cid:
                parent_of[cid] = parent.get("id")
    ancestors = set()
    for tid in list(touched) + list(related):
        cur = parent_of.get(tid)
        while cur:
            ancestors.add(cur)
            cur = parent_of.get(cur)
    removed = [eid for eid in before if eid not in after]
    added = [eid for eid in after if eid not in before]
    unchanged_broken = []
    for eid, el in after.items():
        if eid in touched or eid in ancestors or eid in related or eid not in canon_before:
            continue
        if _canon(el) != canon_before[eid]:
            unchanged_broken.append(eid)

    report["objects"] = {"before": len(before), "after": len(after),
                         "removed": removed, "added": added,
                         "changed": sorted(touched),
                         "connectors_updated": [u.get("id") for u in report["connectors"]["updated"]],
                         "ancestors_updated": sorted(ancestors),
                         "untouched_but_changed": unchanged_broken}
    report["hashes"] = {"before": sha256_file(src), "after": sha256_file(dst)}
    requested = len(ops)
    applied = sum(1 for o in report["operations"] if o.get("applied"))
    preservation_ok = not removed and not unchanged_broken
    connector_ok = not report["connectors"]["conflicts"]
    report["summary"] = {"operations_requested": requested, "operations_applied": applied,
                         "all_operations_applied": applied == requested and requested > 0,
                         "preservation_ok": preservation_ok,
                         "connectors_updated": len(report["connectors"]["updated"]),
                         "connector_conflicts": len(report["connectors"]["conflicts"])}
    if applied == 0:
        report["status"] = "failed"
    elif applied < requested:
        report["status"] = "partial"
        report["warnings"].append(f"{requested - applied} requested operation(s) were not applied")
    elif not preservation_ok:
        report["status"] = "partial"
    elif not connector_ok:
        report["status"] = "partial"
        report["warnings"].append("a connector attached to a moved object could not be updated")
    elif report.get("limitations"):
        report["status"] = "partial"
        report["warnings"].append("edit applied with reported geometry limitations; see limitations[]")
    else:
        report["status"] = "ok"
    if removed:
        report["warnings"].append("elements were removed; source preservation failed")
    if unchanged_broken:
        report["warnings"].append("elements outside the edit scope changed")
    return report


def _shift_connectors_for_move(root, moved_id: str, bbox, dx: float, dy: float) -> dict:
    """Shift connectors attached to `moved_id` using endpoints inside its pre-move bbox."""
    updated, conflicts, limitations = [], [], []
    done_targets = set()
    moved_element = None
    for el in root.iter():
        if el.get("id") == moved_id:
            moved_element = el
            break
    moved_nodes = {id(n) for n in moved_element.iter()} if moved_element is not None else set()

    for parent in root.iter():
        for el in list(parent):
            if id(el) in moved_nodes:
                continue
            tag = _tag(el)
            explicit = (el.get("data-from") in (moved_id,) or el.get("data-to") in (moved_id,)
                        or el.get("data-from-node") == moved_id or el.get("data-to-node") == moved_id)
            group_connector = tag == "g" and bool(
                el.get("data-from") or el.get("data-to") or el.get("data-from-node")
                or el.get("data-to-node") or el.get("data-source") or el.get("data-target"))
            target = None
            if group_connector:
                for cand in el.iter():
                    if _tag(cand) in ("polyline", "path", "line"):
                        target = cand
                        break
            elif tag in ("line", "polyline", "path"):
                target = el
            if target is None or id(target) in done_targets:
                continue
            done_targets.add(id(target))
            gexplicit = False
            if target is not el:
                gexplicit = (el.get("data-from") in (moved_id,) or el.get("data-to") in (moved_id,)
                             or el.get("data-from-node") == moved_id or el.get("data-to-node") == moved_id)
            ttag = _tag(target)
            cid = target.get("id") or el.get("id") or ""
            rec = {"id": cid, "tag": ttag, "explicit": bool(explicit or gexplicit), "updated": False}
            if ttag == "line":
                p1 = (_float(target.get("x1")), _float(target.get("y1")))
                p2 = (_float(target.get("x2")), _float(target.get("y2")))
                hit1, hit2 = _inside(p1, bbox), _inside(p2, bbox)
                if hit1 and not hit2:
                    target.set("x1", str(round(p1[0] + dx, 2)))
                    target.set("y1", str(round(p1[1] + dy, 2)))
                    rec.update({"updated": True, "end": "start", "delta": [dx, dy]})
                elif hit2 and not hit1:
                    target.set("x2", str(round(p2[0] + dx, 2)))
                    target.set("y2", str(round(p2[1] + dy, 2)))
                    rec.update({"updated": True, "end": "end", "delta": [dx, dy]})
                elif hit1 and hit2:
                    conflicts.append({"id": cid, "reason": "both connector endpoints lie inside the moved object"})
                elif explicit or gexplicit:
                    conflicts.append({"id": cid, "reason": "connector declared on the object but no endpoint lies on it"})
                else:
                    continue
            elif ttag == "polyline":
                pts = _points(target.get("points"))
                if not pts:
                    continue
                h1, h2 = _inside(pts[0], bbox), _inside(pts[-1], bbox)
                if not (h1 or h2):
                    if explicit or gexplicit:
                        conflicts.append({"id": cid, "reason": "connector declared on the object but no endpoint lies on it"})
                    continue
                if h1:
                    pts[0] = (pts[0][0] + dx, pts[0][1] + dy)
                if h2:
                    pts[-1] = (pts[-1][0] + dx, pts[-1][1] + dy)
                target.set("points", _points_str(pts))
                rec.update({"updated": True, "ends": [e for e, h in (("start", h1), ("end", h2)) if h]})
            elif ttag == "path":
                pts = _path_points(target.get("d", ""))
                if not pts:
                    if explicit or gexplicit:
                        limitations.append({"id": cid, "reason": "complex/relative path syntax is not supported for automatic endpoint shift"})
                        conflicts.append({"id": cid, "reason": "path syntax not supported for endpoint shift"})
                    continue
                h1, h2 = _inside(pts[0], bbox), _inside(pts[-1], bbox)
                if not (h1 or h2):
                    if explicit or gexplicit:
                        conflicts.append({"id": cid, "reason": "connector declared on the object but no endpoint lies on it"})
                    continue
                new_pts = list(pts)
                if h1:
                    new_pts[0] = (pts[0][0] + dx, pts[0][1] + dy)
                if h2:
                    new_pts[-1] = (pts[-1][0] + dx, pts[-1][1] + dy)
                target.set("d", _path_rewrite_first_last(target.get("d", ""), new_pts))
                rec.update({"updated": True, "ends": [e for e, h in (("start", h1), ("end", h2)) if h]})
            if rec.get("updated"):
                updated.append(rec)
    return {"updated": updated, "conflicts": conflicts, "limitations": limitations}


def compare_renders(before_png: str, after_png: str, region=None) -> dict:
    """Pixel-level comparison of the before/after renders.

    region is an optional fractional box (x0, y0, x1, y1) in 0..1 image
    coordinates; when given, changes inside and outside the target region are
    reported separately so a colour edit is not accepted from unrelated pixels.
    """
    try:
        from PIL import Image, ImageChops
    except Exception as exc:
        return {"ok": False, "reason": f"PIL unavailable: {exc}"}
    try:
        with Image.open(before_png) as a, Image.open(after_png) as b:
            a = a.convert("RGB")
            b = b.convert("RGB")
            if a.size != b.size:
                b = b.resize(a.size)
            w, h = a.size
            diff = ImageChops.difference(a, b).convert("L")
            if region is None:
                px = list(diff.getdata())
                changed = sum(1 for v in px if v > 12)
                return {"ok": True, "size": [w, h], "changed_pixels": changed,
                        "changed_ratio": round(changed / (len(px) or 1), 5)}
            x0 = max(0, min(w - 1, int(round(region[0] * w))))
            y0 = max(0, min(h - 1, int(round(region[1] * h))))
            x1 = max(x0 + 1, min(w, int(round(region[2] * w))))
            y1 = max(y0 + 1, min(h, int(round(region[3] * h))))
            data = list(diff.getdata())
            inside_total = inside_changed = outside_total = outside_changed = 0
            for yy in range(h):
                row = yy * w
                for xx in range(w):
                    v = data[row + xx]
                    if x0 <= xx < x1 and y0 <= yy < y1:
                        inside_total += 1
                        if v > 12:
                            inside_changed += 1
                    else:
                        outside_total += 1
                        if v > 12:
                            outside_changed += 1
            changed = inside_changed + outside_changed
            return {"ok": True, "size": [w, h], "changed_pixels": changed,
                    "changed_ratio": round(changed / (len(data) or 1), 5),
                    "region": {"frac": [round(v, 4) for v in region], "pixel_box": [x0, y0, x1, y1],
                               "inside_pixels": inside_total, "inside_changed": inside_changed,
                               "inside_changed_ratio": round(inside_changed / (inside_total or 1), 5),
                               "outside_pixels": outside_total, "outside_changed": outside_changed,
                               "outside_changed_ratio": round(outside_changed / (outside_total or 1), 5),
                               "confirmed": inside_changed > 0}}
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Apply object-level edits to an SVG.")
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    ap.add_argument("--ops", required=True, help="JSON file with a list of operations")
    ap.add_argument("--original-copy")
    ap.add_argument("--report")
    args = ap.parse_args(argv)
    with open(args.ops, "r", encoding="utf-8") as fh:
        ops = json.load(fh)
    rep = edit_svg(args.src, args.dst, ops, args.original_copy)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0 if rep["status"] == "ok" else 5


if __name__ == "__main__":
    raise SystemExit(main())
