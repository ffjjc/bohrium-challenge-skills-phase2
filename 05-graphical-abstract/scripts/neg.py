#!/usr/bin/env python3
"""M3 - Narrative Evidence Graph (NEG).

Builds an internal graph that ties every scientific statement to a locatable
piece of the input material. The graph is *internal*: it is not the official
result schema, and its field names are this Skill's own.

The semantic reading (which sentences state the question, method, result,
conclusion) is done by the running Agent. This module does the part an Agent
cannot be trusted to do by itself: it re-checks the Agent's reading against the
material and refuses bindings that do not survive that check.

Checks performed here
  * id integrity and reference resolution;
  * every claim has at least one source that exists in the material;
  * the quoted excerpt must actually occur near the claimed locator;
  * numbers must occur in the cited file, else they are marked unverified;
  * a causal relation needs causal language in its excerpt, otherwise it is
    downgraded to an association and reported;
  * evidence whose text has no topical overlap with the claim is unbound.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

REL_TYPES = {
    "causal": "A causes or produces B",
    "association": "A co-varies with B; direction not established",
    "activation": "A increases the activity or abundance of B",
    "inhibition": "A decreases the activity or abundance of B",
    "transport": "A moves to or through B",
    "containment": "A is part of / inside B",
    "sequence": "A precedes B in time or protocol order",
    "comparison": "A and B are contrasted under stated conditions",
    "adjacency": "A and B are spatially adjacent, no direction claimed",
    "hypothesis": "proposed mechanism, not established by the material",
}
DIRECTIONAL = {"activation", "inhibition", "transport", "sequence", "causal"}

CAUSAL_CUES = ["because", "cause", "causes", "caused", "induce", "induces", "induced", "lead to",
               "leads to", "led to", "result in", "results in", "drive", "drives", "promote",
               "promotes", "suppress", "suppresses", "enhance", "enhances", "activate", "activates",
               "inhibit", "inhibits", "via", "through", "therefore", "thus", "consequently",
               "enable", "enables", "enabled", "attribut", "oxid", "degrad", "convert", "cleave", "bind",
               "导致", "引起", "引发", "促进", "抑制", "激活", "介导", "通过", "因此", "从而",
               "使得", "驱动", "增强", "降低", "提高", "阻断"]
MIN_RELEVANCE = 0.10      # cosine over CJK bigrams + latin words
MIN_SHARED_TOKENS = 2     # one shared common word is not evidence of topical support
ASSOC_CUES = ["correlat", "associat", "accompan", "coincid", "相关", "伴随", "有关", "呈正相关", "呈负相关"]

STOP = set("the a an of and or to in on for with by is are was were be been that this these those "
           "we our it its as at from than then which while not no can may could would should "
           "的 了 在 与 和 及 或 是 为 对 中 上 下 被 将 把 由 从 到 而 且 也 都 有 无 不 该 其 此 这 那".split())

_LEXICON = None


def _ablate(name: str) -> bool:
    """Experimental control switch, used only by the ablation runs in this
    project's own test harness (SGAB_ABLATE=neg|ecc|spe). It is not a
    production option: leaving it unset gives the documented behaviour.
    """
    return name in (os.environ.get("SGAB_ABLATE") or "").lower()


def _lexicon():
    """Entity category lexicon (resources/entity_lexicon.json).

    Used only when the spec leaves a category as ``entity``: it turns a noun
    into a drawing class so the node still gets a sensible pictogram. It never
    overrides a category the Agent stated.
    """
    global _LEXICON
    if _LEXICON is None:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "resources", "entity_lexicon.json")
        _LEXICON = core.load_json(path) or {}
    return _LEXICON


def infer_category(name: str) -> str:
    low = (name or "").lower()
    best, best_hits = "entity", 0
    for cat, words in (_lexicon().get("categories") or {}).items():
        hits = sum(1 for w in words if w.lower() in low)
        if hits > best_hits:
            best, best_hits = cat, hits
    return best


def tokens(text: str) -> set:
    t = (text or "").lower()
    out = set()
    for w in re.findall(r"[a-z][a-z0-9\-]{2,}", t):
        if w not in STOP:
            out.add(w)
    cjk = re.findall(r"[\u4e00-\u9fff]+", t)
    for run in cjk:
        if len(run) == 1:
            out.add(run)
        for i in range(len(run) - 1):
            out.add(run[i:i + 2])
    return out


def relevance(claim_text: str, context: str) -> float:
    a, b = tokens(claim_text), tokens(context)
    if not a or not b:
        return 0.0
    return len(a & b) / math.sqrt(len(a) * len(b))


def locate_context(material: dict, locator: str | None, window: int = 3) -> str:
    """Return the text around a locator, so an excerpt can be checked."""
    kind = material.get("kind")
    if kind in ("text",):
        lines = (material.get("text") or "").splitlines()
        idx = len(lines) // 2
        m = re.match(r"L(\d+)$", locator or "")
        if m:
            idx = max(0, min(len(lines) - 1, int(m.group(1)) - 1))
        lo, hi = max(0, idx - window), min(len(lines), idx + window + 1)
        return "\n".join(lines[lo:hi])
    if kind == "pdf":
        pages = material.get("pages") or []
        m = re.match(r"p(\d+)(?::L(\d+))?", locator or "")
        if m:
            pi = int(m.group(1)) - 1
            if 0 <= pi < len(pages):
                return pages[pi].get("text", "")
        return "\n".join(p.get("text", "") for p in pages[:2])
    if kind == "table":
        rows = material.get("rows") or []
        m = re.search(r"(\d+)", locator or "")
        idx = int(m.group(1)) - 1 if m else 0
        lo, hi = max(0, idx - 1), min(len(rows), idx + 2)
        return " ".join(", ".join("%s=%s" % (k, v) for k, v in r.items() if k != "_row") for r in rows[lo:hi])
    if kind == "json":
        loc = (locator or "").strip()
        if loc.startswith("/"):
            data = material.get("data")
            node, path = data, []
            for part in [x for x in loc.split("/") if x]:
                try:
                    node = node[int(part)] if isinstance(node, list) else node[part]
                    path.append(part)
                except Exception:
                    break
            parent = data
            try:
                for part in path[:-1]:
                    parent = parent[int(part)] if isinstance(parent, list) else parent[part]
            except Exception:
                parent = node
            return "%s = %s" % (loc, json.dumps(parent, ensure_ascii=False, default=str))
        return json.dumps(material.get("data"), ensure_ascii=False, default=str)[:4000]
    if kind == "svg":
        return " ".join(o.get("text", "") for o in material.get("objects", []))
    return ""


def _mat_text(mat):
    """Full searchable text of a material record (for file-level checks)."""
    kind = mat.get("kind")
    if kind == "table":
        return " ".join(", ".join("%s=%s" % (k, v) for k, v in r.items() if k != "_row")
                        for r in (mat.get("rows") or []))
    if kind == "pdf":
        return "\n".join(p.get("text", "") for p in (mat.get("pages") or []))
    if kind == "json":
        return json_dumps(mat.get("data"))
    if kind == "svg":
        return " ".join(o.get("text", "") for o in (mat.get("objects") or []))
    return str(mat.get("text", ""))[:200000]


def _norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


NUM_TOKEN = re.compile(r"(?<![A-Za-z0-9_.])[-+]?\d[\d,]*(?:\.\d+)?(?:\s*[×x]\s*10\^?[-+]?\d+)?(?![A-Za-z])")

UNIT_BASE = {
    "mg", "g", "kg", "µg", "ug", "ng", "pg", "ml", "l", "µl", "ul", "nl", "m", "cm", "mm", "nm",
    "µm", "um", "km", "pm", "s", "ms", "min", "h", "hr", "d", "day", "days", "week", "weeks",
    "k", "°c", "°", "℃", "%", "ma", "a", "mv", "v", "kv", "mw", "w", "kw", "kj", "j", "pa",
    "kpa", "mpa", "gpa", "mol", "mmol", "µmol", "umol", "rpm", "da", "kda", "hz", "khz", "mhz",
    "ev", "mev", "cells", "n", "fold", "times", "x", "s-1", "h-1",
}
UNIT_STOP = {"per", "of", "the", "and", "in", "to", "for", "at", "by", "from", "with", "under",
             "after", "cycle", "cycles", "each", "initial", "control", "remaining", "relative",
             "normalized", "normalised", "original"}
NEG_CUES = ["not ", "not,", "no ", "never", "cannot", "can not", "without", "isn't", "wasn't",
            "were not", "was not", "did not", "does not", "do not", "fails to", "failed to",
            "未", "无", "没有", "不", "无法"]
UP_CUES = ["increase", "increases", "increased", "higher", "rises", "rise", "rose", "enhanc",
           "improv", "gains", "greater", "上升", "升高", "提高", "增强", "增加", "提升"]
DOWN_CUES = ["decrease", "decreases", "decreased", "lower", "falls", "fall", "fell", "drop",
             "drops", "dropped", "reduc", "declin", "less", "smaller", "slower", "下降", "降低",
             "减弱", "减少", "缩短"]


def _unit_span(text, pos):
    """(unit phrase, end index) that follows a number, if it reads like a unit."""
    tail = text[pos:pos + 24]
    m = re.match(r"\s*[-\u2212]?\s*(%|°C|℃|°|[A-Za-zµμ]{1,5}(?:[-\^]?\d+)?)", tail)
    if not m:
        return "", pos
    tok = m.group(1)
    base = re.sub(r"[-\^]?\d+$", "", tok).lower()
    if base not in UNIT_BASE:
        return "", pos
    parts = [tok]
    p = pos + m.end()
    while len(parts) < 4:
        m2 = re.match(r"\s+([A-Za-zµμ]{1,5}(?:[-\^]?\d+)?)", text[p:p + 12])
        if not m2:
            break
        base2 = re.sub(r"[-\^]?\d+$", "", m2.group(1)).lower()
        if base2 not in UNIT_BASE:
            break
        parts.append(m2.group(1))
        p += m2.end()
    return " ".join(parts), p


def _unit_after(text, pos):
    return _unit_span(text, pos)[0]


OBJ_STOP = {
    "of", "the", "a", "an", "in", "on", "at", "to", "for", "by", "from", "with", "within", "under",
    "and", "or", "was", "were", "is", "are", "be", "been", "than", "as", "compared", "against",
    "versus", "after", "before", "per", "that", "which", "this", "its", "their", "while", "but",
    "also", "only", "more", "less", "lower", "higher", "over", "into", "between", "during",
    "reaches", "reach", "shows", "show", "gives", "give", "delivers", "deliver", "remains",
    "retains", "keeps", "sustains", "has", "have", "had", "can", "may", "were", "when", "where",
}


def object_after_number(text, pos, unit):
    """The noun a quantitative statement attaches to ('98.5% of adsorbed X')."""
    rest = text[pos:]
    if unit:
        k = rest.find(unit)
        rest = rest[k + len(unit):] if k >= 0 else rest
    m = re.match(r"[ \t]+(?:of\s+)?(?:the\s+)?(?:adsorbed\s+|total\s+|initial\s+|measured\s+|"
                 r"mean\s+|average\s+|peak\s+|final\s+)?([A-Za-z][A-Za-z0-9\-\u2013]*)", rest)
    if not m:
        return ""
    w = m.group(1).lower()
    if w in OBJ_STOP or w in UNIT_BASE:
        return ""
    return w



def _unit_tokens(u):
    return {w for w in re.findall(r"[a-zµμ°%]+", (u or "").lower()) if w not in UNIT_STOP}


def number_units(text):
    """(value, unit, raw) for every quantitative token in a text."""
    out = []
    for m in NUM_TOKEN.finditer(text or ""):
        # exponents written as letter(-)digit (L-1, m-2, h-1) are units, not values
        s = m.start()
        if s >= 2 and text[s - 1] in "-\u2212\u2013" and text[s - 2].isalpha():
            continue
        if s == 1 and text[0] in "-\u2212\u2013":
            continue
        raw = m.group(0).replace(",", "")
        try:
            val = float(re.sub(r"[×x\s].*$", "", raw))
        except ValueError:
            continue
        unit, end = _unit_span(text, m.end())
        out.append({"value": val, "raw": m.group(0), "unit": unit, "pos": m.start(),
                    "object": object_after_number(text, m.end(), unit)})
    return out


def _num_equal(a, b):
    return abs(a - b) <= max(1e-9, abs(b) * 1e-6)


def _same_word(a, b):
    """Loose word identity: case, plural and hyphenation insensitive."""
    na = re.sub(r"[^a-z0-9]", "", (a or "").lower())
    nb = re.sub(r"[^a-z0-9]", "", (b or "").lower())
    if not na or not nb:
        return False
    if na == nb:
        return True
    if na.rstrip("s") == nb.rstrip("s"):
        return True
    return len(na) >= 5 and len(nb) >= 5 and (na.startswith(nb[:5]) or nb.startswith(na[:5]))


def sentences(text):
    parts = re.split(r"(?<=[.!?。！？])\s+|\n{2,}", text or "")
    return [p.strip() for p in parts if p.strip()]


def sentence_with_number(text, value):
    """Sentences of ``text`` that contain the given number."""
    out = []
    for s in sentences(text):
        if any(_num_equal(n["value"], value) for n in number_units(s)):
            out.append(s)
    return out


def claim_source_issues(claim_text, context, excerpt, entities=None, file_text=None):
    """Does the cited text actually state what the claim says?

    Returns (issues, warnings). ``issues`` block the binding: numbers absent
    from the cited file, a unit that contradicts the cited number, an opposite
    direction word, a negation the excerpt does not carry, or a number whose
    sentence in the claim and in the source share no content token (the number
    is being attributed to another object). A number that exists in the file but
    outside the cited passage is a warning, not a rejection: the statement is in
    the paper, the locator is imprecise.
    """
    issues, warns = [], []
    hay = (excerpt or "") + " \n " + (context or "")
    ex_norm = _norm(excerpt or "")
    file_text = file_text or ""
    hay_all = hay + " \n " + file_text

    hay_nums = number_units(hay)
    file_nums = number_units(file_text)
    claim_tokens = tokens(claim_text)
    for item in number_units(claim_text):
        matches = [h for h in hay_nums if _num_equal(h["value"], item["value"])]
        where = "cited_passage"
        if not matches:
            matches = [h for h in file_nums if _num_equal(h["value"], item["value"])]
            where = "file_elsewhere"
        if not matches:
            issues.append({"type": "number_not_in_source", "value": item["raw"]})
            continue
        if where == "file_elsewhere":
            warns.append({"type": "number_outside_cited_passage", "value": item["raw"]})
        if item["unit"]:
            want = _unit_tokens(item["unit"])
            got_sets = [_unit_tokens(h["unit"]) for h in matches]
            got_all = set().union(*[g for g in got_sets if g]) if any(got_sets) else set()
            if got_all and want and not (want & got_all):
                issues.append({"type": "unit_mismatch", "value": item["raw"],
                               "claim_unit": item["unit"],
                               "source_units": sorted({h["unit"] for h in matches if h["unit"]})})
                continue
        # the number must belong to the same object: if the claim attaches a noun
        # to the quantity ('98.5% of adsorbed X'), the source occurrence has to
        # attach the same noun
        obj = item.get("object")
        if obj:
            src_objs = {h.get("object") for h in matches if h.get("object")}
            if src_objs and not any(_same_word(obj, o) for o in src_objs):
                issues.append({"type": "object_of_number_not_in_source", "value": item["raw"],
                               "claim_object": obj, "source_objects": sorted(src_objs)})

    low_claim = (claim_text or "").lower()
    claim_neg = any(c in low_claim for c in NEG_CUES)
    ex_neg = any(c in ex_norm for c in NEG_CUES)
    if claim_neg != ex_neg and excerpt:
        shared = len(claim_tokens & tokens(excerpt or ""))
        if shared >= 2:
            issues.append({"type": "negation_mismatch", "claim_negated": claim_neg,
                           "excerpt_negated": ex_neg})

    up = any(c in low_claim for c in UP_CUES)
    down = any(c in low_claim for c in DOWN_CUES)
    ex_low = ex_norm
    ex_up = any(c in ex_low for c in UP_CUES)
    ex_down = any(c in ex_low for c in DOWN_CUES)
    if up and not down and ex_down and not ex_up:
        issues.append({"type": "direction_mismatch", "claim": "increase", "excerpt": "decrease"})
    if down and not up and ex_up and not ex_down:
        issues.append({"type": "direction_mismatch", "claim": "decrease", "excerpt": "increase"})
    return issues, warns



def _number_appears(value: str, hay: str) -> bool:
    v = str(value).strip()
    if not v:
        return False
    if re.search(r"[^\d.\-+×x ^]", v):
        return _norm(v) in _norm(hay)
    try:
        target = float(re.sub(r"[^\d.\-+]", "", v))
    except ValueError:
        return False
    for m in re.finditer(r"[-+]?\d+(?:\.\d+)?", hay or ""):
        try:
            if abs(float(m.group(0)) - target) < 1e-9:
                return True
        except ValueError:
            continue
    return False


def _to_float(s):
    try:
        return float(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _resolve_pointer(data, pointer):
    """Strict JSON Pointer (RFC 6901): no fallback to a parent or the whole file."""
    node = data
    for raw in pointer.split("/")[1:]:
        tok = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            if not re.fullmatch(r"\d+", tok):
                return False, None
            idx = int(tok)
            if idx >= len(node):
                return False, None
            node = node[idx]
        elif isinstance(node, dict):
            if tok not in node:
                return False, None
            node = node[tok]
        else:
            return False, None
    return True, node


def _strict_scope(mat, locator):
    """Text a locator names exactly; out-of-range or unknown locators are errors."""
    kind = mat.get("kind")
    loc = (locator or "").strip()
    if kind == "text":
        lines = (mat.get("text") or "").splitlines()
        if not loc:
            return True, "\n".join(lines), None
        m = re.fullmatch(r"L(\d+)", loc)
        if not m:
            return False, "", "locator_invalid"
        n = int(m.group(1))
        if not (1 <= n <= len(lines)):
            return False, "", "locator_out_of_range"
        return True, lines[n - 1], None
    if kind == "pdf":
        pages = mat.get("pages") or []
        if not loc:
            return True, "\n".join(p.get("text", "") for p in pages), None
        m = re.fullmatch(r"p(\d+)(?::L(\d+))?", loc)
        if not m:
            return False, "", "locator_invalid"
        pi = int(m.group(1)) - 1
        if not (0 <= pi < len(pages)):
            return False, "", "locator_out_of_range"
        ptxt = pages[pi].get("text", "")
        if m.group(2):
            lines = ptxt.splitlines()
            n = int(m.group(2))
            if not (1 <= n <= len(lines)):
                return False, "", "locator_out_of_range"
            return True, lines[n - 1], None
        return True, ptxt, None
    if kind == "json":
        if not loc:
            return True, json_dumps(mat.get("data")), None
        if not loc.startswith("/"):
            return False, "", "locator_invalid"
        ok, val = _resolve_pointer(mat.get("data"), loc)
        if not ok:
            return False, "", "pointer_not_found"
        return True, json_dumps(val), None
    if kind == "svg":
        return True, " ".join(o.get("text", "") for o in mat.get("objects", [])), None
    return True, str(mat.get("text", ""))[:200000], None


def verify_measurement(mat, locator, value, unit="", column=None):
    """Check a number at the *declared* cell/line, not anywhere in the file.

    ``value_not_in_declared_row`` is reported when the number exists in the file
    but at a different row: finding 1190 somewhere else does not verify a
    measurement declared at row 1. Units are compared with the column header so
    a changed unit cannot ride on a cell value.
    """
    target = _to_float(value)
    if target is None:
        return {"status": "non_numeric", "detail": {}}
    kind = mat.get("kind")
    if kind == "table":
        rows = mat.get("rows") or []
        m = re.search(r"(\d+)", locator or "")
        idx = int(m.group(1)) if m else None
        if idx is None:
            return {"status": "locator_missing", "detail": {"locator": locator}}
        row = next((r for r in rows if r.get("_row") == idx), None)
        if row is None:
            return {"status": "row_not_found", "detail": {"row": idx, "n_rows": len(rows)}}
        cols = [c for c in row.keys() if c != "_row"]
        cand = [c for c in cols if _to_float(row.get(c)) is not None
                and _num_equal(_to_float(row.get(c)), target)]
        if column:
            if column in cand:
                cand = [column]
            else:
                return {"status": "column_mismatch",
                        "detail": {"row": idx, "declared_column": column,
                                   "value_columns": cand}}
        if not cand:
            elsewhere = sorted({r.get("_row") for r in rows for c in cols
                                if _to_float(r.get(c)) is not None
                                and _num_equal(_to_float(r.get(c)), target)})
            if not elsewhere:
                return {"status": "not_found_in_source",
                        "detail": {"row": idx, "note": "value does not occur in the table"}}
            return {"status": "value_not_in_declared_row",
                    "detail": {"row": idx, "found_rows": elsewhere[:8],
                               "note": "the value occurs at another row, not the declared one"}}
        ut = _unit_tokens(unit)
        col = cand[0]
        if len(cand) > 1 and ut:
            for c in cand:
                if ut & _unit_tokens(c):
                    col = c
                    break
        if ut:
            # full unit semantics: symbols and exponents must agree, not just tokens
            uf = core.unit_factors(unit)
            hf = core.unit_factors(col)
            # column headers often write denominator units without a minus sign
            # (flux_L_m2_h == L m-2 h-1): compare symbols and absolute exponents,
            # so h-1 vs s-1 still disagrees while m2 vs m-2 matches
            compat = bool(uf) and bool(hf) and set(uf) == set(hf) and all(
                abs(uf[k]) == abs(hf[k]) for k in uf)
            if uf and hf and not compat:
                return {"status": "unit_mismatch_in_column_header",
                        "detail": {"row": idx, "column": col, "unit": unit,
                                   "declared_factors": uf, "header_factors": hf}}
            if uf and not hf and not (ut & _unit_tokens(col)):
                return {"status": "unit_unverifiable_in_column_header",
                        "detail": {"row": idx, "column": col, "unit": unit,
                                   "note": "column header carries no recognised unit"}}
        return {"status": "verified_in_source",
                "detail": {"row": idx, "column": col, "cell": row.get(col)}}
    ok_scope, scope, why = _strict_scope(mat, locator)
    if not ok_scope:
        return {"status": why, "detail": {"locator": locator}}
    found = [n for n in number_units(scope) if _num_equal(n["value"], target)]
    if found:
        if unit:
            ut = _unit_tokens(unit)
            got = set().union(*[_unit_tokens(n["unit"]) for n in found]) if found else set()
            if got and ut and not (ut & got):
                return {"status": "unit_mismatch",
                        "detail": {"locator": locator, "claim_unit": unit}}
        return {"status": "verified_in_source", "detail": {"locator": locator}}
    whole = _mat_text(mat)
    elsewhere = any(_num_equal(n["value"], target) for n in number_units(whole))
    if elsewhere:
        return {"status": "value_at_other_locator",
                "detail": {"locator": locator, "note": "value found elsewhere in the file"}}
    return {"status": "not_found_in_source", "detail": {"locator": locator}}


def build(spec: dict, materials_doc: dict, out_dir: str):
    read_mats = [m for m in materials_doc.get("materials", [])
                 if m.get("status") not in ("path_refused", "missing")]
    mats = {m.get("name"): m for m in read_mats}
    mats_by_path = {m.get("path"): m for m in read_mats if m.get("path")}
    errors, warnings, stats = [], [], {"claims": 0, "relations": 0, "relations_dropped": 0,
                                       "unbound": 0, "downgraded": 0,
                                       "verified_numbers": 0, "unverified_numbers": 0}
    seen_ids = {}

    def reg(kind, ident):
        if not ident:
            errors.append({"type": "missing_id", "kind": kind})
            return False
        if ident in seen_ids:
            errors.append({"type": "duplicate_id", "id": ident, "kind": kind})
            return False
        seen_ids[ident] = kind
        return True

    entities = []
    for e in spec.get("entities", []):
        if not reg("entity", e.get("id")):
            continue
        cat = e.get("category") or "entity"
        if cat == "entity":
            cat = infer_category(e.get("name", e["id"]))
        entities.append({
            "id": e["id"], "name": e.get("name", e["id"]), "category": cat,
            "category_source": "spec" if e.get("category") else "lexicon",
            "aliases": e.get("aliases", []), "level": e.get("level"), "parent": e.get("parent"),
            "spatial": e.get("spatial"),
        })
    ent_ids = {e["id"] for e in entities}
    for e in entities:
        if e.get("parent") and e["parent"] not in ent_ids:
            errors.append({"type": "unresolved_parent", "entity": e["id"], "parent": e["parent"]})

    sources = []
    for s in spec.get("sources", []):
        if not reg("source", s.get("id")):
            continue
        mat = mats.get(s.get("file")) or mats_by_path.get(s.get("path")) or mats.get(os.path.basename(str(s.get("file", ""))))
        rec = {"id": s["id"], "file": s.get("file"), "locator": s.get("locator"),
               "excerpt": s.get("excerpt", ""), "found": bool(mat),
               "verification_status": "unverified"}
        if not mat:
            errors.append({"type": "source_file_missing", "source": s["id"], "file": s.get("file")})
        else:
            ctx = locate_context(mat, s.get("locator"))
            rec["context_chars"] = len(ctx)
            ex = _norm(s.get("excerpt", ""))
            if _ablate("neg"):
                rec["verification_status"] = "excerpt_located"
                rec["ablated"] = True
            elif ex and ex in _norm(ctx):
                rec["verification_status"] = "excerpt_located"
            elif ex and ex in _norm(ctx + " " + str(mat.get("text", ""))[:200000]):
                rec["verification_status"] = "excerpt_found_elsewhere"
                warnings.append({"type": "locator_imprecise", "source": s["id"]})
            elif ex:
                rec["verification_status"] = "excerpt_not_found"
                errors.append({"type": "excerpt_not_found", "source": s["id"], "locator": s.get("locator")})
            else:
                rec["verification_status"] = "no_excerpt"
            rec["sha256"] = mat.get("sha256")
            rec["material_status"] = mat.get("status")
        sources.append(rec)
    src_by_id = {s["id"]: s for s in sources}

    claims = []
    for c in spec.get("claims", []):
        if not reg("claim", c.get("id")):
            continue
        stats["claims"] += 1
        text = c.get("text", "")
        bound, rejected = [], []
        pending_warns = {}
        for sid in c.get("source_ids", []):
            s = src_by_id.get(sid)
            if not s:
                errors.append({"type": "unresolved_source", "claim": c["id"], "source": sid})
                continue
            if s.get("verification_status") not in ("excerpt_located", "excerpt_found_elsewhere") \
                    and not _ablate("neg"):
                # an excerpt that is not in the material cannot support a statement,
                # even if the surrounding text is topically similar
                rejected.append({"source": sid, "reason": "source_not_located",
                                 "status": s.get("verification_status")})
                warnings.append({"type": "evidence_rejected_not_located", "claim": c["id"],
                                 "source": sid, "status": s.get("verification_status")})
                continue
            mat = mats.get(s.get("file")) or {}
            ctx = locate_context(mat, s.get("locator")) or str(mat.get("text", ""))[:4000]
            rel = relevance(text, ctx + " " + s.get("excerpt", ""))
            shared = len(tokens(text) & tokens(ctx + " " + s.get("excerpt", "")))
            if (rel < MIN_RELEVANCE or shared < MIN_SHARED_TOKENS) and not _ablate("neg"):
                rejected.append({"source": sid, "relevance": round(rel, 3)})
                warnings.append({"type": "evidence_rejected_as_irrelevant", "claim": c["id"],
                                 "source": sid, "relevance": round(rel, 3)})
                continue
            issues, cwarns = ([], []) if _ablate("neg") else claim_source_issues(
                text, ctx, s.get("excerpt", ""), entities, _mat_text(mat))
            for cw in cwarns:
                if cw["type"] == "number_outside_cited_passage":
                    # a claim may cite several passages (e.g. current in the results
                    # section, onset potential in the abstract): the number only has to
                    # be in the passage of *one* cited source, so judge after the loop
                    pending_warns.setdefault(cw.get("value"), []).append(sid)
                else:
                    warnings.append({"type": cw["type"], "claim": c["id"], "source": sid,
                                     "value": cw.get("value")})
            if issues:
                rejected.append({"source": sid, "reason": "claim_does_not_match_source",
                                 "issues": issues})
                errors.append({"type": "claim_source_mismatch", "claim": c["id"], "source": sid,
                               "issues": issues})
                warnings.append({"type": "evidence_rejected_inconsistent", "claim": c["id"],
                                 "source": sid, "issues": [i["type"] for i in issues]})
                continue
            bound.append({"source": sid, "relevance": round(rel, 3), "shared_tokens": shared,
                          "consistency": "checked" if not _ablate("neg") else "ablated"})
        # a number outside one cited passage is only a warning when no other bound
        # source of the same claim states it
        for val, sids in pending_warns.items():
            covered = False
            for b in bound:
                ex = (src_by_id.get(b["source"]) or {}).get("excerpt", "")
                if any(_num_equal(h["value"], float(val)) for h in number_units(ex)):
                    covered = True
                    break
            if not covered:
                warnings.append({"type": "number_outside_cited_passage", "claim": c["id"],
                                 "sources": sids, "value": val})
        status = "supported" if bound else "unsupported"
        if not bound and _ablate("neg"):
            status = "supported"
            bound = [{"source": sid, "relevance": 1.0, "ablated": True}
                     for sid in (c.get("source_ids") or [])[:1]]
        if not bound:
            stats["unbound"] += 1
            warnings.append({"type": "claim_without_bound_evidence", "claim": c["id"]})
        claims.append({
            "id": c["id"], "text": text,
            "role": c.get("role", "result"),
            "evidence_strength": c.get("evidence_strength", "moderate"),
            "scope": c.get("scope", ""), "uncertainty": c.get("uncertainty", ""),
            "bound_sources": bound, "rejected_sources": rejected,
            "verification_status": status,
        })
    claim_ids = {c["id"] for c in claims}

    relations = []
    for r in spec.get("relations", []):
        if not reg("relation", r.get("id")):
            continue
        stats["relations"] += 1
        rtype = r.get("type", "association")
        note = []
        if rtype not in REL_TYPES:
            warnings.append({"type": "unknown_relation_type", "relation": r["id"], "type": rtype})
            rtype = "association"
        for endp in ("from", "to"):
            if r.get(endp) not in ent_ids:
                errors.append({"type": "unresolved_entity", "relation": r["id"], "endpoint": endp,
                               "value": r.get(endp)})
        ctx = ""
        for sid in r.get("source_ids", []):
            s = src_by_id.get(sid)
            if s:
                mat = mats.get(s.get("file")) or {}
                ctx += " " + (s.get("excerpt") or "") + " " + locate_context(mat, s.get("locator"))
        low = ctx.lower()
        has_causal = any(cue in low for cue in CAUSAL_CUES)
        has_assoc = any(cue in low for cue in ASSOC_CUES)
        located = [sid for sid in r.get("source_ids", [])
                   if (src_by_id.get(sid) or {}).get("verification_status")
                   in ("excerpt_located", "excerpt_found_elsewhere")]
        rstatus, drop_reason = "supported", ""
        if not _ablate("neg"):
            if not r.get("source_ids"):
                # a relation with no cited evidence is not drawn at all: absence of
                # causal proof is not evidence of association either
                rstatus, drop_reason = "dropped", "relation_has_no_source"
            elif not located:
                rstatus, drop_reason = "dropped", "relation_sources_not_located"
            elif rtype == "causal" and not has_causal:
                if has_assoc:
                    note.append("downgraded from causal: the cited text has no causal wording "
                                "but states an association")
                    stats["downgraded"] += 1
                    warnings.append({"type": "causal_downgraded", "relation": r["id"]})
                    rtype = "association"
                else:
                    rstatus, drop_reason = "dropped", "causal_not_supported_by_text"
                    warnings.append({"type": "relation_dropped_no_causal_wording",
                                     "relation": r["id"]})
        else:
            located = r.get("source_ids") or []
        if rstatus == "dropped":
            stats["relations_dropped"] = stats.get("relations_dropped", 0) + 1
            warnings.append({"type": "relation_dropped", "relation": r["id"],
                             "reason": drop_reason})
        if rtype == "hypothesis" and r.get("drawn_as") == "established":
            note.append("hypothesis cannot be drawn as an established mechanism")
            warnings.append({"type": "hypothesis_drawn_as_fact", "relation": r["id"]})
        relations.append({
            "id": r["id"], "from": r.get("from"), "to": r.get("to"), "type": rtype,
            "declared_type": r.get("type"), "direction": r.get("direction", "forward"),
            "label": r.get("label", ""),
            "claim_id": r.get("claim_id"), "source_ids": r.get("source_ids", []),
            "located_sources": located,
            "evidence_cues": {"causal": has_causal, "association": has_assoc},
            "status": rstatus, "drop_reason": drop_reason,
            "notes": note,
        })
        if r.get("claim_id") and r["claim_id"] not in claim_ids:
            errors.append({"type": "unresolved_claim", "relation": r["id"], "claim": r["claim_id"]})

    measurements = []
    for m in spec.get("measurements", []):
        if not reg("measurement", m.get("id")):
            continue
        mat = mats.get(m.get("source_file")) or {}
        if _ablate("neg"):
            chk = {"status": "verified_in_source", "detail": {"ablated": True}}
        else:
            chk = verify_measurement(mat, m.get("source_locator"), m.get("value"),
                                     m.get("unit") or "", m.get("column"))
        ok = chk["status"] == "verified_in_source"
        status = "verified_in_source" if ok else chk["status"]
        if ok:
            stats["verified_numbers"] += 1
        else:
            stats["unverified_numbers"] += 1
            warnings.append({"type": "number_not_verified", "measurement": m.get("id"),
                             "value": m.get("value"), "file": m.get("source_file"),
                             "locator": m.get("source_locator"), "status": status,
                             "detail": chk.get("detail")})
        if not m.get("unit"):
            warnings.append({"type": "measurement_without_unit", "measurement": m.get("id")})
        measurements.append({
            "id": m["id"], "label": m.get("label", m["id"]), "value": m.get("value"),
            "unit": m.get("unit"), "condition": m.get("condition", ""),
            "group": m.get("group"), "group_label": m.get("group_label"),
            "source_file": m.get("source_file"),
            "source_locator": m.get("source_locator"), "verification_status": status,
            "verification_detail": chk.get("detail") or {},
        })

    panels = []
    for p in spec.get("panels", []):
        if not reg("panel", p.get("id")):
            continue
        pts = [c for c in p.get("points", []) if c in claim_ids]
        dropped = [c for c in p.get("points", []) if c not in claim_ids]
        if dropped:
            errors.append({"type": "unresolved_panel_point", "panel": p["id"], "points": dropped})
        panels.append({"id": p["id"], "key": p.get("key", p["id"]), "role": p.get("role", ""),
                       "title": p.get("title", ""), "points": pts,
                       "measurements": p.get("measurements", []),
                       "entities": [e for e in p.get("entities", []) if e in ent_ids],
                       "order": p.get("order", len(panels) + 1)})

    graph = {
        "schema": "scigraph.neg/1",
        "version": core.VERSION,
        "title": spec.get("title", ""),
        "takeaway": spec.get("takeaway", ""),
        "entities": entities, "relations": relations, "measurements": measurements,
        "claims": claims, "sources": sources, "panels": panels,
        "checks": {"errors": errors, "warnings": warnings, "stats": stats},
        "integrity": "ok" if not errors else "has_errors",
    }
    os.makedirs(out_dir, exist_ok=True)
    core.save_json(os.path.join(out_dir, "narrative_graph.json"), graph)
    return graph


def json_dumps(x):
    import json as _json
    return _json.dumps(x, ensure_ascii=False)


def run(run_inputs_path, materials_path, spec_path, out_dir):
    ri = core.load_json(run_inputs_path) or {}
    md = core.load_json(materials_path) or {}
    spec = core.load_json(spec_path)
    if spec is None:
        return {"ok": False, "error": "narrative_spec.json not found; the Agent must author it first",
                "hint": "see references/scientific_semantics.md for the expected structure"}
    g = build(spec, md, out_dir)
    g["ok"] = g["integrity"] == "ok"
    return g


def main(argv=None):
    ap = argparse.ArgumentParser(description="M3 build and verify the narrative evidence graph")
    ap.add_argument("--run-inputs", default="/app/work/run_inputs.json")
    ap.add_argument("--materials", default="/app/work/materials.json")
    ap.add_argument("--spec", default="/app/work/narrative_spec.json")
    ap.add_argument("--out", "--work", dest="out", default="/app/work")
    a = ap.parse_args(argv)
    g = run(a.run_inputs, a.materials, a.spec, a.out)
    if "error" in g:
        print(json.dumps({"ok": False, "error": g["error"]}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({"ok": g["ok"], "integrity": g["integrity"],
                      "stats": g["checks"]["stats"],
                      "errors": g["checks"]["errors"][:5]}, ensure_ascii=False, indent=2))
    return 0 if g["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
