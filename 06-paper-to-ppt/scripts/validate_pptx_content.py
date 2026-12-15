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
    for i, part in enumerate(parts, 1):
        txt, charts = extract(z, part)
        slide_text[i] = txt
        nums, vals, linked = linked_nums(i)
        for n, u in NUM_RE.findall(txt):
            if (n.replace(",", ""), norm_unit(u)) not in nums:
                issues.append({"level": "P0", "code": "pptx_number_not_in_evidence",
                               "detail": "slide %d shows %s%s not in %s evidence" % (
                                   i, n, u, "linked" if linked else "any")})
        for cv in charts:
            if cv.replace(",", "") not in vals and not re.fullmatch(r"\d", cv):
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
