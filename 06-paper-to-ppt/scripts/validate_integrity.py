"""Final-deck integrity audit for evidence-bound academic slides.

This is a post-build check over the real PPTX, not over the plan. It closes
gaps that claim-level and general numeric-content checks leave open:

1. Every number+unit shown on a slide or in a native table cell must be backed
   by a claim mapped to that same slide (claim text, binding, table fact or
   derived metric). A number that merely occurs somewhere in linked evidence
   is not enough.
2. A claim may declare scope_terms (e.g. temperature, atmosphere, sample).
   Each term must remain visible on every slide mapped to that claim; hiding a
   condition in speaker notes does not count.
3. A slide must not add causal or prior-work wording that was absent from all
   claims mapped to it. This prevents a later PPTX edit from turning a reviewed
   association into an unreviewed causal statement.
4. Repeated measurements may declare metric_key and optional condition_key.
   Values for the same metric+unit+condition must agree across slides.

Exit code is 1 when any P0 issue is found. No third-party package is required.
"""

import argparse
import json
import os
import re
import sys
import zipfile

from validate_evidence import CAUSAL, NUM_RE, OTHER, OWN, norm_unit
from validate_pptx_content import extract, extract_tables, slide_parts

FINAL_CAUSAL = tuple(CAUSAL) + ("证明", "证实", "决定", "驱动", "prove", "proves", "demonstrate that", "determines")
FINAL_OTHER = tuple(OTHER) + ("已有报道", "文献报道", "previous work", "prior work")
FINAL_OWN = tuple(OWN) + ("本研究", "本论文", "our study", "the present work")
W = re.compile(r"\s+")


def flat(s):
    return W.sub(" ", str(s or "")).strip()


def low(s):
    return flat(s).lower()


def num_key(value):
    try:
        return round(float(str(value).replace(",", "")), 9)
    except (TypeError, ValueError):
        return str(value).strip()


def raw_pairs(text):
    return {(n.replace(",", ""), norm_unit(u)) for n, u in NUM_RE.findall(str(text or ""))}


def phrases_in(text, phrases):
    t = low(text)
    return [p for p in phrases if p.lower() in t]


def add(issues, level, code, detail, **extra):
    item = {"level": level, "code": code, "detail": detail}
    item.update(extra)
    issues.append(item)


