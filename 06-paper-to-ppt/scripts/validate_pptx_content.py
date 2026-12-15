"""Reverse-check the actual PPTX against the evidence and claim bindings.

Reads the final package (slide text, native tables, cached chart values,
speaker notes) and verifies that:
  * every number+unit shown on a slide exists in cited evidence with that unit;
  * every value bound by a claim appears on the slide(s) the claim is mapped to;
  * cached numeric chart values exist among the evidence values;
  * the note parts referenced by slides exist and notes are non-empty.
This catches a deck whose claims.json is fine but whose PPTX was edited to a
wrong number or a wrong experimental group.
"""

import argparse
import json
import os
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

from validate_evidence import NUM_RE, norm_unit, BARE_NUM_RE

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def slide_parts(z):
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
    relmap = {r.get("Id"): r.get("Target") for r in rels}
    out = []
    lst = pres.find("{%s}sldIdLst" % NS_P)
    for sld in (lst if lst is not None else []):
        rid = sld.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
        t = relmap.get(rid)
        if t:
            out.append(os.path.normpath(os.path.join("ppt", t)).replace("\\", "/"))
    return out


def extract(z, part):
    root = ET.fromstring(z.read(part))
    texts, charts = [], []
    for t in root.iter("{%s}t" % NS_A):
        if t.text:
            texts.append(t.text)
    for v in root.iter("{%s}v" % NS_C):
        if v.text:
            charts.append(v.text)
    return " ".join(texts), charts


def extract_tables(z, part):
    """Real native table rows/cells from a slide part."""
    root = ET.fromstring(z.read(part))
    tables = []
    for gf in root.iter("{%s}graphicFrame" % NS_P):
        tbl = gf.find(".//{%s}tbl" % NS_A)
        if tbl is None:
            continue
        rows = []
        for tr in tbl.findall("{%s}tr" % NS_A):
            cells = []
            for tc in tr.findall("{%s}tc" % NS_A):
                cells.append(" ".join((t.text or "").strip() for t in tc.iter("{%s}t" % NS_A)).strip())
            rows.append(cells)
        tables.append(rows)
    return tables


def norm_cell(s):
    return " ".join(str(s or "").replace("\u00a0", " ").split()).lower()


def chart_parts_for(z, slide_part):
    """Resolve real chart parts through the slide relationship file."""
    rels = "ppt/slides/_rels/%s.rels" % os.path.basename(slide_part)
    out = []
    if rels not in z.namelist():
        return out
    for rel in ET.fromstring(z.read(rels)):
        typ = rel.get("Type") or ""
        if typ.endswith("/chart"):
            tgt = rel.get("Target") or ""
            p = os.path.normpath(os.path.join("ppt/slides", tgt)).replace("\\", "/")
            if p in z.namelist():
                out.append(p)
    return out


def read_chart(z, part):
    root = ET.fromstring(z.read(part))
    series = []
    for ser in root.iter("{%s}ser" % NS_C):
        name = None
        tx = ser.find("{%s}tx" % NS_C)
        if tx is not None:
            v = tx.find(".//{%s}v" % NS_C)
            if v is not None and v.text:
                name = v.text
        cats = []
        cat = ser.find("{%s}cat" % NS_C)
        if cat is not None:
            for pt in cat.iter("{%s}pt" % NS_C):
                v = pt.find("{%s}v" % NS_C)
                cats.append(v.text if v is not None and v.text is not None else "")
        vals = []
        val = ser.find("{%s}val" % NS_C)
        if val is not None:
            for pt in val.iter("{%s}pt" % NS_C):
                v = pt.find("{%s}v" % NS_C)
                vals.append(v.text if v is not None and v.text is not None else "")
        series.append({"name": name, "categories": cats, "values": vals})
    return series


