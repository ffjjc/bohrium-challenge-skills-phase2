"""Fidelity-preserving editing.

Three edit classes with different guarantees:

  style       look only; the scientific snapshot must be unchanged
  annotation  text only; a unit or entity change needs authority, a source and a
              factor, and the data are converted with it
  data        a named record changes; every other record stays put

Plus a structural edit of an SVG written by someone else, and a transaction that
keeps a half-applied edit off the disk.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import time

import svg_backend as svg
from data_model import semantic_snapshot, snapshot_diff


class EditRefused(ValueError):
    pass


def unit_token(label):
    if not label:
        return None
    m = re.search(r"[\(\[]([^\)\]]+)[\)\]]\s*$", label.strip())
    return m.group(1).strip() if m else None


def safe_join(base, rel, what="path"):
    """Resolve rel under base, refusing to leave it."""
    base_abs = os.path.abspath(base)
    cand = os.path.abspath(rel if os.path.isabs(rel) else os.path.join(base_abs, rel))
    if os.path.commonpath([cand, base_abs]) != base_abs:
        raise EditRefused("%s %r escapes the working directory %r" % (what, rel, base_abs))
    return cand


def apply_style_edits(spec, edits):
    from chart_model import STYLE_PATHS, FIGURE_PATHS
    new = copy.deepcopy(spec)
    log = []
    for e in edits:
        path = e["path"]
        parts = path.split(".")
        head = parts[0]
        leaf = parts[-1]
        allowed = (STYLE_PATHS | FIGURE_PATHS) if len(parts) == 2 and head in ("style", "figure") \
            else STYLE_PATHS
        if not (leaf in allowed or (len(parts) == 1 and leaf in allowed)):
            raise EditRefused(
                "style path %r is not a recognised visual property; editing %r would change the "
                "figure's meaning, not its look" % (path, leaf))
        if leaf == "palette":
            cols = e["value"]
            ok = isinstance(cols, list) and cols and all(
                isinstance(c, str) and (c.startswith("#") or len(c.split(",")) in (3, 4))
                for c in cols)
            if not ok:
                raise EditRefused(
                    "a palette is a list of colours, each '#rrggbb' or an (r, g, b) triple; "
                    "got %r" % (cols,))
        node = new
        for p in parts[:-1]:
            if p not in node or not isinstance(node[p], dict):
                node[p] = {}
            node = node[p]
        before = node.get(leaf)
        node[leaf] = e["value"]
        log.append({"kind": "style", "target": path, "before": before, "after": e["value"]})
    return new, log


def _convert_dataspec(dataspec, sid, factor, frm, to, reason, source):
    for s in dataspec["series"]:
        if s["series_id"] != sid:
            continue
        s["values"] = [None if v is None else v * factor for v in s["values"]]
        err = s["errors"]
        for key in ("lower", "upper", "magnitude"):
            if err.get(key):
                err[key] = [None if v is None else v * factor for v in err[key]]
        s["unit"] = to
    for rec in dataspec["records"]:
        if rec["series_id"] == sid and rec.get("uncertainty") is None \
                and rec.get("value") is not None:
            rec["value_original"] = rec.get("value_original", rec["value"])
            rec["value"] = None if rec["value"] is None else rec["value"] * factor
            rec["unit_original"] = rec.get("unit_original", rec.get("unit"))
            rec["unit"] = to
    dataspec.setdefault("transforms", []).append({
        "series_id": sid, "kind": "unit_scale", "from": frm, "to": to, "factor": factor,
        "reason": reason, "authorized": True, "source": source,
        "applies_to": ["centre", "error_magnitude"],
        "formula": "value_out = value_in * %r" % factor,
    })
    dataspec["units"] = sorted({s["unit"] for s in dataspec["series"] if s["unit"]})
    return dataspec


def apply_annotation_edits(spec, edits, dataspec=None):
    new = copy.deepcopy(spec)
    data = dataspec
    log = []
    for e in edits:
        pid = e.get("panel")
        panel = None
        for p in new["panels"]:
            if p["panel_id"] == pid:
                panel = p
                break
        if panel is None:
            raise EditRefused("panel not found: %r" % pid)
        field = e["field"]
        if field not in ("ylabel", "xlabel", "title", "legend_title"):
            raise EditRefused("field %r cannot be edited; only axis text and titles may change"
                              % field)
        before = panel.get(field)
        unit_change = None
        if field in ("ylabel", "xlabel"):
            u0, u1 = unit_token(before), unit_token(e["value"])
            if u0 != u1:
                unit_change = {"from": u0, "to": u1}
                if not e.get("authorized"):
                    raise EditRefused(
                        "changing the unit of %s from %r to %r needs an explicit source and "
                        "authorisation; refusing to relabel a scientific quantity"
                        % (pid, u0, u1))
                if not e.get("source"):
                    raise EditRefused("unit change requires a source reference")
                factor = e.get("factor")
                if u0 and u1 and factor is None:
                    raise EditRefused(
                        "a new unit on %s changes what every number means; supply the conversion "
                        "factor and the values will be converted together with the label"
                        % pid)
                if factor is not None:
                    try:
                        factor = float(factor)
                    except (TypeError, ValueError):
                        raise EditRefused("conversion factor is not a number: %r" % (e.get("factor"),))
                    if not factor > 0:
                        raise EditRefused("conversion factor must be positive")
                    if data is None:
                        raise EditRefused("cannot convert: the data model was not supplied")
                    for sid in (panel.get("series") or []):
                        data = _convert_dataspec(data, sid, factor, u0, u1,
                                                 e.get("reason") or "authorised relabel",
                                                 e.get("source"))
                    unit_change["factor"] = factor
                    unit_change["converted_series"] = list(panel.get("series") or [])
        panel[field] = e["value"]
        log.append({"kind": "annotation", "panel": pid, "field": field,
                    "before": before, "after": e["value"], "unit_change": unit_change,
                    "source": e.get("source")})
    return new, log, data


def update_data(dataspec, updates):
    """Change named records; mark them edited so provenance stays visible."""
    new = copy.deepcopy(dataspec)
    log = []
    if not updates:
        return new, log
    for u in updates:
        if not u.get("authorized"):
            raise EditRefused(
                "data update for %r is not authorised; a scientific value may only change with "
                "an explicit instruction and source" % u.get("record_id"))
        if not u.get("source"):
            raise EditRefused("data update for %r needs a source reference"
                              % u.get("record_id"))
        rid = u["record_id"]
        rec = next((r for r in new["records"] if r["record_id"] == rid), None)
        if rec is None:
            raise EditRefused("record not found: %s" % rid)
        old = rec.get("value")
        try:
            val = float(u["value"])
        except (TypeError, ValueError):
            raise EditRefused("new value for %s is not a number: %r" % (rid, u["value"]))
        rec["edit"] = {"was": old, "now": val, "reason": u.get("reason"),
                       "source": u.get("source"), "authorized": True}
        rec["value"] = val
        rec["status"] = "edited"
        hit = False
        for s in new["series"]:
            for i, r in enumerate(s["record_ids"]):
                if r == rid:
                    s["values"][i] = val
                    s["n"] = sum(1 for v in s["values"] if v is not None)
                    hit = True
        if not hit:
            raise EditRefused("record %s is not bound to any series value" % rid)
        log.append({"kind": "data", "record_id": rid, "before": old, "after": val,
                    "reason": u.get("reason"), "source": u.get("source")})
    return new, log


def edited_records(before, after):
    """Which records changed value."""
    b = {r["record_id"]: r.get("value") for r in before["records"]}
    a = {r["record_id"]: r.get("value") for r in after["records"]}
    changed = [k for k in a if k in b and a[k] != b[k]]
    added = [k for k in a if k not in b]
    removed = [k for k in b if k not in a]
    return {"changed": changed, "added": added, "removed": removed}


def apply_svg_ops(src, dst, ops):
    """Structural edit of an existing SVG, preserving all untouched elements."""
    if not os.path.exists(src):
        raise EditRefused("source svg not found: %s" % src)
    root = svg.parse(src)
    before = {el.get("id"): _fingerprint(el) for el in svg.walk(root) if el.get("id")}
    n_before = sum(1 for _ in svg.walk(root))
    log = []
    for op in ops:
        kind = op.get("op")
        target = op.get("id")
        el = None
        if target:
            for e in svg.walk(root):
                if e.get("id") == target:
                    el = e
                    break
        if el is None and kind not in ("set_text_by_content", "set_attr_by_content"):
            raise EditRefused("svg element not found: %r" % target)
        if kind == "set_style":
            old = svg._style_prop(el, op["prop"])
            svg.set_style(el, op["prop"], op["value"])
            log.append({"op": kind, "id": target, "prop": op["prop"],
                        "before": old, "after": op["value"]})
        elif kind == "set_text":
            if not svg.set_text(el, op["value"]):
                raise EditRefused("element %r has no text to replace" % target)
            log.append({"op": kind, "id": target, "before": "".join(el.itertext()),
                        "after": op["value"]})
        elif kind == "set_text_by_content":
            te = svg.find_text_element(root, op["content"])
            if te is None:
                raise EditRefused("no text equal to %r" % op["content"])
            old = "".join(te.itertext())
            te.text = op["value"]
            log.append({"op": kind, "before": old, "after": op["value"]})
        elif kind == "set_attr_by_content":
            found = None
            for e in svg.walk(root):
                if "".join(e.itertext()).strip() == op["content"] \
                        and e.tag.split("}")[-1] == op.get("tag", "text"):
                    found = e
                    break
            if found is None:
                raise EditRefused("no <%s> with content %r" % (op.get("tag", "text"),
                                                               op["content"]))
            old = found.get(op["attr"])
            found.set(op["attr"], op["value"])
            log.append({"op": kind, "attr": op["attr"], "before": old, "after": op["value"]})
        else:
            raise EditRefused("unsupported svg op: %r" % kind)
    svg.save(root, dst)
    root2 = svg.parse(dst)
    after = {el.get("id"): _fingerprint(el) for el in svg.walk(root2) if el.get("id")}
    n_after = sum(1 for _ in svg.walk(root2))
    untouched = [k for k in before if k in after and before[k] == after[k]]
    changed = [k for k in before if k in after and before[k] != after[k]]
    lost = [k for k in before if k not in after]
    return {
        "ops": log,
        "elements_before": len(before),
        "elements_after": len(after),
        "nodes_before": n_before,
        "nodes_after": n_after,
        "elements_unchanged": len(untouched),
        "elements_changed": changed,
        "elements_lost": lost,
        "fidelity": (len(untouched) / len(before)) if before else None,
        "op_applied": len(log) == len(ops),
    }


def _fingerprint(el):
    return json.dumps({"tag": el.tag.split("}")[-1],
                       "attrs": {k: v for k, v in sorted(el.attrib.items())},
                       "text": "".join(t for t in el.itertext() if t).strip()},
                      sort_keys=True, ensure_ascii=False)


def compare_snapshots(before, after):
    diffs = snapshot_diff(before, after)
    return {"identical": not diffs, "differences": diffs,
            "before": before, "after": after}


def geometry_signature(path):
    """Element id -> rounded bbox, for before/after comparison of a rendering."""
    root = svg.parse(path)
    out = {}
    for gid, g in svg.gid_geometries(root).items():
        if g["bbox"] is None:
            continue
        out[gid] = [round(v, 3) for v in g["bbox"]]
    return out


def geometry_diff(a, b, tol=0.75):
    moved, appeared, vanished = [], [], []
    for k in a:
        if k not in b:
            vanished.append(k)
        elif max(abs(a[k][i] - b[k][i]) for i in range(4)) > tol:
            moved.append(k)
    for k in b:
        if k not in a:
            appeared.append(k)
    return {"moved": sorted(moved), "appeared": sorted(appeared), "vanished": sorted(vanished)}


def value_changes(before, after):
    """Every plotted value that changed, with its position."""
    out = []
    sb = {s["series_id"]: s for s in before["series"]}
    for s in after["series"]:
        old = sb.get(s["series_id"])
        if old is None:
            continue
        for i, (a, b) in enumerate(zip(old["values"], s["values"])):
            if a != b:
                out.append({"series_id": s["series_id"], "index": i, "before": a, "after": b})
    return out


def verify_change_scope(change_log, value_changes, cmp):
    """Nothing outside the authorised change may move in the scientific content."""
    data_edits = [c for c in change_log if c["kind"] == "data"]
    unit_edits = [c for c in change_log if c.get("unit_change")]
    problems = []
    if len(value_changes) != len(data_edits):
        problems.append("%d value(s) changed but %d data edit(s) were authorised"
                        % (len(value_changes), len(data_edits)))
    label_ok = all(c["kind"] in ("style", "annotation") for c in change_log
                   if c["kind"] not in ("data",))
    if not label_ok:
        problems.append("unknown change kind in the log")
    if not data_edits and not unit_edits:
        if not cmp["identical"]:
            problems.append("a look-only edit changed the scientific snapshot: %r"
                            % cmp["differences"][:4])
    else:
        allowed = [d for d in cmp["differences"]
                   if d.startswith("series ") and ("field values" in d or "field unit" in d)]
        other = [d for d in cmp["differences"] if d not in allowed]
        if other:
            problems.append("unrelated fields changed: %r" % other[:4])
        if unit_edits and not any("field unit" in d for d in cmp["differences"]):
            problems.append("the unit edit did not reach the data model")
    return {"ok": not problems, "problems": problems,
            "n_value_changes": len(value_changes), "n_data_edits": len(data_edits),
            "n_unit_edits": len(unit_edits)}


class Transaction:
    """Stage a directory of outputs and swap it in only when the edit is sound."""

    def __init__(self, target):
        self.target = os.path.abspath(target)
        self.stage = self.target + ".stage-tmp"
        self.backup = self.target + ".prev-tmp"
        self.committed = False

    def begin(self):
        for d in (self.stage, self.backup):
            if os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True)
        os.makedirs(self.stage, exist_ok=True)
        return self.stage

    @staticmethod
    def _swap(src, dst):
        """os.replace, retried: on Windows a directory swap can be briefly locked."""
        last = None
        for _ in range(6):
            try:
                os.replace(src, dst)
                return True
            except PermissionError as exc:  # a reader still holds the directory
                last = exc
                time.sleep(0.12)
        raise last

    def commit(self):
        if os.path.isdir(self.target):
            self._swap(self.target, self.backup)
        self._swap(self.stage, self.target)
        self.committed = True
        shutil.rmtree(self.backup, ignore_errors=True)
        return self.target

    def rollback(self):
        shutil.rmtree(self.stage, ignore_errors=True)
        if os.path.isdir(self.backup) and not os.path.isdir(self.target):
            os.replace(self.backup, self.target)
        shutil.rmtree(self.backup, ignore_errors=True)
        return {"rolled_back": True, "stage_removed": not os.path.isdir(self.stage)}
