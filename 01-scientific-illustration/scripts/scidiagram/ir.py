"""Scientific Diagram IR: schema defaults, authoring-spec normalisation, datasets.

Two layers are kept strictly apart:

* the *authoring spec* - the compact file an agent writes after reading the
  materials (entities, relations, groups, data, layout, export);
* the *IR* - the normalised, ids-checked, geometry-bound representation that
  rendering and validation consume.

The IR is an internal model.  It is **not** the official ``output_contract``;
``contract.py`` maps results onto that contract when one is provided.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path

from . import materials, util

IR_VERSION = "1.0"

# --------------------------------------------------------------------------- #
# Visual grammar (defaults; resources/styles.json may override)
# --------------------------------------------------------------------------- #

PALETTE = {
    "blue": "#0072B2", "orange": "#E69F00", "green": "#009E73", "red": "#D55E00",
    "purple": "#CC79A7", "sky": "#56B4E9", "yellow": "#F0E442", "grey": "#595959",
    "lightgrey": "#D9D9D9", "black": "#1A1A1A", "teal": "#00736B", "brown": "#8C510A",
}

CATEGORY_STYLE = {
    # category          shape          fill key    edge key   role
    "gene":           ("rounded",   "blue",    "blue"),
    "transcript":     ("rounded",   "sky",     "sky"),
    "protein":        ("hexagon",   "orange",  "orange"),
    "receptor":       ("pill",      "orange",  "orange"),
    "cytokine":       ("hexagon",   "purple",  "purple"),
    "enzyme":         ("hexagon",   "green",   "green"),
    "complex":        ("double_box", "purple", "purple"),
    "metabolite":     ("ellipse",   "green",   "green"),
    "ion":            ("ellipse",   "yellow",  "brown"),
    "cell":           ("dashed_box", "sky",    "sky"),
    "organelle":      ("dashed_box", "sky",    "sky"),
    "tissue":         ("dashed_box", "sky",    "sky"),
    "organism":       ("pill",      "sky",     "sky"),
    "stimulus":       ("flag",      "yellow",  "brown"),
    "condition":      ("note",      "yellow",  "brown"),
    "process":        ("box",       "lightgrey", "grey"),
    "step":           ("box",       "lightgrey", "grey"),
    "decision":       ("diamond",   "lightgrey", "grey"),
    "sample":         ("box",       "sky",     "sky"),
    "measurement":    ("box",       "green",   "green"),
    "outcome":        ("pill",      "red",     "red"),
    "data_category":  ("swatch",    "grey",    "grey"),
    "pathway":        ("rounded",   "grey",    "grey"),
    "annotation":     ("none",      "grey",    "grey"),
}

CATEGORY_ALIASES = {
    "mrna": "transcript", "rna": "transcript", "mirna": "transcript",
    "tf": "protein", "transcription factor": "protein", "kinase": "enzyme",
    "phosphatase": "enzyme", "ligand": "cytokine", "growth factor": "cytokine",
    "chemokine": "cytokine", "receptor complex": "complex", "dimer": "complex",
    "small molecule": "metabolite", "drug": "metabolite", "inhibitor": "metabolite",
    "treatment": "stimulus", "stress": "stimulus", "signal": "stimulus",
    "assay": "measurement", "readout": "measurement", "phenotype": "outcome",
    "function": "outcome", "stage": "process", "operation": "step",
    "question": "decision", "compartment": "organelle", "membrane": "organelle",
}

RELATION_POLICY = {
    "activation": {
        "glyph": "arrow", "marker": "arrow", "dash": None, "directed": True,
        "label": "+", "meaning": "source promotes or increases the target",
    },
    "inhibition": {
        "glyph": "tbar", "marker": "tbar", "dash": None, "directed": True,
        "label": "\u2212", "meaning": "source suppresses or decreases the target",
    },
    "binding": {
        "glyph": "diamond", "marker": "diamond", "dash": None, "directed": True,
        "label": "binds", "meaning": "physical association / complex formation; no causal claim",
    },
    "catalysis": {
        "glyph": "open_arrow", "marker": "openarrow", "dash": None, "directed": True,
        "label": "catalyses", "meaning": "enzymatic conversion of source into target",
    },
    "transformation": {
        "glyph": "arrow", "marker": "arrow", "dash": None, "directed": True,
        "label": "\u2192", "meaning": "source is converted into target",
    },
    "transport": {
        "glyph": "open_arrow", "marker": "openarrow", "dash": None, "directed": True,
        "label": "transports", "meaning": "movement between compartments",
    },
    "modification": {
        "glyph": "open_arrow", "marker": "openarrow", "dash": None, "directed": True,
        "label": "modifies", "meaning": "post-translational or chemical modification",
    },
    "containment": {
        "glyph": "nest", "marker": None, "dash": None, "directed": True,
        "label": "contains", "meaning": "spatial or logical containment (drawn as nesting)",
    },
    "sequence": {
        "glyph": "numbered", "marker": "arrow", "dash": "5 4", "directed": True,
        "label": "then", "meaning": "temporal or procedural order",
    },
    "association": {
        "glyph": "plain", "marker": None, "dash": "6 4", "directed": False,
        "label": "associated", "meaning": "correlation or co-occurrence; no direction claimed",
    },
    "feedback": {
        "glyph": "curved", "marker": "arrow", "dash": "6 3", "directed": True,
        "label": "feedback", "meaning": "regulatory loop returning to an upstream component",
    },
    "uncertain": {
        "glyph": "dashed", "marker": "question", "dash": "2 3", "directed": True,
        "label": "?", "meaning": "proposed or disputed link, not established",
    },
}

RELATION_ALIASES = {
    "promotes": "activation", "promote": "activation", "activates": "activation",
    "activate": "activation", "upregulates": "activation", "induces": "activation",
    "enhances": "activation", "stimulates": "activation", "positive": "activation",
    "inhibits": "inhibition", "inhibit": "inhibition", "suppresses": "inhibition",
    "represses": "inhibition", "downregulates": "inhibition", "blocks": "inhibition",
    "negative": "inhibition", "phosphorylates": "modification", "ubiquitinates": "modification",
    "cleaves": "modification", "methylates": "modification", "acetylates": "modification",
    "binds": "binding", "binding": "binding", "interacts": "binding", "forms complex with": "binding",
    "converts": "transformation", "produces": "transformation", "metabolises": "transformation",
    "metabolizes": "transformation", "catalyzes": "catalysis", "catalyses": "catalysis",
    "transports": "transport", "translocates": "transport", "imports": "transport", "exports": "transport",
    "contains": "containment", "part of": "containment", "belongs to": "containment",
    "then": "sequence", "followed by": "sequence", "next": "sequence",
    "associated with": "association", "correlates with": "association", "related to": "association",
    "feedback": "feedback", "loops back": "feedback", "unknown": "uncertain", "putative": "uncertain",
}

CONFIDENCE = {"supported", "inferred", "unsupported", "conflict", "unknown"}

EXPORT_PROFILES = {
    "default": {
        "width_mm": 180.0, "dpi": 600, "formats": ["svg", "png", "pdf"],
        "font_family": "sans", "base_font_px": 11.0, "min_font_px": 8.0,
        "background": "#FFFFFF", "line_width": 1.15, "preset_note": "project default, not a journal specification",
    },
    "single_column": {
        "width_mm": 85.0, "dpi": 600, "formats": ["svg", "png", "pdf"],
        "font_family": "sans", "base_font_px": 8.6, "min_font_px": 6.6,
        "background": "#FFFFFF", "line_width": 0.9, "preset_note": "85 mm single column, project default",
    },
    "double_column": {
        "width_mm": 180.0, "dpi": 600, "formats": ["svg", "png", "pdf"],
        "font_family": "sans", "base_font_px": 10.4, "min_font_px": 7.4,
        "background": "#FFFFFF", "line_width": 1.05, "preset_note": "180 mm double column, project default",
    },
    "slide": {
        "width_mm": 254.0, "dpi": 300, "formats": ["svg", "png", "pdf"],
        "font_family": "sans", "base_font_px": 16.0, "min_font_px": 11.0,
        "background": "#FFFFFF", "line_width": 1.6, "preset_note": "16:9 slide width, project default",
    },
    "canvas_1200": {
        "width_px": 1200, "dpi": 300, "formats": ["svg", "png", "pdf"],
        "font_family": "sans", "base_font_px": 12.0, "min_font_px": 8.0,
        "background": "#FFFFFF", "line_width": 1.3, "preset_note": "screen canvas, project default",
    },
}

RELATION_TYPES = set(RELATION_POLICY)

# --------------------------------------------------------------------------- #
# Normalisation helpers
# --------------------------------------------------------------------------- #

_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*$")


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [x for x in v if x is not None]
    return [v]


def _norm_category(raw):
    c = (raw or "").strip().lower().replace("_", " ")
    c = CATEGORY_ALIASES.get(c, c)
    c = c.replace(" ", "_")
    return c if c in CATEGORY_STYLE else "process"


def _norm_relation_type(raw):
    t = (raw or "").strip().lower()
    t = RELATION_ALIASES.get(t, t)
    return t


def _unique_id(base, taken):
    base = base or "item"
    if base not in taken:
        taken.add(base)
        return base
    i = 2
    while "%s_%d" % (base, i) in taken:
        i += 1
    nid = "%s_%d" % (base, i)
    taken.add(nid)
    return nid


def load_styles(resources_dir=None):
    """Merge resources/styles.json over the built-in defaults."""
    styles = {"palette": dict(PALETTE), "categories": {}, "relation_policy": copy.deepcopy(RELATION_POLICY),
              "export_profiles": copy.deepcopy(EXPORT_PROFILES)}
    for k, v in CATEGORY_STYLE.items():
        styles["categories"][k] = {"shape": v[0], "fill": v[1], "stroke": v[2]}
    if resources_dir:
        p = Path(resources_dir) / "styles.json"
        if p.exists():
            try:
                override = util.read_json(p)
                if isinstance(override.get("palette"), dict):
                    styles["palette"].update(override["palette"])
                for cat, cfg in (override.get("categories") or {}).items():
                    styles["categories"].setdefault(cat, {}).update(cfg)
                for rel, cfg in (override.get("relation_policy") or {}).items():
                    styles["relation_policy"].setdefault(rel, {}).update(cfg)
                for prof, cfg in (override.get("export_profiles") or {}).items():
                    styles["export_profiles"].setdefault(prof, {}).update(cfg)
            except Exception:
                pass
    return styles


def load_profiles(resources_dir=None):
    return load_styles(resources_dir)["export_profiles"]


# --------------------------------------------------------------------------- #
# Evidence token resolution
# --------------------------------------------------------------------------- #


def resolve_evidence_token(token, ev_index):
    """Accept 'EVD-0007' or a verbatim quote; return (id, status, detail)."""
    if isinstance(token, dict):
        token = token.get("id") or token.get("quote") or ""
    token = str(token).strip()
    if not token:
        return None, "empty", "empty evidence token"
    m = re.match(r"^EVD[-_ ]?(\d{1,4})$", token, re.I)
    if m:
        evid = "EVD-%04d" % int(m.group(1))
        if ev_index.resolve(evid):
            return evid, "ok", "id resolved"
        return evid, "missing", "evidence id not present in digest"
    if ev_index:
        # quote lookup
        norm = util.norm_for_match(token)
        if len(norm) >= 8:
            for e in ev_index.digest.get("evidence", []):
                if util.norm_for_match(e.get("quote", "")) == norm:
                    return e["id"], "resolved_by_quote", "quote matched evidence %s" % e["id"]
            for e in ev_index.digest.get("evidence", []):
                q = util.norm_for_match(e.get("quote", ""))
                if norm in q and len(norm) >= 12:
                    return e["id"], "resolved_by_quote", "quote is a span of evidence %s" % e["id"]
    return token, "unresolved", "not an evidence id and no verbatim match in materials"


# --------------------------------------------------------------------------- #
# Dataset loading
# --------------------------------------------------------------------------- #


def _to_number(cell):
    if cell is None:
        return None
    s = str(cell).strip().replace("\u2212", "-")
    if not s or s.lower() in {"na", "n/a", "nan", "nd", "-", "—"}:
        return None
    s2 = s.replace(",", "")
    try:
        return float(s2)
    except ValueError:
        return None


def load_dataset(spec, input_dir, ds_index=1):
    """Load a tabular dataset from a CSV/TSV path and describe its series."""
    path = spec.get("path") or spec.get("file")
    # error bars may be given per value column ({"A": "SD_A"}) or as one shared
    # column name; the short form used to be dropped without any message.
    error_bars = dict(spec.get("error_bars") or {})
    shared = spec.get("error_column")
    if shared and not error_bars:
        for col in _as_list(spec.get("value_columns")):
            error_bars[col] = shared
    rec = {
        "id": spec.get("id") or "D%d" % ds_index,
        "spec": spec,
        "chart": spec.get("chart", "bar"),
        "title": spec.get("title", ""),
        "y_label": spec.get("y_label", ""),
        "path": path,
        "columns": [], "header": [], "rows": [], "units": {},
        "categories": [], "series": [], "values": {},
        "error": None, "warnings": [],
        "evidence": _as_list(spec.get("evidence")),
        "source_sha256": None,
        "show_values": spec.get("show_values", True),
        "error_bars": error_bars,
        "zero_baseline": spec.get("zero_baseline", True),
    }
    if not path:
        rec["error"] = "dataset has no path"
        return rec
    chart = str(spec.get("chart") or "bar").strip().lower()
    if chart not in ("bar", "line", "scatter"):
        # never silently substitute a bar chart for a chart type we cannot draw
        rec["unsupported_chart"] = chart
        rec["error"] = "chart type '%s' is not supported (bar, line, scatter)" % chart
        return rec
    rec["chart"] = chart
    p, ok = materials.path_within(input_dir, path)
    if not ok:
        # never read a dataset outside the authorised input directory (traversal, absolute escape, symlink)
        rec["error"] = "dataset path is outside the input directory: %s" % path
        rec["rejected_path"] = True
        return rec
    if not p.exists():
        # tolerate specs that repeat the input folder or give the bare file name
        name = Path(path).name
        cand, ok2 = materials.path_within(input_dir, name)
        if ok2 and cand.exists():
            p = cand
    if not p.exists():
        rec["error"] = "dataset file not found: %s" % path
        return rec
    if p.is_symlink():
        rec["error"] = "dataset path is a symbolic link: %s" % path
        rec["rejected_path"] = True
        return rec
    rec["resolved_path"] = str(p)
    rec["source_sha256"] = util.sha256_file(p)
    table = materials.read_csv_table(p)
    if table.get("error"):
        rec["error"] = table["error"]
        return rec
    header, rows = table["header"], table["rows"]
    rec["header"] = header
    cat_col = spec.get("category_column")
    if cat_col not in header:
        cat_col = header[0] if header else None
    if not cat_col:
        rec["error"] = "no columns in dataset"
        return rec
    value_cols = _as_list(spec.get("value_columns"))
    requested = [c for c in value_cols if c not in header]
    if requested:
        # silently plotting the remaining columns would hide a specification error
        rec["missing_columns"] = requested
        rec["error"] = "value column(s) not in the CSV header: %s; header is %s" % (", ".join(requested), header)
        return rec
    if not value_cols:
        value_cols = []
        for ci, h in enumerate(header):
            if ci == header.index(cat_col):
                continue
            if rows and sum(1 for r in rows if ci < len(r) and _to_number(r[ci]) is not None) >= max(1, len(rows) // 2):
                value_cols.append(h)
    value_cols = [c for c in value_cols if c in header]
    if not value_cols:
        rec["error"] = "no numeric value columns (checked %s)" % (header,)
        return rec
    rec["category_column"] = cat_col
    rec["value_columns"] = value_cols
    for c in header:
        base, unit = materials.split_header_unit(c)
        if unit and c in value_cols:
            rec["units"][c] = unit
    if spec.get("units"):
        rec["units"].update({k: str(v) for k, v in spec["units"].items()})
    cats, seen, dup = [], set(), []
    data = {c: [] for c in value_cols}
    errs = {c: [] for c in value_cols}
    for ri, row in enumerate(rows, 1):
        cat = row[header.index(cat_col)].strip() if header.index(cat_col) < len(row) else ""
        if not cat:
            rec["warnings"].append("row %d has empty category; skipped" % ri)
            continue
        if cat in seen:
            dup.append(cat)
        seen.add(cat)
        cats.append(cat)
        for c in value_cols:
            idx = header.index(c)
            val = _to_number(row[idx]) if idx < len(row) else None
            data[c].append(val)
            eb = rec["error_bars"].get(c)
            if eb and eb in header:
                errs[c].append(_to_number(row[header.index(eb)]))
    if dup:
        rec["warnings"].append("duplicate categories: %s" % ", ".join(sorted(set(dup))))
    rec["categories"] = cats
    rec["rows"] = [dict(zip(header, r)) for r in rows]
    rec["values"] = data
    if any(v is None for c in value_cols for v in data[c]):
        rec["warnings"].append("missing values present; drawn as gaps, never imputed")
    series = []
    for i, c in enumerate(value_cols):
        base, unit = materials.split_header_unit(c)
        series.append({
            "key": c, "label": base or c,
            "unit": rec["units"].get(c, ""),
            "color": spec.get("colors", {}).get(c) or ["blue", "orange", "green", "purple", "red", "sky", "brown"][i % 7],
            "errors": errs[c] if any(e is not None for e in errs[c]) else None,
        })
    rec["series"] = series
    rec["y_unit"] = spec.get("y_unit") or (series[0]["unit"] if series else "")
    rec["category_column_label"] = materials.split_header_unit(cat_col)[0]
    return rec


# --------------------------------------------------------------------------- #
# Spec -> IR
# --------------------------------------------------------------------------- #


def build_ir(spec, digest=None, input_dir=".", resources_dir=None, case_id=None, options=None):
    """Normalise an authoring spec into the IR.  Returns (ir, findings)."""
    options = options or {}
    styles = load_styles(resources_dir)
    findings = []
    ev_index = materials.EvidenceIndex(digest, input_dir) if digest else None
    ir = {
        "ir_version": IR_VERSION,
        "case_id": case_id,
        "title": (spec.get("title") or "").strip(),
        "subtitle": (spec.get("subtitle") or "").strip(),
        "task_type": spec.get("task_type") or "generate",
        "summary": (spec.get("summary") or "").strip(),
        "entities": [], "relations": [], "groups": [], "panels": [],
        "datasets": [], "legends": [], "layout": {}, "export_profile": {},
        "edit_operations": _as_list(spec.get("edit_operations")),
        "uncertainties": [],
        "provenance": {"materials": (digest or {}).get("materials", []),
                       "digest_hash": util.sha256_text(util.json.dumps(digest, sort_keys=True, ensure_ascii=False)) if digest else None},
        "meta": {"generator": "scidiagram", "built_at": util.now_iso()},
    }

    if not ir["title"]:
        findings.append(_f("IR018", "P1", "Diagram title is empty; a title/panel caption is required for reviewer orientation."))

    # ---- panels & groups ------------------------------------------------- #
    panel_ids = set()
    for i, p in enumerate(_as_list(spec.get("panels")), 1):
        if isinstance(p, str):
            p = {"id": p, "title": ""}
        pid = str(p.get("id") or "P%d" % i)
        panel_ids.add(pid)
        ir["panels"].append({"id": pid, "title": p.get("title", ""), "note": p.get("note", ""),
                             "evidence": _as_list(p.get("evidence"))})
    group_ids = set()
    for i, g in enumerate(_as_list(spec.get("groups")), 1):
        if isinstance(g, str):
            g = {"id": g, "label": g}
        gid = str(g.get("id") or "G%d" % i)
        group_ids.add(gid)
        ir["groups"].append({
            "id": gid, "label": g.get("label", gid), "type": g.get("type", "compartment"),
            "panel": g.get("panel"), "members": [], "evidence": _as_list(g.get("evidence")),
            "note": g.get("note", ""), "style": g.get("style", {}),
        })

    # ---- entities -------------------------------------------------------- #
    taken = set()
    by_label = {}
    for i, e in enumerate(_as_list(spec.get("entities")), 1):
        if isinstance(e, str):
            e = {"label": e, "id": None}
        label = str(e.get("label") or e.get("name") or "").strip()
        raw_id = str(e.get("id") or util.safe_id(label, prefix="e"))
        eid = _unique_id(raw_id, taken)
        if eid != raw_id:
            findings.append(_f("IR001", "P2", "Entity id '%s' duplicated; renamed to '%s'." % (raw_id, eid), [raw_id]))
        cat_raw = e.get("category") or ""
        cat = _norm_category(cat_raw)
        if cat_raw and cat_raw.strip().lower().replace("_", " ") not in CATEGORY_STYLE and \
                cat_raw.strip().lower().replace("_", " ") not in CATEGORY_ALIASES:
            findings.append(_f("IR020", "P2", "Unknown category '%s' on '%s'; drawn as generic process box." % (cat_raw, label), [eid]))
        ev_tokens = _as_list(e.get("evidence"))
        ev_ids, ev_status = [], []
        for tok in ev_tokens:
            if ev_index is None:
                ev_ids.append(str(tok))
                continue
            rid, status, detail = resolve_evidence_token(tok, ev_index)
            if rid:
                ev_ids.append(rid)
            ev_status.append((tok, rid, status, detail))
            if status not in ("ok", "resolved_by_quote"):
                findings.append(_f("IR005", "P0", "Evidence '%s' for entity '%s' cannot be resolved: %s" % (tok, label, detail), [eid]))
        conf = (e.get("confidence") or ("supported" if ev_ids else "unsupported")).lower()
        if conf not in CONFIDENCE:
            findings.append(_f("IR009", "P1", "Unknown confidence '%s' on '%s'; treated as 'inferred'." % (conf, label), [eid]))
            conf = "inferred"
        panel = e.get("panel")
        if panel and panel_ids and panel not in panel_ids:
            findings.append(_f("IR021", "P1", "Entity '%s' references undeclared panel '%s'." % (eid, panel), [eid]))
            if panel not in panel_ids:
                panel_ids.add(panel)
                ir["panels"].append({"id": panel, "title": "", "note": "", "evidence": []})
        grp = e.get("group")
        if grp:
            if grp not in group_ids:
                group_ids.add(grp)
                ir["groups"].append({"id": grp, "label": grp, "type": "compartment", "panel": panel,
                                     "members": [], "evidence": [], "note": "", "style": {}})
                findings.append(_f("IR022", "P2", "Group '%s' auto-created for entity '%s'; no label/evidence supplied." % (grp, eid), [eid]))
            for g in ir["groups"]:
                if g["id"] == grp:
                    g["members"].append(eid)
        style = styles["categories"].get(cat, styles["categories"]["process"])
        ent = {
            "id": eid, "label": label, "category": cat,
            "shape": e.get("shape") or style["shape"],
            "fill": e.get("fill") or styles["palette"].get(style["fill"], style["fill"]),
            "stroke": e.get("stroke") or styles["palette"].get(style["stroke"], style["stroke"]),
            "panel": panel, "group": grp,
            "note": str(e.get("note") or "").strip(),
            "aliases": [str(a).strip() for a in (e.get("aliases") or []) if str(a).strip()],
            "value": e.get("value"), "unit": (e.get("unit") or "").strip(),
            "attributes": e.get("attributes") or {},
            "evidence": ev_ids, "evidence_raw": ev_tokens,
            "confidence": conf,
            "role": e.get("role", "node"),
            "size_hint": e.get("size_hint"),
            "style": e.get("style") or {},
        }
        ir["entities"].append(ent)
        by_label[label.lower()] = eid

    # ---- relations ------------------------------------------------------- #
    rtaken = set()
    for i, r in enumerate(_as_list(spec.get("relations")), 1):
        if isinstance(r, (list, tuple)) and len(r) >= 3:
            r = {"source": r[0], "type": r[1], "target": r[2]}
        src = str(r.get("source") or r.get("from") or "")
        tgt = str(r.get("target") or r.get("to") or "")
        # allow labels as endpoints
        src = by_label.get(src.lower(), src)
        tgt = by_label.get(tgt.lower(), tgt)
        rtype = _norm_relation_type(r.get("type"))
        rid = str(r.get("id") or "R%d" % i)
        rid = _unique_id(rid, rtaken)
        ev_ids = []
        for tok in _as_list(r.get("evidence")):
            if ev_index is None:
                ev_ids.append(str(tok))
                continue
            eid_, status, detail = resolve_evidence_token(tok, ev_index)
            if eid_:
                ev_ids.append(eid_)
            if status not in ("ok", "resolved_by_quote"):
                findings.append(_f("IR005", "P0", "Evidence '%s' for relation %s->%s cannot be resolved: %s"
                                   % (tok, src, tgt, detail), [rid]))
        if rtype not in RELATION_POLICY:
            findings.append(_f("IR003", "P0", "Unknown relation type '%s' on %s->%s; no defensible glyph exists." % (rtype, src, tgt), [rid]))
        conf = (r.get("confidence") or ("supported" if ev_ids else "unsupported")).lower()
        if conf not in CONFIDENCE:
            conf = "inferred"
        rel = {
            "id": rid, "source": src, "target": tgt, "type": rtype,
            "label": str(r.get("label") or "").strip(),
            "evidence": ev_ids, "evidence_raw": _as_list(r.get("evidence")),
            "confidence": conf,
            "directed": r.get("directed", RELATION_POLICY.get(rtype, {}).get("directed", True)),
            "style": r.get("style") or {},
            "order": r.get("order"),
        }
        ir["relations"].append(rel)

    # ---- datasets -------------------------------------------------------- #
    for i, d in enumerate(_as_list(spec.get("data")), 1):
        ds = load_dataset(d, input_dir, ds_index=i)
        ir["datasets"].append(ds)
        if ds.get("error"):
            findings.append(_f("IR030", "P0", "Dataset %s could not be loaded: %s" % (ds.get("id"), ds["error"]), [ds.get("id")]))

    # ---- legends --------------------------------------------------------- #
    used_rel = []
    for r in ir["relations"]:
        if r["type"] not in used_rel:
            used_rel.append(r["type"])
    legend_spec = spec.get("legend") or {}
    items = []
    if legend_spec.get("relations", True):
        for t in used_rel:
            pol = RELATION_POLICY.get(t)
            if not pol:
                continue
            items.append({"kind": "relation", "key": t, "label": t.replace("_", " "),
                          "marker": pol.get("marker"), "dash": pol.get("dash"), "glyph": pol.get("glyph")})
    if legend_spec.get("categories", True):
        seen_cats = []
        for e in ir["entities"]:
            if e["category"] not in seen_cats and e["shape"] != "none":
                seen_cats.append(e["category"])
        for c in seen_cats:
            st = styles["categories"].get(c, {})
            items.append({"kind": "category", "key": c, "label": c.replace("_", " "),
                          "shape": st.get("shape"), "fill": e_fill(ir, c),
                          "stroke": e_stroke(ir, c)})
    for ds in ir["datasets"]:
        if ds.get("series"):
            for s in ds["series"]:
                items.append({"kind": "series", "key": s["key"], "label": s["label"] + (" (%s)" % s["unit"] if s["unit"] else ""),
                              "fill": styles["palette"].get(s["color"], s["color"]), "shape": "swatch"})
    ir["legends"] = [{"id": "L1", "title": legend_spec.get("title", "Legend"),
                      "position": legend_spec.get("position", "auto"),
                      "items": items, "show": legend_spec.get("show", True)}]
    if not items:
        findings.append(_f("IR023", "P1", "No legend could be derived: no relations and no categories/series."))

    # ---- layout & export ------------------------------------------------- #
    layout = spec.get("layout") or {}
    ir["layout"] = {
        "mode": layout.get("mode") or ("chart" if ir["datasets"] and not ir["entities"] else "layered"),
        "direction": layout.get("direction") or "LR",
        "spacing": layout.get("spacing") or {},
        "panels": layout.get("panels") or [],
        "constraints": layout.get("constraints") or [],
        "columns": layout.get("columns"),
    }
    # cross-panel relations cannot be drawn faithfully by independent panels:
    # fall back to one layered canvas and say so.
    ent_panel = {e["id"]: e.get("panel") for e in ir["entities"]}
    cross = [r["id"] for r in ir["relations"]
             if ent_panel.get(r["source"]) and ent_panel.get(r["target"])
             and ent_panel[r["source"]] != ent_panel[r["target"]]]
    if cross and ir["layout"]["mode"] == "panels":
        findings.append(_f("IR034", "P1",
                           "Relations cross panel boundaries (%s); panels were merged into one canvas so the "
                           "connections are not lost." % ", ".join(cross), cross))
        ir["layout"]["mode"] = "layered"
        ir["meta"]["panel_fallback"] = cross

    prof_name = (spec.get("export") or {}).get("preset") or "default"
    base = copy.deepcopy(styles["export_profiles"].get(prof_name) or EXPORT_PROFILES["default"])
    base.update({k: v for k, v in (spec.get("export") or {}).items() if k != "preset"})
    base["preset"] = prof_name
    ir["export_profile"] = base

    # ---- uncertainties --------------------------------------------------- #
    for i, u in enumerate(_as_list(spec.get("uncertainties")), 1):
        if isinstance(u, str):
            u = {"statement": u}
        ir["uncertainties"].append({
            "id": u.get("id") or "U%d" % i,
            "statement": u.get("statement", ""),
            "kind": u.get("kind", "ambiguous"),
            "affects": _as_list(u.get("affects")),
            "evidence": _as_list(u.get("evidence")),
        })
    auto = auto_uncertainties(ir)
    existing = {(u["statement"], tuple(u["affects"])) for u in ir["uncertainties"]}
    for u in auto:
        if (u["statement"], tuple(u["affects"])) not in existing:
            u["id"] = "U%d" % (len(ir["uncertainties"]) + 1)
            ir["uncertainties"].append(u)

    ir["meta"]["spec_hash"] = util.sha256_text(util.json.dumps(spec, sort_keys=True, ensure_ascii=False))
    ir["meta"]["stats"] = ir_stats(ir)
    return ir, findings


def e_fill(ir, cat):
    for e in ir["entities"]:
        if e["category"] == cat:
            return e["fill"]
    return PALETTE["grey"]


def e_stroke(ir, cat):
    for e in ir["entities"]:
        if e["category"] == cat:
            return e["stroke"]
    return PALETTE["grey"]


def auto_uncertainties(ir):
    out = []
    by_id = {e["id"]: e for e in ir["entities"]}
    for e in ir["entities"]:
        if e["confidence"] == "unsupported":
            out.append({"statement": "No source found for entity '%s'; it is drawn as an unverified element." % e["label"],
                        "kind": "missing_source", "affects": [e["id"]], "evidence": []})
        elif e["confidence"] == "inferred":
            out.append({"statement": "Entity '%s' is inferred rather than stated verbatim in the sources." % e["label"],
                        "kind": "inference", "affects": [e["id"]], "evidence": e["evidence"]})
        elif e["confidence"] == "conflict":
            out.append({"statement": "Sources conflict about entity '%s'; both readings are recorded." % e["label"],
                        "kind": "conflict", "affects": [e["id"]], "evidence": e["evidence"]})
        elif e["confidence"] == "unknown":
            out.append({"statement": "Whether '%s' participates is unknown from the materials." % e["label"],
                        "kind": "unknown", "affects": [e["id"]], "evidence": e["evidence"]})
    for r in ir["relations"]:
        if r["confidence"] in ("unsupported", "conflict", "unknown"):
            s = by_id.get(r["source"], {}).get("label", r["source"])
            t = by_id.get(r["target"], {}).get("label", r["target"])
            out.append({"statement": "Relation %s between '%s' and '%s' is %s in the sources."
                                    % (r["type"], s, t, r["confidence"]),
                        "kind": r["confidence"], "affects": [r["id"]], "evidence": r["evidence"]})
    return out


def ir_stats(ir):
    n_ev = sum(len(e["evidence"]) for e in ir["entities"]) + sum(len(r["evidence"]) for r in ir["relations"])
    supported = sum(1 for e in ir["entities"] if e["confidence"] == "supported") + \
        sum(1 for r in ir["relations"] if r["confidence"] == "supported")
    total = len(ir["entities"]) + len(ir["relations"])
    return {
        "entities": len(ir["entities"]),
        "relations": len(ir["relations"]),
        "groups": len(ir["groups"]),
        "panels": len(ir["panels"]),
        "datasets": len(ir["datasets"]),
        "evidence_citations": n_ev,
        "supported_share": round(supported / total, 3) if total else 0.0,
        "relation_types": sorted({r["type"] for r in ir["relations"]}),
    }


def _f(code, severity, message, refs=None):
    return {"code": code, "severity": severity, "message": message, "refs": refs or [], "source": "ir"}


# --------------------------------------------------------------------------- #
# Compact projection used by the SVG metadata and result.json
# --------------------------------------------------------------------------- #


def ir_for_embedding(ir):
    """A small projection embedded in SVG <metadata> for downstream editing."""
    return {
        "ir_version": ir["ir_version"],
        "case_id": ir.get("case_id"),
        "title": ir.get("title"),
        "entities": [{"id": e["id"], "label": e["label"], "category": e["category"],
                      "shape": e["shape"], "evidence": e["evidence"]} for e in ir["entities"]],
        "relations": [{"id": r["id"], "source": r["source"], "target": r["target"],
                       "type": r["type"], "evidence": r["evidence"]} for r in ir["relations"]],
        "groups": [{"id": g["id"], "label": g["label"], "members": g["members"]} for g in ir["groups"]],
        "uncertainties": ir.get("uncertainties", []),
    }
