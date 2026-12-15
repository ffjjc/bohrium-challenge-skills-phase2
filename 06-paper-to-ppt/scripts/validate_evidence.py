"""Check that each slide claim is actually supported by its linked evidence.

Not a proof of scientific truth. It combines:
  * claim-level semantic review verdicts (supported / partial / not_supported /
    unverifiable) recorded with verbatim source quotes, so an existing
    evidence_id alone never implies support;
  * data-mapping bindings: each (value, unit) a claim states must occur in the
    cited evidence next to the anchors that identify the object, group,
    metric and condition, which catches swapped experimental groups whose
    numbers and units all appear somewhere in the paper;
  * arithmetic checks for derived metrics;
  * cross-language handling: a Chinese claim about an English source requires
    an explicit review, never a silently skipped token overlap.
"""

import argparse
import ast
import hashlib
import json
import os
import re
import sys


def review_fingerprint(text, eids, limitations):
    """Bind a review to the exact claim, evidence id set and limitations."""
    h = hashlib.sha256()
    h.update(" ".join(str(text or "").split()).encode("utf-8"))
    h.update(b"\nE:" + ",".join(sorted(str(x) for x in eids or [])).encode("utf-8"))
    h.update(b"\nL:" + " ".join(str(limitations or "").split()).encode("utf-8"))
    return h.hexdigest()

NUM_RE = re.compile(
    r"(?<![\w-])(\d+(?:\.\d+)?)\s*(mmol g-1 h-1|mmol g-1|W/\(m·K\)|W m-1 K-1|W/m·K|W/mK|mAh/cm2|mA/cm2|g/cm3|"
    r"wt%|vol%|GPa|MPa|Pa|atm|mV|V\b|°C|C\b|%|h\b|min\b|s\b|nm|µm|μm|mm|cm|K\b|x\b|M\b)")
BARE_NUM_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?!\d|\.\d)")
FIG_RE = re.compile(r"(?:Figure|Fig\.|图)\s*(\d+)")
UNIT_ALIASES = {"W m-1 K-1": "W/mK", "W/m·K": "W/mK", "C": "°C",
                "W m−1 K−1": "W/mK", "W/(m·K)": "W/mK", "W/(mK)": "W/mK"}
CAUSAL = ("导致", "因为", "引起", "使得", "cause", "causes", "due to", "leads to", "results in")
OTHER = ("文献", "前人", "已有研究", "reported by", "et al", "previously")
OWN = ("本文", "我们", "本工作", "our", "this work", "we ")
STOP = set("的 了 与 和 及 在 是 为 对 中 上 也 不 有 与 其 这 那 一个 我们 本文 the a an of in on for and to with is are was were this that our we".split())
VERDICTS = ("supported", "partial", "not_supported", "unverifiable")


def norm_unit(u):
    u = (u or "").strip()
    return UNIT_ALIASES.get(u, u)


def tokens(s):
    out = set()
    for w in re.split(r"[\s,;:()\[\]/]+", s.lower()):
        w = w.strip("。，、；：！？.!?")
        if len(w) >= 2 and w not in STOP:
            out.add(w)
    return out


