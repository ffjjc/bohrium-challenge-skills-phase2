"""Verify that scientific images embedded in the final PPTX still match the
source figure crops cited on that slide.

Checks only slides that carry figure evidence:
  * each embedded image hash must equal a source figure crop from the evidence;
  * the matched source figure label must be linked to a claim on that slide;
  * if the slide text cites Figure N, the embedded image must be Figure N.

This catches Figure 1/Figure 2 image swaps even when the slide text, claims and
legend all remain unchanged, and catches images inserted from an unrelated
paper. Template logos on slides without figure evidence are ignored.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

from validate_pptx_content import NS_A, NS_P, slide_parts

NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
FIG_RE = re.compile(r"(?:Figure|Fig\.|图)\s*(\d+)", re.I)


def norm_label(s):
    s = str(s or "").strip().lower().replace("fig.", "figure")
    m = re.match(r"(?:figure|fig|图)\s*(\d+)$", s)
    return "figure %s" % m.group(1) if m else s


def sha(b):
    return hashlib.sha256(b).hexdigest()


def slide_images(z, part, names):
    rels = "ppt/slides/_rels/%s.rels" % os.path.basename(part)
    rmap = {}
    if rels in names:
        rmap = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read(rels))}
    root = ET.fromstring(z.read(part))
    out = []
    for pic in root.iter("{%s}pic" % NS_P):
        blip = pic.find(".//{%s}blip" % NS_A)
        rid = blip.get("{%s}embed" % NS_R) if blip is not None else None
        target = rmap.get(rid)
        if not target:
            continue
        full = os.path.normpath(os.path.join("ppt/slides", target)).replace("\\", "/")
        if full in names:
            out.append({"part": full, "sha256": sha(z.read(full))})
    return out


def audit(pptx, claims_doc, evidence):
    claims = claims_doc.get("claims", []) if isinstance(claims_doc, dict) else claims_doc
    by_id = {e.get("evidence_id"): e for e in evidence}
    fig_by_hash = {}
    label_counts = {}
    for e in evidence:
        fig = e if isinstance(e, dict) and str(e.get("figure_or_table_label", "")).lower().startswith(("figure", "fig", "图")) else None
        # figure crops are listed in evidence_index.figures; evidence records only
        # carry the label. The caller passes figures through evidence entries with
        # image paths when available.
        if not fig or not fig.get("image"):
            continue
        p = fig["image"]
        if not os.path.isfile(p):
            continue
        h = sha(open(p, "rb").read())
        lab = norm_label(fig.get("figure_or_table_label") or fig.get("label"))
        fig_by_hash.setdefault(h, set()).add(lab)
        label_counts[lab] = label_counts.get(lab, 0) + 1

    # Fallback: evidence indexes may attach figure list separately; main() flattens
    # them into evidence entries carrying label + image.
    by_slide = {}
    for c in claims:
        for s in c.get("slides", []) or []:
            try:
                by_slide.setdefault(int(s), []).append(c)
            except (TypeError, ValueError):
                pass

    z = zipfile.ZipFile(pptx)
    names = set(z.namelist())
    parts = slide_parts(z)
    issues = []
    metrics = {"slides_scanned": len(parts), "source_figure_hashes": len(fig_by_hash),
               "slides_with_figure_evidence": 0, "embedded_images_scanned": 0,
               "embedded_images_matched": 0}
    for no, part in enumerate(parts, 1):
        cs = by_slide.get(no, [])
        linked_labels = set()
        for c in cs:
            eids = list(c.get("evidence_ids") or [])
            for b in c.get("bindings") or []:
                if b.get("evidence_id"):
                    eids.append(b["evidence_id"])
            for eid in eids:
                e = by_id.get(eid)
                if e and str(e.get("figure_or_table_label", "")).lower().startswith(("figure", "fig", "图")):
                    linked_labels.add(norm_label(e.get("figure_or_table_label")))
        if not linked_labels:
            continue
        metrics["slides_with_figure_evidence"] += 1
        root = ET.fromstring(z.read(part))
        text = " ".join(t.text or "" for t in root.iter("{%s}t" % NS_A))
        shown = {"figure " + m for m in FIG_RE.findall(text)}
        imgs = slide_images(z, part, names)
        matched_all = set()
        for img in imgs:
            metrics["embedded_images_scanned"] += 1
            labels = fig_by_hash.get(img["sha256"])
            if not labels:
                issues.append({"level": "P0", "code": "embedded_image_not_source_figure",
                               "detail": "slide %d image %s matches no source figure crop" % (no, img["part"]),
                               "slide": no})
                continue
            hit = labels & linked_labels
            if not hit:
                issues.append({"level": "P0", "code": "embedded_figure_not_linked",
                               "detail": "slide %d embeds %s but linked evidence names %s" % (no, sorted(labels), sorted(linked_labels)),
                               "slide": no})
                continue
            metrics["embedded_images_matched"] += 1
            matched_all |= hit
        for ref in sorted(shown):
            if ref not in linked_labels:
                issues.append({"level": "P0", "code": "figure_ref_not_in_linked_evidence",
                               "detail": "slide %d cites %s, linked labels are %s" % (no, ref, sorted(linked_labels)),
                               "slide": no})
            elif imgs and ref not in matched_all:
                issues.append({"level": "P0", "code": "figure_ref_image_mismatch",
                               "detail": "slide %d cites %s but embedded image is %s" % (no, ref, sorted(matched_all)),
                               "slide": no})
        if imgs and shown and not (shown <= linked_labels):
            pass

    status = "fail" if any(i["level"] == "P0" for i in issues) else "pass"
    return {"schema": "paper2deck/figure-integrity/v1", "status": status,
            "metrics": metrics, "issues": issues,
            "scope_note": "Only slides with figure-label evidence are audited; source crops are hashed from the evidence index."}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--claims", required=True)
    ap.add_argument("--evidence", action="append", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    claims_doc = json.load(open(args.claims, encoding="utf-8"))
    evidence = []
    for p in args.evidence:
        idx = json.load(open(p, encoding="utf-8"))
        evidence.extend(idx.get("evidence", []))
        figs = idx.get("figures", []) or []
        for f in figs:
            if f.get("image") or f.get("path"):
                evidence.append({"evidence_id": "__fig__" + str(f.get("label")),
                                 "figure_or_table_label": f.get("label"),
                                 "image": f.get("image") or f.get("path")})
    result = audit(args.pptx, claims_doc, evidence)
    json.dump(result, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(json.dumps({"status": result["status"], "metrics": result["metrics"],
                      "issues": result["issues"][:5]}, ensure_ascii=False))
    sys.exit(0 if result["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
