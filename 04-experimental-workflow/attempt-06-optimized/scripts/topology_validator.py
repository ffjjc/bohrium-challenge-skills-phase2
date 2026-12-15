#!/usr/bin/env python3
"""topology_validator.py — scientific relation and topology checks.

Two evidence layers are kept apart on purpose:

  A. existence  — does the referenced evidence record exist, and does its quote
                  still appear at the stated locator in the stated file?
  B. support    — does that evidence actually support this entity, connection,
                  direction, step or number?

String matching can settle A only. B is reported as supported / ambiguous /
unsupported / conflict, and is only marked `supported` when the model carries an
explicit agent judgement with a stated basis. The validator never deletes or
rewrites a relation that has evidence; it reports.
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import semantic_model as sm  # noqa: E402
import source_reader as sr  # noqa: E402

SUPPORT_STATES = ("supported", "ambiguous", "unsupported", "conflict", "not_checked")


# --------------------------------------------------------------------------- #
# graph helpers
# --------------------------------------------------------------------------- #
def step_edges(spec: dict) -> list[tuple[str, str, str]]:
    """(from_step, to_step, source_of_edge) from next-lists and temporal_order relations."""
    edges = []
    for s in spec["steps"]:
        for nxt in s.get("next", []) or []:
            edges.append((s["id"], nxt, "next"))
    for r in spec["relations"]:
        if r.get("type") in ("temporal_order", "dependency"):
            if r.get("from") in {s["id"] for s in spec["steps"]} and r.get("to") in {s["id"] for s in spec["steps"]}:
                edges.append((r["from"], r["to"], r.get("type")))
    return edges


def find_cycles(nodes: list[str], edges: list[tuple[str, str]]) -> list[list[str]]:
    adj = defaultdict(list)
    for a, b in edges:
        adj[a].append(b)
    WHITE, GREY, BLACK = 0, 1, 2
    color = {n: WHITE for n in nodes}
    stack, cycles = [], []

    def dfs(u):
        color[u] = GREY
        stack.append(u)
        for v in adj.get(u, []):
            if v not in color:
                continue
            if color[v] == WHITE:
                dfs(v)
            elif color[v] == GREY:
                i = stack.index(v)
                cycles.append(stack[i:] + [v])
        stack.pop()
        color[u] = BLACK

    for n in nodes:
        if color[n] == WHITE:
            dfs(n)
    return cycles


def port_degree(spec: dict) -> dict:
    deg = defaultdict(lambda: {"in": 0, "out": 0})
    for r in spec["relations"]:
        f, t = sm.relation_endpoints(spec, r)
        if r.get("type") in sm.DIRECTED_TYPES and r.get("direction") == "reverse":
            f, t = t, f
        if f:
            deg[f]["out"] += 1
        if t:
            deg[t]["in"] += 1
    return deg


# --------------------------------------------------------------------------- #
# evidence layers
# --------------------------------------------------------------------------- #
def evidence_existence(spec: dict, source_index: dict) -> dict:
    known = {e["evidence_id"] for e in source_index.get("evidence", [])}
    result = {}
    refs = {}
    for kind in ("entities", "ports", "relations", "steps"):
        for item in spec[kind]:
            for eid in item.get("evidence", []):
                refs.setdefault(eid, []).append(f"{kind}:{item.get('id')}")
    for eid, owners in refs.items():
        if eid not in known:
            result[eid] = {"exists": False, "reason": "unknown evidence id", "owners": owners}
            continue
        rec = sr.lookup_quote(source_index, eid)
        ok = sr.quote_exists(rec) if rec else False
        result[eid] = {"exists": ok, "path": rec.get("path") if rec else None,
                       "locator": rec.get("locator") if rec else None,
                       "owners": owners}
    return result


def _normalise(text: str) -> str:
    return re.sub(r"[\s\-_/（）()【】\[\]、,，。.;；:：]+", "", text or "").lower()


def lexical_trace(quote: str, names: list[str]) -> list[str]:
    q = _normalise(quote)
    return [n for n in names if n and _normalise(n) in q]


def _name_keywords(name: str) -> list[str]:
    """Keywords that count as naming an object: the full name and its head noun.

    Parenthetical detail is dropped because material prose names the device
    ("管式炉") and gives the specification separately ("最高温度 1200 °C").
    """
    out = []
    full = (name or "").strip()
    if full:
        out.append(full)
    head = re.sub(r"[（(].*?[)）]", "", full).strip()
    if head and head != full:
        out.append(head)
    for piece in re.split(r"[\s]+", head or full):
        if len(piece) >= 2:
            out.append(piece)
    return [k for k in dict.fromkeys(out) if len(k) >= 2]


def _endpoint_keywords(spec: dict, idx: dict, ref: str | None) -> list[str]:
    keys = []
    if not ref:
        return keys
    if ref in idx["ports"]:
        p = idx["ports"][ref]
        keys += _name_keywords(p.get("name", ""))
        keys += _name_keywords(idx["entities"].get(p.get("entity"), {}).get("name", ""))
        if p.get("entity"):
            keys.append(p["entity"])
    elif ref in idx["entities"]:
        e = idx["entities"][ref]
        keys += _name_keywords(e.get("name", ""))
        keys.append(e.get("id", ""))
    elif ref in idx["steps"]:
        s = idx["steps"][ref]
        keys += _name_keywords(s.get("name", ""))
        keys += [p for p in re.split(r"[\s：:，,、；;（）()]+", s.get("name", "")) if len(p) >= 2]
        name = s.get("name", "")
        for suffix in ("判定", "判断", "检测", "检查", "确认"):
            if name.endswith(suffix) and len(name) > len(suffix) + 1:
                keys.append(name[:-len(suffix)])
        cond = s.get("condition") or ""
        if cond:
            keys += _name_keywords(cond)
            keys += [p for p in re.split(r"[\s：:，,、；;（）()]+", cond) if len(p) >= 2]
        keys.append(str(s.get("id", "")))
        try:
            keys.append(f"步骤 {int(float(s.get('index')))}")
            keys.append(f"步骤{int(float(s.get('index')))}")
        except (TypeError, ValueError):
            pass
    return [k for k in dict.fromkeys(keys) if len(k) >= 2]


_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)\s+")
_STRONG_NEG = re.compile(
    r"(不连接|未连接|没有连接|无连接|不直接连接|不得连接|禁止连接|不要连接|不可连接|"
    r"不连通|未连通|不相连|未相接|不通|不得接入|禁止接入|"
    r"不得与.{0,16}?(?:相)?连|禁止与.{0,16}?(?:相)?连|"
    r"不(?:与|和|同).{0,24}?(?:相)?连|未(?:与|和|同).{0,24}?(?:相)?连|"
    r"不直接相连|不直接连接|不相连接|未直接相连|没有与.{0,24}?(?:相)?连|"
    r"not\s+(?:be\s+)?connected|no\s+connection|no\s+link|"
    r"do(?:es)?\s+not\s+connect|must\s+not\s+(?:be\s+)?connect|"
    r"prohibit\w*|forbid(?:den)?)", re.I)
_WEAK_NEG = re.compile(
    r"(不得|禁止|不应|不可|不能|不允许|严禁|not\s+allowed|shall\s+not|must\s+not|"
    r"cannot|can'?t|never|without)", re.I)
_CONN_VERB = re.compile(
    r"(连接|相连|连通|相接|接入|接到|安装|通往|通向|进入|流入|流出|输入|输出|供给|输送|"
    r"connect|link|attach|route|feed|flow|lead\s+to|enter|exit|install)", re.I)


def _negated_sentences(quotes: list[str], keyword_groups: list[list[str]]) -> list[str]:
    """Sentences that explicitly negate or prohibit the connection (IA03).

    A strong negation cue (e.g. 不连接 / 未连接 / not connected) is enough; a weak
    one (不得 / 禁止 / must not) also needs a connection verb in the same sentence.
    The sentence must name at least one endpoint keyword, so unrelated prohibitions
    elsewhere in the material do not poison a supported relation.
    """
    kws = [_normalise(k) for grp in keyword_groups for k in grp if k]
    hits = []
    for quote in quotes:
        for sent in _SENT_SPLIT.split(quote or ""):
            sent = (sent or "").strip()
            if not sent:
                continue
            ns = _normalise(sent)
            if not any(k and k in ns for k in kws):
                continue
            if _STRONG_NEG.search(sent) or (_WEAK_NEG.search(sent) and _CONN_VERB.search(sent)):
                hits.append(sent)
    return hits


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _svg_box(loc: dict):
    tag = (loc.get("tag") or "").lower()
    x, y = _num(loc.get("x")), _num(loc.get("y"))
    if tag in ("rect", "image", "use") and x is not None and y is not None:
        w, h = _num(loc.get("width")), _num(loc.get("height"))
        if w is not None and h is not None:
            return (x, y, x + w, y + h)
    if tag in ("circle", "ellipse"):
        cx, cy = _num(loc.get("cx")), _num(loc.get("cy"))
        rr = _num(loc.get("r")) or _num(loc.get("rx")) or _num(loc.get("ry"))
        if cx is not None and cy is not None and rr:
            return (cx - rr, cy - rr, cx + rr, cy + rr)
    if x is not None and y is not None:
        return (x - 30.0, y - 16.0, x + 70.0, y + 8.0)  # text anchor and similar point objects
    return None


def _svg_connector_ends(loc: dict):
    tag = (loc.get("tag") or "").lower()
    if tag == "line":
        vals = [_num(loc.get(k)) for k in ("x1", "y1", "x2", "y2")]
        if all(v is not None for v in vals):
            return [(vals[0], vals[1]), (vals[2], vals[3])]
    if tag == "polyline":
        pts = []
        for pair in (loc.get("points") or "").replace(",", " ").split():
            pts.append(pair)
        try:
            coords = [float(v) for v in pts if _num(v) is not None]
        except Exception:
            coords = []
        if len(coords) >= 4:
            return [(coords[0], coords[1]), (coords[-2], coords[-1])]
    if tag == "path":
        d = loc.get("d") or ""
        if re.fullmatch(r"[MmLlHhVvZz0-9eE\s.,+\-]+", d or ""):
            nums = re.findall(r"-?\d+(?:\.\d+)?", d)
            if len(nums) >= 4:
                v = [float(n) for n in nums[:4]]
                return [(v[0], v[1]), (v[2], v[3])]
    return None


def _svg_point_near(box, pt, pad: float = 4.0) -> bool:
    x, y = pt
    x0, y0, x1, y1 = box
    return (x0 - pad) <= x <= (x1 + pad) and (y0 - pad) <= y <= (y1 + pad)


def _svg_object_coverage(spec: dict, idx: dict, eids: list, existence: dict,
                         source_index: dict, f: str | None, t: str | None) -> list[bool] | None:
    """Which ends of a relation a cited SVG object can actually establish (D-traceable evidence).

    An SVG object being present is not proof of a scientific connection. A side is
    covered only when (a) the cited object is the endpoint object itself (id match),
    (b) the object carries explicit attachment attributes naming the endpoint, or
    (c) the cited object is a connector whose own geometry attaches to an element
    that represents the endpoint. Anything else stays uncovered.
    """
    recs = []
    for e in eids:
        ex = existence.get(e, {})
        loc = ex.get("locator") or {}
        if loc.get("kind") == "svg_element":
            recs.append({"locator": loc, "ref": e})
    if not recs:
        return None
    ev_all = [r for r in (source_index or {}).get("evidence", []) if isinstance(r, dict)]
    elem_by_id = {}
    for rec in ev_all:
        loc = rec.get("locator") or {}
        if loc.get("kind") == "svg_element" and loc.get("element_id"):
            elem_by_id[loc["element_id"]] = loc
    refs = [f or "", t or ""]
    keysets = [set(k for k in (_normalise(x) for x in _endpoint_keywords(spec, idx, ref)) if k) for ref in refs]
    boxes: list[list] = [[], []]
    for side, ref in enumerate(refs):
        ents = idx["entities"].get(ref) or idx["steps"].get(ref) or {}
        rep = []
        for e in ents.get("evidence", []) or []:
            loc = (existence.get(e, {}).get("locator") or {})
            if loc.get("kind") == "svg_element":
                rep.append(elem_by_id.get(loc.get("element_id"), loc))
        rid = _normalise(ref)
        for eid, loc in elem_by_id.items():
            nid = _normalise(eid)
            if (rid and rid in nid) or any(k and k in nid for k in keysets[side]):
                rep.append(loc)
        boxes[side] = [b for b in (_svg_box(loc) for loc in rep) if b]
    covered = [False, False]
    for rec in recs:
        loc = rec["locator"]
        obj_norm = _normalise(loc.get("element_id") or "")
        for side, ref in enumerate(refs):
            for attr in ("data-from", "data-to", "data-from-node", "data-to-node",
                         "data-source", "data-target"):
                v = loc.get(attr)
                if v and _normalise(str(v)) == _normalise(ref):
                    covered[side] = True
            if obj_norm and any(k and k in obj_norm for k in keysets[side]):
                covered[side] = True
        ends = _svg_connector_ends(loc)
        if ends:
            for side in (0, 1):
                if boxes[side] and any(_svg_point_near(b, pt) for b in boxes[side] for pt in ends):
                    covered[side] = True
    return covered


def _label_of(idx: dict, ref: str | None) -> str:
    if not ref:
        return ""
    if ref in idx["entities"]:
        return idx["entities"][ref].get("name", ref)
    if ref in idx["steps"]:
        return idx["steps"][ref].get("name", ref)
    if ref in idx["ports"]:
        p = idx["ports"][ref]
        return f"{p.get('name', '')} ({ref})"
    return str(ref)


def _condition_supported(condition: str | None, quotes: list[str]) -> bool:
    if not condition:
        return True
    norm_cond = _normalise(condition)
    norm_quote = _normalise(" ".join(q for q in quotes if q))
    if norm_cond and norm_cond in norm_quote:
        return True
    tokens = [t for t in re.split(r"[\s：:，,、；;（）()<>=≤≥%°]+", condition) if len(t) >= 2]
    if not tokens:
        return True
    hits = sum(1 for t in tokens if _normalise(t) and _normalise(t) in norm_quote)
    return hits >= max(1, int(len(tokens) * 0.6))


def relation_support(spec: dict, source_index: dict, existence: dict) -> list[dict]:
    """Round-2 review of each candidate relation against the cited source text.

    Topology checks remain separate; this function records a structured review
    entry (subject, predicate, object, direction, condition, quotes, verdict,
    rationale) for every relation. A relation is supported only when the cited
    text independently establishes both endpoints (and any stated condition) and
    the negative/conflict checks pass.
    """
    idx = sm.index(spec)
    out = []
    for r in spec["relations"]:
        f, t = sm.relation_endpoints(spec, r)
        review_base = {
            "relation": r["id"],
            "subject": {"ref": f, "label": _label_of(idx, f)},
            "predicate": r.get("type"),
            "object": {"ref": t, "label": _label_of(idx, t)},
            "from": r.get("from"), "to": r.get("to"),
            "direction": r.get("direction", "forward"),
            "condition": r.get("condition"),
            "label": r.get("label"),
            "evidence_ids": list(r.get("evidence", [])),
            "agent_support": r.get("support"),
            "agent_basis": r.get("support_basis"),
        }
        eids = r.get("evidence", [])
        if not eids:
            review_base.update({"verdict": "unsupported", "rationale": "no evidence reference", "quotes": []})
            out.append({"relation": r["id"], "support": "unsupported", "reason": "no evidence reference",
                        "review": review_base})
            continue
        bad = [e for e in eids if not existence.get(e, {}).get("exists")]
        if bad:
            review_base.update({"verdict": "unsupported", "rationale": "evidence missing or quote not found",
                                "quotes": [], "missing_evidence": bad})
            out.append({"relation": r["id"], "support": "unsupported", "reason": "evidence missing or quote not found",
                        "evidence": bad, "review": review_base})
            continue
        quotes = []
        for e in eids:
            rec = sr.lookup_quote(source_index, e)
            quotes.append(rec.get("quote", ""))
        joined = " \n ".join(q for q in quotes if q)
        review_base["quotes"] = quotes
        names = []
        for key in ("from", "to"):
            ref = r.get(key)
            if ref in idx["ports"]:
                p = idx["ports"][ref]
                names.append(p.get("name", ""))
                names.append(idx["entities"].get(p.get("entity"), {}).get("name", ""))
            elif ref in idx["entities"]:
                names.append(idx["entities"][ref].get("name", ""))
        traces = []
        for q in quotes:
            traces += lexical_trace(q, names)
        kf = _endpoint_keywords(spec, idx, f)
        kt = _endpoint_keywords(spec, idx, t)
        negated = _negated_sentences(quotes, [kf, kt])
        if negated:
            explicit = r.get("support")
            state = "conflict" if explicit in ("supported", "conflict") else "unsupported"
            rationale = "the cited sentence explicitly negates or prohibits this connection"
            review_base.update({"verdict": state, "rationale": rationale, "negation_sentence": negated[0],
                                "endpoints_named": [True, True]})
            out.append({"relation": r["id"], "support": state, "reason": rationale,
                        "negation_sentence": negated[0], "evidence": eids, "review": review_base})
            continue
        norm = _normalise(joined)
        covered = []
        for keys in (kf, kt):
            covered.append(bool(keys) and any(_normalise(k) in norm for k in keys))
        object_refs = [e for e in eids
                       if (existence.get(e, {}).get("locator") or {}).get("kind") == "svg_element"]
        if object_refs:
            cov = _svg_object_coverage(spec, idx, eids, existence, source_index, f, t)
            if cov is not None:
                covered = cov
        condition_ok = _condition_supported(r.get("condition"), quotes)
        explicit = r.get("support")
        basis = r.get("support_basis")
        if explicit == "conflict":
            rationale = "the model itself marks the relation as conflicting with the material"
            review_base.update({"verdict": "conflict", "rationale": rationale, "endpoints_named": covered,
                                "condition_supported": condition_ok})
            out.append({"relation": r["id"], "support": "conflict", "basis": basis, "review": review_base})
            continue
        if explicit == "supported" and basis:
            missing = [side for side, hit in zip(("from", "to"), covered) if not hit]
            if missing:
                rationale = "the cited evidence does not independently name both ends of the link"
                review_base.update({"verdict": "ambiguous", "rationale": rationale,
                                    "unnamed_side": missing, "endpoints_named": covered,
                                    "condition_supported": condition_ok})
                out.append({"relation": r["id"], "support": "ambiguous", "reason": rationale,
                            "unnamed_side": missing, "lexical_traces": traces, "review": review_base})
            elif not condition_ok:
                rationale = "the relation states a condition that the cited text does not state"
                review_base.update({"verdict": "ambiguous", "rationale": rationale,
                                    "endpoints_named": covered, "condition_supported": False})
                out.append({"relation": r["id"], "support": "ambiguous", "reason": rationale,
                            "lexical_traces": traces, "unnamed_side": ["condition"], "review": review_base})
            else:
                rationale = "second-round review: the cited source states both endpoints" + \
                            (" and the condition" if r.get("condition") else "") + \
                            " and the agent basis is consistent with the relation type and direction"
                review_base.update({"verdict": "supported", "rationale": rationale,
                                    "endpoints_named": covered, "condition_supported": condition_ok,
                                    "lexical_traces": traces})
                out.append({"relation": r["id"], "support": "supported", "basis": basis,
                            "lexical_traces": traces, "endpoints_named": covered,
                            "condition_supported": condition_ok,
                            "note": "agent-asserted support with both ends named in the citation",
                            "review": review_base})
        elif traces:
            rationale = "endpoints appear in the quote but support is a semantic judgement (no explicit agent support)"
            review_base.update({"verdict": "ambiguous", "rationale": rationale, "endpoints_named": covered,
                                "condition_supported": condition_ok})
            out.append({"relation": r["id"], "support": "ambiguous", "reason": rationale,
                        "lexical_traces": traces, "review": review_base})
        else:
            rationale = "the quote contains no lexical trace of either endpoint"
            review_base.update({"verdict": "ambiguous", "rationale": rationale, "endpoints_named": covered,
                                "condition_supported": condition_ok})
            out.append({"relation": r["id"], "support": "ambiguous", "reason": rationale,
                        "lexical_traces": [], "review": review_base})
    return out


# --------------------------------------------------------------------------- #
# the fifteen checks
# --------------------------------------------------------------------------- #
UNIT_PATTERN = (
    r"(?:°C|℃|MPa|kPa|GPa|Pa|mbar|bar|r/min|rpm|mL/min|L/min|μL/min|µL/min|"
    r"kW|mW|mV|kV|kHz|MHz|Hz|keV|eV|kJ|J|kN|N|ms|min|h|s|"
    r"kg|mg|μg|µg|ng|mL|μL|µL|L|mm|cm|nm|μm|µm|m|"
    r"mol%|wt%|vol%|%|mM|μM|µM|nM|M|K|V|A|W|°"
    r")"
)


def audit_parameters(spec: dict, source_index: dict) -> list[dict]:
    """Audit every entity and step parameter against its cited evidence.

    The audit is deliberately conservative: it proves textual co-occurrence,
    not scientific validity. A numeric value must occur in a cited quote, and
    any unit written after the number must occur next to that number in the
    same quote. Text-only values must occur verbatim (case-insensitive).
    """
    records = []
    for kind in ("entities", "steps"):
        owner_kind = "entity" if kind == "entities" else "step"
        for item in spec.get(kind, []):
            params = item.get("params") or {}
            if not isinstance(params, dict):
                records.append({"owner_kind": owner_kind, "owner": item.get("id"),
                                "param": None, "value": params, "status": "unsupported",
                                "reason": "params is not an object"})
                continue
            refs = item.get("evidence") or []
            quotes = []
            for ref in refs:
                rec = sr.lookup_quote(source_index, ref)
                if rec and rec.get("quote"):
                    quotes.append(rec["quote"])
            joined = " ".join(quotes)
            for key, value in params.items():
                raw = "" if value is None else str(value).strip()
                record = {"owner_kind": owner_kind, "owner": item.get("id"),
                          "param": str(key), "value": value, "evidence": list(refs),
                          "status": "pass", "reason": None}
                if not refs or not quotes:
                    record.update(status="unsupported", reason="no resolvable evidence quote")
                    records.append(record)
                    continue
                numeric_matches = list(re.finditer(r"(?<![A-Za-z_])\d+(?:\.\d+)?", raw))
                unit_checks = []
                for num_match in numeric_matches:
                    num = num_match.group(0)
                    if not re.search(r"(?<![A-Za-z_])" + re.escape(num) + r"(?![A-Za-z_])", joined):
                        record.update(status="unsupported", reason=f"numeric value {num} not found in cited quote")
                        break
                    tail = raw[num_match.end():]
                    unit_match = re.match(r"\s*(" + UNIT_PATTERN + r")", tail)
                    if unit_match:
                        unit = unit_match.group(1)
                        # Permit either spacing or no spacing between the same number and unit.
                        paired = re.search(re.escape(num) + r"\s*" + re.escape(unit), joined)
                        unit_checks.append({"number": num, "unit": unit,
                                            "bound_in_source": bool(paired)})
                        if not paired:
                            record.update(status="unsupported",
                                          reason=f"unit {unit} is not bound to value {num} in cited quote")
                            break
                if numeric_matches and unit_checks:
                    record["unit_checks"] = unit_checks
                if not numeric_matches and raw:
                    if raw.casefold() not in joined.casefold():
                        record.update(status="unsupported", reason="text value not found in cited quote")
                records.append(record)
    return records


def run_checks(spec: dict, source_index: dict, constraints: dict | None = None) -> dict:
    constraints = constraints or {}
    spec = sr.normalize_refs(spec, source_index)
    idx = sm.index(spec)
    existence = evidence_existence(spec, source_index)
    support = relation_support(spec, source_index, existence)
    relation_reviews = [x.get("review") for x in support if isinstance(x.get("review"), dict)]
    support_by_rel = {s["relation"]: s["support"] for s in support}
    parameter_audit = audit_parameters(spec, source_index)
    checks = []

    def add(cid, name, status, findings=None, note=None):
        checks.append({"id": cid, "name": name, "status": status,
                       "findings": findings or [], **({"note": note} if note else {})})

    # 1 unique entity ids
    seen, dup = set(), []
    for kind in ("entities", "ports", "relations", "steps", "groups"):
        for item in spec[kind]:
            key = (kind, item.get("id"))
            if key in seen:
                dup.append(f"{kind}:{item.get('id')}")
            seen.add(key)
    add("TC-01", "entity and element ids are unique", "fail" if dup else "pass", dup)

    # 2 distinguish multiple instances of the same type
    by_cat = defaultdict(list)
    for e in spec["entities"]:
        by_cat[e.get("category", "generic")].append(e)
    same_type = []
    for cat, items in by_cat.items():
        if len(items) < 2:
            continue
        names = [i.get("name", "") for i in items]
        stems = {re.sub(r"[\s\-_]*[A-Za-z]*\d+[A-Za-z0-9\-]*$", "", n) for n in names}
        if len(set(names)) != len(items):
            same_type.append({"category": cat, "issue": "duplicate display names", "names": names})
        elif len(stems) < len(items) and len(set(names)) < 2:
            same_type.append({"category": cat, "issue": "instances not distinguishable", "names": names})
    add("TC-02", "multiple instances of one component class are distinguishable",
        "warn" if same_type else "pass", same_type)

    # 3 relation endpoints exist
    bad_rel = []
    for r in spec["relations"]:
        f, t = sm.relation_endpoints(spec, r)
        if f is None or t is None:
            bad_rel.append({"id": r["id"], "from": r.get("from"), "to": r.get("to"),
                            "reason": "unknown endpoint or ambiguous entity reference"})
    add("TC-03", "relations reference existing entities/ports", "fail" if bad_rel else "pass", bad_rel)

    # 4 ports belong to the declared entity
    bad_port = []
    port_ids = {p["id"] for p in spec["ports"]}
    for p in spec["ports"]:
        if p.get("entity") not in idx["entities"]:
            bad_port.append({"port": p["id"], "entity": p.get("entity")})
    for r in spec["relations"]:
        for key in ("from", "to"):
            ref = r.get(key)
            if ref in port_ids and idx["ports"][ref].get("entity") not in idx["entities"]:
                bad_port.append({"relation": r["id"], "port": ref})
    add("TC-04", "ports belong to declared components", "fail" if bad_port else "pass", bad_port)

    # 5 direction consistent with evidence (direction field legality + port roles)
    bad_dir = []
    for r in spec["relations"]:
        if r.get("direction") not in ("forward", "reverse"):
            bad_dir.append({"id": r["id"], "direction": r.get("direction")})
        if r.get("type") not in sm.DIRECTED_TYPES and r.get("direction") == "reverse":
            bad_dir.append({"id": r["id"], "reason": "undirected relation marked reverse"})
        f, t = sm.relation_endpoints(spec, r)
        if r.get("type") in sm.DIRECTED_TYPES and f and t:
            pf, pt = idx["ports"].get(f, {}), idx["ports"].get(t, {})
            if pf.get("role") == "in" and pt.get("role") == "out":
                bad_dir.append({"id": r["id"], "reason": "flow leaves an inlet port and enters an outlet port",
                                "from_role": pf.get("role"), "to_role": pt.get("role")})
    add("TC-05", "relation direction is legal and consistent with port roles",
        "fail" if bad_dir else "pass", bad_dir)

    if spec["steps"]:
        sids = [s["id"] for s in spec["steps"]]
        edges = step_edges(spec)
        recycle_pairs = {(r.get("from"), r.get("to")) for r in spec["relations"]
                         if r.get("type") in ("feedback", "recycle")}
        # 6 step order matches the material
        order_problems = []
        for a, b, src in edges:
            if (a, b) in recycle_pairs:
                continue
            ia = next((s.get("index") for s in spec["steps"] if s["id"] == a), None)
            ib = next((s.get("index") for s in spec["steps"] if s["id"] == b), None)
            try:
                if ia is not None and ib is not None and float(ia) > float(ib) and src == "next":
                    order_problems.append({"edge": f"{a}->{b}", "index_from": ia, "index_to": ib})
            except (TypeError, ValueError):
                order_problems.append({"edge": f"{a}->{b}", "reason": "non-numeric step index"})
        add("TC-06", "step order agrees with the declared sequence", "warn" if order_problems else "pass",
            order_problems)

        # 7 parallel steps not serialised
        parallel_violations = []
        branches = defaultdict(list)
        for s in spec["steps"]:
            if s.get("branch"):
                branches[s["branch"]].append(s["id"])
        for br, members in branches.items():
            for a, b, src in edges:
                if a in members and b in members and src in ("temporal_order", "next"):
                    parallel_violations.append({"branch": br, "edge": f"{a}->{b}"})
        add("TC-07", "parallel branches are not serialised", "fail" if parallel_violations else "pass",
            parallel_violations)

        # 8 merge / split / conditional preserved
        expected = constraints.get("expected", {}) if isinstance(constraints, dict) else {}
        out_deg = defaultdict(int)
        in_deg = defaultdict(int)
        for a, b, _ in edges:
            out_deg[a] += 1
            in_deg[b] += 1
        observed = {
            "split_nodes": sum(1 for v in out_deg.values() if v > 1),
            "merge_nodes": sum(1 for v in in_deg.values() if v > 1),
            "terminal_steps": sum(1 for s in sids if out_deg[s] == 0),
            "loops": len([c for c in find_cycles(sids, [(a, b) for a, b, _ in edges])]),
            "conditional_steps": sum(1 for s in spec["steps"] if s.get("condition") or s.get("branch")),
        }
        mismatches = [{"key": k, "expected": v, "observed": observed.get(k)} for k, v in expected.items()
                      if observed.get(k) != v]
        add("TC-08", "split / merge / conditional structure preserved", "fail" if mismatches else "pass",
            mismatches)

        # 9 legal loops kept
        all_edges = [(a, b) for a, b, _ in edges]
        cycles = find_cycles(sids, all_edges)
        feedback_rel = {(r.get("from"), r.get("to")) for r in spec["relations"]
                        if r.get("type") in ("feedback", "recycle")}
        illegal = [c for c in cycles if not any((c[i], c[i + 1]) in feedback_rel for i in range(len(c) - 1))]
        add("TC-09", "legitimate feedback/recycle loops retained",
            "fail" if illegal else "pass", [{"cycles": cycles, "untyped": illegal}],
            note="a cycle is legitimate only when a feedback/recycle relation declares it")

        # 10 abnormal cycles in plain ordering
        plain_cycles = [c for c in cycles
                        if not any((c[i], c[i + 1]) in feedback_rel for i in range(len(c) - 1))]
        add("TC-10", "abnormal cycles in plain ordering detected",
            "fail" if plain_cycles else "pass", plain_cycles)
    else:
        for cid, name in (("TC-06", "step order agrees with the declared sequence"),
                          ("TC-07", "parallel branches are not serialised"),
                          ("TC-08", "split / merge / conditional structure preserved"),
                          ("TC-09", "legitimate feedback/recycle loops retained"),
                          ("TC-10", "abnormal cycles in plain ordering detected")):
            add(cid, name, "not_applicable", note="no steps in this model")

    # 11 numbers and units agree with the source
    value_issues = [
        {"owner_kind": r["owner_kind"], "owner": r["owner"], "param": r.get("param"),
         "value": r.get("value"), "reason": r.get("reason")}
        for r in parameter_audit
        if r.get("status") == "unsupported" and not str(r.get("reason") or "").startswith("unit ")
    ]
    add("TC-11", "entity and step parameter values match the cited source",
        "fail" if value_issues else "pass", value_issues,
        note="fail-closed: an unsupported or evidence-free declared parameter blocks a complete result")

    # 12 no unsupported new scientific relations
    unsupported = [s for s in support if s["support"] in ("unsupported", "conflict")]
    add("TC-12", "no scientific relation without support", "fail" if unsupported else "pass", unsupported)

    # 13 legend matches the relation types actually drawn
    legend = (spec.get("constraints") or {}).get("legend_types")
    types_present = sorted({r.get("type") for r in spec["relations"]})
    legend_findings = []
    if legend is not None:
        missing = [t for t in types_present if t not in legend]
        extra = [t for t in legend if t not in types_present]
        if missing or extra:
            legend_findings.append({"missing_in_legend": missing, "legend_without_use": extra})
    add("TC-13", "legend matches the drawn relation types", "warn" if legend_findings else "pass",
        legend_findings, note="legend is generated from the model at render time; this check compares any declared legend")

    # 14 key elements carry valid evidence
    no_ev = {"entities": [e["id"] for e in spec["entities"] if not e.get("evidence")],
             "relations": [r["id"] for r in spec["relations"] if not r.get("evidence")],
             "steps": [s["id"] for s in spec["steps"] if not s.get("evidence")]}
    add("TC-14", "key elements carry evidence references",
        "warn" if any(no_ev.values()) else "pass", no_ev)

    # 15 conflicts and gaps are stated
    unc_subjects = {u.get("subject") for u in spec["uncertainties"]}
    unknown_nodes = {n for r in spec["relations"] for n in (r.get("from"), r.get("to"))}
    dangling_unc = [u for u in spec["uncertainties"] if u.get("subject") not in unknown_nodes | set(idx["entities"])]
    conflict_rel = [s["relation"] for s in support if s["support"] == "conflict"]
    unstated_conflict = [r for r in conflict_rel if r not in unc_subjects]
    findings = {"uncertainties_not_anchored": dangling_unc, "conflicts_without_note": unstated_conflict}
    add("TC-15", "conflicts and gaps are explicitly stated",
        "warn" if (dangling_unc or unstated_conflict) else "pass", findings)

    # 16 units stay bound to their numeric values in the cited source
    unit_issues = [
        {"owner_kind": r["owner_kind"], "owner": r["owner"], "param": r.get("param"),
         "value": r.get("value"), "reason": r.get("reason")}
        for r in parameter_audit
        if str(r.get("reason") or "").startswith("unit ")
    ]
    add("TC-16", "units are bound to their values in the cited source",
        "fail" if unit_issues else "pass", unit_issues,
        note="fail-closed: checks textual co-occurrence of each declared number-unit pair; scientific validity remains an Agent judgment")

    statuses = [c["status"] for c in checks]
    summary = {
        "total": len(checks),
        "pass": statuses.count("pass"),
        "warn": statuses.count("warn"),
        "fail": statuses.count("fail"),
        "not_applicable": statuses.count("not_applicable"),
        "support_states": {s: sum(1 for x in support if x["support"] == s) for s in SUPPORT_STATES},
        "evidence_existence_failures": [k for k, v in existence.items() if not v.get("exists")],
        "verdict": "fail" if "fail" in statuses else ("warn" if "warn" in statuses else "pass"),
    }
    total_params = len(parameter_audit)
    passed_params = sum(1 for r in parameter_audit if r.get("status") == "pass")
    return {"schema": "sciworkflow/topology-validation/v3", "checks": checks,
            "evidence_existence": existence, "relation_support": support,
            "relation_reviews": relation_reviews,
            "parameter_audit": {
                "schema": "sciworkflow/parameter-audit/v2",
                "total": total_params,
                "pass": passed_params,
                "unsupported": total_params - passed_params,
                "completeness_ratio": round(passed_params / total_params, 4) if total_params else 1.0,
                "gate": "pass" if passed_params == total_params else "blocked",
                "records": parameter_audit,
                "policy": "fail-closed textual value/unit provenance check; not a substitute for scientific review",
            },
            "review_policy": "two-round review: structured relation review is recorded separately from topology checks",
            "summary": summary}


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Validate scientific relations and topology.")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--source-index", required=True)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    spec = sm.normalize(sm.load(args.spec))
    with open(args.source_index, "r", encoding="utf-8") as fh:
        src = json.load(fh)
    result = run_checks(spec, src, spec.get("constraints") or {})
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0 if result["summary"]["verdict"] != "fail" else 3


if __name__ == "__main__":
    raise SystemExit(main())