def _flat(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _num_in(text, value):
    """True when `value` occurs as a standalone number token in text."""
    v = str(value).replace(",", "").strip()
    for m in BARE_NUM_RE.finditer(text.replace(",", "")):
        if m.group(1) == v:
            return True
    return False


def _windows(text, value, radius=160):
    """Character windows around every occurrence of `value` in text."""
    out = []
    flat = _flat(text).replace(",", "")
    for m in BARE_NUM_RE.finditer(flat):
        if m.group(1) == str(value).replace(",", ""):
            out.append(flat[max(0, m.start() - radius):m.end() + radius])
    return out


def _anchor_near(flat, value, anchor, fwd=40, back=60):
    """Anchor must sit in the same phrase as the value: up to `fwd` chars after
    the number or `back` chars before it. A whole-sentence window would let a
    neighbouring group's label vouch for a swapped value."""
    low = flat.lower()
    a = anchor.lower()
    v = str(value).replace(",", "")
    for m in BARE_NUM_RE.finditer(flat):
        if m.group(1) != v:
            continue
        pos = low.find(a, m.end(), m.end() + fwd + len(a))
        if pos != -1 and pos - m.end() <= fwd:
            return True
        pos = low.rfind(a, max(0, m.start() - back - len(a)), m.start())
        if pos != -1 and (pos + len(a)) >= m.start() - back:
            return True
    return False


def _safe_eval(expr):
    node = ast.parse(expr, mode="eval")
    allowed = (ast.Expression, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
               ast.Pow, ast.UnaryOp, ast.USub, ast.UAdd, ast.Constant, ast.Load)
    for n in ast.walk(node):
        if not isinstance(n, allowed):
            raise ValueError("unsupported expression")
    return eval(compile(node, "<derived>", "eval"), {"__builtins__": {}}, {})


def check_binding(b, by_id, linked_ids, cid):
    issues = []
    eid = b.get("evidence_id")
    if eid and eid not in linked_ids:
        issues.append({"level": "P0", "code": "binding_evidence_not_linked",
                       "detail": "%s -> %s" % (cid, eid)})
    rec = by_id.get(eid) if eid else None
    if rec is None and linked_ids:
        rec = by_id.get(linked_ids[0])
    if rec is None:
        issues.append({"level": "P0", "code": "binding_evidence_missing", "detail": cid})
        return issues
    excerpt = rec.get("source_excerpt", "")
    value = str(b.get("value"))
    unit = norm_unit(b.get("unit"))
    if not _num_in(excerpt, value):
        issues.append({"level": "P0", "code": "binding_value_not_in_evidence",
                       "detail": "%s %s not in %s" % (cid, value, rec["evidence_id"])})
        return issues
    wins = _windows(excerpt, value)
    anchors = [a for a in (b.get("anchors") or []) if a]
    if anchors:
        flat = _flat(excerpt).replace(",", "")
        missing = [a for a in anchors if not _anchor_near(flat, value, a)]
        if missing:
            issues.append({"level": "P0", "code": "binding_context_mismatch",
                           "detail": "%s %s%s missing anchors %s near value in %s" % (cid, value, unit, missing, rec["evidence_id"])})
    if unit:
        win_txt = " ".join(wins)
        cands = {unit}
        for k, v in UNIT_ALIASES.items():
            if v == unit:
                cands.add(k)
        if not any(u in win_txt for u in cands):
            issues.append({"level": "P0", "code": "unit_mismatch",
                           "detail": "%s %s%s: unit not next to value in %s" % (cid, value, unit, rec["evidence_id"])})
    return issues


def check(claims, evidence, require_review=True):
    by_id = {e["evidence_id"]: e for e in evidence}
    results = []
    for c in claims:
        cid = c.get("claim_id") or c.get("id")
        text = c.get("text", "")
        eids = c.get("evidence_ids", [])
        issues = []
        linked = [by_id[i] for i in eids if i in by_id]
        for i in eids:
            if i not in by_id:
                issues.append({"level": "P0", "code": "evidence_id_missing", "detail": i})
        if not linked:
            issues.append({"level": "P0", "code": "no_evidence", "detail": cid})

        blob = " ".join(e.get("source_excerpt", "") for e in linked)
        blob_nums = {(n, norm_unit(u)) for n, u in NUM_RE.findall(blob)}
        claim_nums = NUM_RE.findall(text)
        for n, u in claim_nums:
            if (n, norm_unit(u)) not in blob_nums:
                same_num = [x for x in blob_nums if x[0] == n]
                if same_num:
                    issues.append({"level": "P0", "code": "unit_mismatch",
                                   "detail": "%s%s vs source %s" % (n, u, sorted(set(x[1] for x in same_num)))})
                else:
                    issues.append({"level": "P0", "code": "number_not_in_source", "detail": "%s%s" % (n, u)})

        # data-mapping bindings
        bindings = c.get("bindings") or []
        if (claim_nums or c.get("requires_bindings")) and not bindings and not c.get("table_rows"):
            issues.append({"level": "P0", "code": "binding_missing",
                           "detail": "%s states numbers without object/metric bindings" % cid})
        for b in bindings:
            issues.extend(check_binding(b, by_id, eids, cid))

        # table row/column attribution: each row cell must come from the evidence
        # fragment for that row in that column (row swaps are caught here even
        # though every number exists somewhere in the table).
        trows = c.get("table_rows") or []
        tcols = c.get("table_columns") or []
        if trows and tcols:
            for col in tcols:
                name, col_eids = col.get("name"), col.get("evidence_ids") or []
                if len(col_eids) != len(trows):
                    issues.append({"level": "P1", "code": "table_evidence_count_mismatch",
                                   "detail": "%s column %s has %d evidence ids for %d rows" % (cid, name, len(col_eids), len(trows))})
                for i, row in enumerate(trows):
                    if i >= len(col_eids):
                        continue
                    rec = by_id.get(col_eids[i])
                    cell = _flat(str(row.get(name, ""))).replace(",", "")
                    if rec is None:
                        issues.append({"level": "P0", "code": "table_evidence_missing",
                                       "detail": "%s row %d col %s -> %s" % (cid, i + 1, name, col_eids[i])})
                        continue
                    if cell and cell.lower() not in _flat(rec.get("source_excerpt", "")).replace(",", "").lower():
                        issues.append({"level": "P0", "code": "table_row_mapping_mismatch",
                                       "detail": "%s row %d col %s: %r not in %s" % (cid, i + 1, name, cell, rec["evidence_id"])})

        # semantic review verdicts
        review = c.get("semantic_review") if isinstance(c.get("semantic_review"), dict) else None
        verdict = (review or {}).get("verdict")
        cjk_claim = len(re.findall(r"[\u4e00-\u9fff]", text)) > 0.3 * max(1, len(text))
        cjk_ev = any(re.search(r"[\u4e00-\u9fff]", e.get("source_excerpt", "")) for e in linked)
        cross_language = cjk_claim and not cjk_ev and linked
        claim_status = "pass"
        if review is None:
            if require_review and (cross_language or claim_nums or c.get("kind") in ("result", "limitation", "method", "background")):
                issues.append({"level": "P0", "code": "semantic_review_missing",
                               "detail": "%s has no semantic_review verdict" % cid})
        else:
            if verdict not in VERDICTS:
                issues.append({"level": "P0", "code": "semantic_review_invalid",
                               "detail": "%s verdict=%r" % (cid, verdict)})
            elif verdict == "not_supported":
                issues.append({"level": "P0", "code": "semantic_not_supported",
                               "detail": "%s: evidence does not support the claim" % cid})
            elif verdict == "unverifiable":
                issues.append({"level": "P0", "code": "semantic_unverifiable",
                               "detail": "%s: support cannot be reliably judged" % cid})
                claim_status = "unverifiable"
            elif verdict == "partial":
                issues.append({"level": "P1", "code": "semantic_partial_support",
                               "detail": "%s: only part of the claim is supported" % cid})
                claim_status = "partial"
            # review must be bound to the current claim text, evidence id set
            # and limitations; any change invalidates the earlier verdict.
            cur_fp = review_fingerprint(text, eids, c.get("limitations"))
            old_fp = review.get("reviewed_claim_sha256")
            old_eids = review.get("reviewed_evidence_ids")
            if not old_fp or old_eids is None:
                issues.append({"level": "P0", "code": "semantic_review_unbound",
                               "detail": "%s: review has no claim/evidence fingerprint" % cid})
            elif old_fp != cur_fp or sorted(old_eids) != sorted(eids):
                issues.append({"level": "P0", "code": "semantic_review_stale",
                               "detail": "%s: claim text, evidence ids or limitations changed after review" % cid})
            quotes = review.get("quotes") or []
            flat_blob = _flat(blob).lower()
            bad_q = [q for q in quotes if q and _flat(q).lower()[:-1] not in flat_blob and _flat(q).lower() not in flat_blob]
            if quotes and bad_q:
                issues.append({"level": "P1", "code": "review_quote_not_in_evidence",
                               "detail": "%s: quote not found in cited excerpt" % cid})
            if verdict == "supported" and not quotes:
                issues.append({"level": "P1", "code": "review_quote_missing",
                               "detail": "%s: supported verdict without a source quote" % cid})

        # derived arithmetic
        for d in c.get("derived") or []:
            expr, exp = d.get("expr"), d.get("expected")
            try:
                val = _safe_eval(str(expr))
                ok = abs(val - float(exp)) <= max(0.06, abs(float(exp)) * 0.001)
            except Exception as e:
                issues.append({"level": "P1", "code": "derived_unreadable",
                               "detail": "%s %s: %s" % (cid, expr, e)})
                continue
            if not ok:
                issues.append({"level": "P0", "code": "derived_value_mismatch",
                               "detail": "%s %s=%.4f expected %s" % (cid, expr, val, exp)})

        low = text.lower()
        if any(w in text or w in low for w in OWN) and linked and all(e.get("attribution") == "other_work" for e in linked):
            issues.append({"level": "P0", "code": "attribution_conflict", "detail": "claim presents other work as own"})
        if any(w in text or w in low for w in OTHER) and linked and all(e.get("attribution") == "this_work_or_unclear" for e in linked):
            issues.append({"level": "P2", "code": "attribution_unclear", "detail": "cited-work wording without attribution evidence"})

        if any(w in text or w in low for w in CAUSAL) and linked and not any(
                any(v in (e.get("source_excerpt", "").lower()) for v in ("because", "due to", "cause", "导致", "因为", "归因")) for e in linked):
            issues.append({"level": "P0", "code": "causal_overreach", "detail": "causal wording, no causal evidence"})

        for n in FIG_RE.findall(text):
            if not any((e.get("figure_or_table_label") or "").endswith(n) for e in linked):
                issues.append({"level": "P1", "code": "figure_reference_unlinked", "detail": "Figure %s" % n})

        ct, et = tokens(text), tokens(blob)
        overlap = len(ct & et) / max(1, len(ct))
        if linked and cross_language:
            overlap = None
        elif linked and overlap < 0.08 and not bindings:
            issues.append({"level": "P2", "code": "weak_semantic_support",
                           "detail": "token overlap %.2f" % overlap})

        has_p0 = any(i["level"] == "P0" for i in issues)
        if has_p0:
            claim_status = "fail"
        results.append({"claim_id": cid, "text": text, "evidence_ids": eids,
                        "semantic_verdict": verdict,
                        "cross_language": bool(cross_language),
                        "token_overlap": (round(overlap, 3) if isinstance(overlap, float) else None),
                        "issues": issues, "status": claim_status})

    total = len(results)
    bad = [r for r in results if r["status"] == "fail"]
    metrics = {
        "claims_checked": total,
        "claims_failed": len(bad),
        "claims_with_warnings": len([r for r in results if r["issues"] and r["status"] != "fail"]),
        "claims_partial_or_unverifiable": len([r for r in results if r["status"] in ("partial", "unverifiable")]),
        "verified_claims": len([r for r in results if r["semantic_verdict"] == "supported" and r["status"] == "pass"]),
        "number_support_rate": round(1 - len([i for r in results for i in r["issues"] if i["code"] in ("number_not_in_source", "unit_mismatch", "binding_value_not_in_evidence", "binding_context_mismatch")]) / max(1, total), 3),
        "evidence_link_rate": round(len([r for r in results if r["evidence_ids"]]) / max(1, total), 3),
    }
    if bad:
        status = "fail"
    elif any(r["status"] in ("partial", "unverifiable") for r in results):
        status = "partial"
    else:
        status = "pass"
    return {"schema": "paper2deck/science-validation/v2", "metrics": metrics,
            "claims": results, "status": status}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", required=True, action="append")
    ap.add_argument("--claims", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--allow-missing-review", action="store_true")
    args = ap.parse_args()
    evidence = []
    for path in args.evidence:
        evidence.extend(json.load(open(path, encoding="utf-8"))["evidence"])
    claims = json.load(open(args.claims, encoding="utf-8"))
    if isinstance(claims, dict):
        claims = claims.get("claims", [])
    res = check(claims, evidence, require_review=not args.allow_missing_review)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(json.dumps({"status": res["status"], "metrics": res["metrics"]}, ensure_ascii=False))
    sys.exit(0 if res["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