def audit(pptx, claims_doc, evidence):
    claims = claims_doc.get("claims", []) if isinstance(claims_doc, dict) else claims_doc
    ev_by_id = {e.get("evidence_id"): e for e in evidence}
    by_slide = {}
    for c in claims:
        for s in c.get("slides", []) or []:
            try:
                no = int(s)
            except (TypeError, ValueError):
                continue
            by_slide.setdefault(no, []).append(c)

    # slide-level allowed numeric facts come only from claims mapped to it
    allowed = {}
    slide_claim_text = {}
    for no, cs in by_slide.items():
        pairs = set()
        texts = []
        for c in cs:
            texts.append(c.get("text", ""))
            pairs |= raw_pairs(c.get("text", ""))
            for b in c.get("bindings") or []:
                if str(b.get("value", "")).strip() and b.get("unit"):
                    pairs.add((str(b.get("value")).replace(",", ""), norm_unit(b.get("unit"))))
            for r in c.get("table_rows") or []:
                pairs |= raw_pairs(json.dumps(r, ensure_ascii=False))
            for d in c.get("derived") or []:
                if d.get("expected") is not None and d.get("unit"):
                    pairs.add((str(d.get("expected")).replace(",", ""), norm_unit(d.get("unit"))))
                pairs |= raw_pairs(json.dumps(d, ensure_ascii=False))
        allowed[no] = pairs
        slide_claim_text[no] = " ".join(texts)

    issues = []
    z = zipfile.ZipFile(pptx)
    parts = slide_parts(z)
    metrics = {
        "slides_scanned": len(parts),
        "numeric_occurrences_scanned": 0,
        "numeric_occurrences_bound": 0,
        "scope_terms_checked": 0,
        "metric_groups_checked": 0,
    }
    slide_rows = []
    for no, part in enumerate(parts, 1):
        txt, _charts = extract(z, part)
        tables = extract_tables(z, part)
        table_text = " ".join(cell for tbl in tables for row in tbl for cell in row)
        shown = flat(txt + " " + table_text)
        claim_text_here = slide_claim_text.get(no, "")

        slide_issues = []
        mapped = no in by_slide
        # A preserved slide from a starting deck may have no new claim. It is
        # checked for untouched-template compliance elsewhere, not rewritten or
        # judged as newly authored scientific content here.
        seen = set()
        for n, u in (NUM_RE.findall(shown) if mapped else []):
            key = (n.replace(",", ""), norm_unit(u))
            if key in seen:
                continue
            seen.add(key)
            metrics["numeric_occurrences_scanned"] += 1
            if key in allowed.get(no, set()):
                metrics["numeric_occurrences_bound"] += 1
            else:
                add(slide_issues, "P0", "slide_number_without_bound_claim",
                    "slide %d shows %s%s, absent from claims mapped to this slide" % (no, n, u),
                    slide=no, value=n, unit=u)

        # cross-slide wording must come from reviewed claim text, not an edit
        for term in (phrases_in(shown, FINAL_CAUSAL) if mapped else []):
            if term.lower() not in low(claim_text_here):
                add(slide_issues, "P0", "slide_causal_wording_not_reviewed",
                    "slide %d adds causal wording %r absent from mapped claims" % (no, term),
                    slide=no, phrase=term)
        for term in (phrases_in(shown, FINAL_OTHER) if mapped else []):
            if term.lower() not in low(claim_text_here):
                add(slide_issues, "P0", "slide_attribution_not_reviewed",
                    "slide %d adds prior-work wording %r absent from mapped claims" % (no, term),
                    slide=no, phrase=term)

        for c in by_slide.get(no, []):
            for term in c.get("scope_terms") or []:
                if not str(term).strip():
                    continue
                metrics["scope_terms_checked"] += 1
                if low(term) not in low(shown):
                    add(slide_issues, "P0", "scope_condition_missing",
                        "slide %d omits declared condition %r for claim %s" % (no, term, c.get("claim_id")),
                        slide=no, claim_id=c.get("claim_id"), term=term)
        issues.extend(slide_issues)
        slide_rows.append({"slide": no, "mapped_claims": len(by_slide.get(no, [])),
                           "issues": slide_issues})

    # optional cross-slide consistency for explicitly keyed measurements
    groups = {}
    for c in claims:
        for b in c.get("bindings") or []:
            mk = str(b.get("metric_key") or "").strip()
            if not mk or not b.get("unit") or not str(b.get("value", "")).strip():
                continue
            cond = str(b.get("condition_key") or "").strip()
            group = (mk, norm_unit(b.get("unit")), cond)
            groups.setdefault(group, []).append({
                "claim_id": c.get("claim_id"), "value": b.get("value"),
                "slides": [int(s) for s in (c.get("slides") or []) if str(s).isdigit()]})
    for (mk, unit, cond), rows in groups.items():
        metrics["metric_groups_checked"] += 1
        vals = {num_key(r["value"]) for r in rows}
        if len(vals) > 1:
            add(issues, "P0", "cross_slide_metric_conflict",
                "metric %s (%s%s) has conflicting values across claims: %s" % (
                    mk, unit, (", " + cond) if cond else "",
                    ", ".join("%s=%s" % (r["claim_id"], r["value"]) for r in rows)),
                metric_key=mk, unit=unit, condition_key=cond,
                values=[{"claim_id": r["claim_id"], "value": r["value"], "slides": r["slides"]} for r in rows])

    total = metrics["numeric_occurrences_scanned"]
    metrics["numeric_binding_coverage"] = round(metrics["numeric_occurrences_bound"] / max(1, total), 3)
    metrics["p0_issues"] = len([i for i in issues if i["level"] == "P0"])
    status = "fail" if metrics["p0_issues"] else "pass"
    return {
        "schema": "paper2deck/integrity-validation/v1",
        "pptx": os.path.basename(pptx),
        "status": status,
        "metrics": metrics,
        "issues": issues,
        "slides": slide_rows,
        "scope_note": "Checks final slide text and native table cells; charts are covered by validate_pptx_content.py. Semantic truth still depends on claim-level review.",
    }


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
        evidence.extend(json.load(open(p, encoding="utf-8")).get("evidence", []))
    result = audit(args.pptx, claims_doc, evidence)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({"status": result["status"], "metrics": result["metrics"],
                      "issues": [i["code"] for i in result["issues"][:8]]}, ensure_ascii=False))
    sys.exit(0 if result["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