def norm_num(s):
    try:
        return round(float(str(s).replace(",", "")), 4)
    except (TypeError, ValueError):
        return str(s).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--claims", required=True)
    ap.add_argument("--evidence", action="append", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    claims_doc = json.load(open(args.claims, encoding="utf-8"))
    claims = claims_doc.get("claims", []) if isinstance(claims_doc, dict) else claims_doc
    evidence = []
    for p in args.evidence:
        evidence.extend(json.load(open(p, encoding="utf-8"))["evidence"])

    ev_nums = set()
    ev_values = set()
    by_id = {}
    for e in evidence:
        by_id[e["evidence_id"]] = e
    for e in evidence:
        for n, u in NUM_RE.findall(e.get("source_excerpt", "")):
            ev_nums.add((n.replace(",", ""), norm_unit(u)))
        for v in e.get("values", []) or []:
            ev_values.add(str(v.get("value", "")).replace(",", ""))

    # evidence actually linked to each slide (claims.slides maps claim -> page)
    slide_links = {}
    for c in claims:
        for s in c.get("slides", []) or []:
            try:
                si = int(s)
            except (TypeError, ValueError):
                continue
            ids = slide_links.setdefault(si, [])
            for eid in c.get("evidence_ids", []) or []:
                if eid in by_id and eid not in ids:
                    ids.append(eid)
            for b in c.get("bindings") or []:
                eid = b.get("evidence_id")
                if eid in by_id and eid not in ids:
                    ids.append(eid)
            for col in c.get("table_columns") or []:
                for eid in col.get("evidence_ids") or []:
                    if eid in by_id and eid not in ids:
                        ids.append(eid)

    def linked_nums(slide_no):
        ids = slide_links.get(slide_no)
        if not ids:
            return ev_nums, ev_values, False
        nums, vals = set(), set()
        for eid in ids:
            e = by_id[eid]
            for n, u in NUM_RE.findall(e.get("source_excerpt", "")):
                nums.add((n.replace(",", ""), norm_unit(u)))
            for v in e.get("values", []) or []:
                vals.add(str(v.get("value", "")).replace(",", ""))
        return nums, vals, True

    issues = []
    z = zipfile.ZipFile(args.pptx)
    parts = slide_parts(z)
    slide_text = {}
    slide_tables = {}
    slide_charts = {}
    for i, part in enumerate(parts, 1):
        txt, charts = extract(z, part)
        slide_text[i] = txt
        slide_tables[i] = extract_tables(z, part)
        chart_series = []
        for cp in chart_parts_for(z, part):
            chart_series.extend(read_chart(z, cp))
        slide_charts[i] = chart_series
        nums, vals, linked = linked_nums(i)
        for n, u in NUM_RE.findall(txt):
            if (n.replace(",", ""), norm_unit(u)) not in nums:
                if not linked:
                    issues.append({"level": "P0", "code": "slide_number_without_linked_evidence",
                                   "detail": "slide %d shows %s%s but has no linked evidence" % (i, n, u)})
                else:
                    issues.append({"level": "P0", "code": "pptx_number_not_in_evidence",
                                   "detail": "slide %d shows %s%s not in linked evidence" % (i, n, u)})
        for ser in chart_series:
            for cv in ser.get("values", []):
                vv = str(cv).replace(",", "")
                if vv and vv not in vals:
                    try:
                        in_vals = any(abs(float(vv) - float(v)) < 1e-6 for v in vals if str(v).replace(",", "").replace(".", "", 1).isdigit())
                    except ValueError:
                        in_vals = False
                    if not in_vals and not re.fullmatch(r"\d", vv):
                        issues.append({"level": "P0", "code": "pptx_chart_value_not_in_evidence",
                                       "detail": "slide %d chart value %s not in linked evidence" % (i, cv)})

    by_slide = {}
    for c in claims:
        for s in c.get("slides", []) or []:
            by_slide.setdefault(int(s), []).append(c)
        for b in c.get("bindings") or []:
            val = str(b.get("value", "")).replace(",", "")
            if not val:
                continue
            slides = [int(s) for s in (c.get("slides") or [])]
            hit = any(val in (slide_text.get(s, "").replace(",", "")) for s in slides)
            if slides and not hit:
                issues.append({"level": "P0", "code": "claim_value_missing_in_slide",
                               "detail": "%s value %s not found on slides %s" % (c.get("claim_id"), val, slides)})

    # native table cell attribution: every displayed data cell must equal the
    # reviewed table_rows value at the same row/column key (swaps fail)
    for c in claims:
        rows_spec = c.get("table_rows")
        if not rows_spec:
            continue
        cols = [col.get("name") for col in (c.get("table_columns") or []) if col.get("name")]
        for s in c.get("slides", []) or []:
            try:
                si = int(s)
            except (TypeError, ValueError):
                continue
            tables = slide_tables.get(si) or []
            if not tables:
                issues.append({"level": "P0", "code": "table_missing",
                               "detail": "claim %s expects a native table on slide %d" % (c.get("claim_id"), si)})
                continue
            tbl = tables[0]
            if rows_spec and not cols:
                cols = list(rows_spec[0].keys())
            if len(tbl) < 1:
                issues.append({"level": "P0", "code": "table_shape_mismatch",
                               "detail": "slide %d table is empty" % si})
                continue
            header = [norm_cell(x) for x in tbl[0]]
            if cols and len(header) < len(cols):
                issues.append({"level": "P0", "code": "table_shape_mismatch",
                               "detail": "slide %d has %d columns, reviewed facts need %d" % (si, len(header), len(cols))})
            # column order follows the plan/table_columns declaration; when the
            # header names match exactly this is equivalent, otherwise position
            # is still the only faithful mapping and swaps are caught by cell compare.
            if len(tbl) < len(rows_spec) + 1:
                issues.append({"level": "P0", "code": "table_row_missing",
                               "detail": "slide %d has %d rows, expected %d data rows" % (si, len(tbl) - 1, len(rows_spec))})
            col_idx = []
            for j, cn in enumerate(cols):
                if norm_cell(cn) in header:
                    col_idx.append(header.index(norm_cell(cn)))
                else:
                    col_idx.append(j)
            for r_i, exp in enumerate(rows_spec):
                if r_i + 1 >= len(tbl):
                    break
                actual = tbl[r_i + 1]
                for j, cn in enumerate(cols):
                    if j >= len(col_idx):
                        continue
                    a = actual[col_idx[j]] if col_idx[j] < len(actual) else ""
                    e = exp.get(cn)
                    if norm_cell(a) != norm_cell(e):
                        issues.append({"level": "P0", "code": "table_cell_mismatch",
                                       "detail": "slide %d row %d col %s: slide has %r, reviewed facts say %r" % (
                                           si, r_i + 1, cn, a, e)})
            row_sets_ok = len(tbl) == len(rows_spec) + 1

    # native chart series/category attribution via real chart parts
    for c in claims:
        cs_spec = c.get("chart_series")
        if not cs_spec:
            continue
        for s in c.get("slides", []) or []:
            try:
                si = int(s)
            except (TypeError, ValueError):
                continue
            charts = slide_charts.get(si) or []
            if not charts:
                issues.append({"level": "P0", "code": "chart_missing",
                               "detail": "claim %s expects a native chart on slide %d" % (c.get("claim_id"), si)})
                continue
            for exp_ser in cs_spec:
                match = None
                for ser in charts:
                    if norm_cell(ser.get("name")) == norm_cell(exp_ser.get("name")):
                        match = ser
                        break
                if match is None:
                    issues.append({"level": "P0", "code": "pptx_chart_series_mismatch",
                                   "detail": "slide %d missing series %r (present=%s)" % (
                                       si, exp_ser.get("name"), [x.get("name") for x in charts])})
                    continue
                if [norm_cell(x) for x in match.get("categories", [])] != [norm_cell(x) for x in exp_ser.get("categories", [])]:
                    issues.append({"level": "P0", "code": "pptx_chart_series_mismatch",
                                   "detail": "slide %d series %r categories differ" % (si, exp_ser.get("name"))})
                ev = [norm_num(x) for x in exp_ser.get("values", [])]
                av = [norm_num(x) for x in match.get("values", [])]
                if ev != av:
                    issues.append({"level": "P0", "code": "pptx_chart_series_mismatch",
                                   "detail": "slide %d series %r values differ: slide=%s facts=%s" % (
                                       si, exp_ser.get("name"), av, ev)})

    # note relationship integrity and content
    notes_parts = [n for n in z.namelist() if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)]
    refs = set()
    for i in range(1, len(parts) + 1):
        rp = "ppt/slides/_rels/slide%d.xml.rels" % i
        if rp in z.namelist():
            for rel in ET.fromstring(z.read(rp)):
                if "notesSlide" in (rel.get("Target") or ""):
                    refs.add(os.path.normpath(os.path.join("ppt/slides", rel.get("Target"))).replace("\\", "/"))
    for r in refs:
        if r not in z.namelist():
            issues.append({"level": "P0", "code": "notes_part_missing", "detail": r})
    for n in notes_parts:
        if n not in refs:
            issues.append({"level": "P0", "code": "orphan_notes_part", "detail": n})
    empty_notes = 0
    for r in sorted(refs):
        if r in z.namelist():
            txt, _ = extract(z, r)
            if not txt.strip():
                empty_notes += 1
    if empty_notes:
        issues.append({"level": "P1", "code": "empty_notes", "detail": "%d notes parts without text" % empty_notes})

    p0 = [i for i in issues if i["level"] == "P0"]
    res = {"schema": "paper2deck/pptx-content-validation/v1", "pptx": os.path.abspath(args.pptx),
           "slides": len(parts), "notes_referenced": len(refs),
           "metrics": {"issues": len(issues), "p0": len(p0)},
           "issues": issues, "status": "pass" if not p0 else "fail"}
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(json.dumps({"status": res["status"], "slides": len(parts), "issues": len(issues)}, ensure_ascii=False))
    sys.exit(0 if res["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
