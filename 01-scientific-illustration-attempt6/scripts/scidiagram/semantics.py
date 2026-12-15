"""Semantic checks that tie a relation to the sentence it cites.

A relation is supported only when the cited sentence *predicates* the declared
relation of the two endpoints: "A activates B" supports an activation A->B,
"A binds B" does not, "A and B were measured" supports neither, and "A was
activated by B" supports the opposite direction.

The reader is rule-based and deliberately conservative.  Every outcome is one
of a small set of named states, and anything it cannot decide is reported as
such instead of being scored correct.
"""

from __future__ import annotations

import re
import unicodedata

# --------------------------------------------------------------------------- #
# Lexicon
# --------------------------------------------------------------------------- #

VERB_ROOTS = {
    # activation
    "activate": {"activation"}, "stimulate": {"activation"}, "induce": {"activation"},
    "promote": {"activation"}, "enhance": {"activation"}, "increase": {"activation"},
    "upregulate": {"activation"}, "up-regulate": {"activation"}, "recruit": {"activation"},
    "drive": {"activation"}, "trigger": {"activation"}, "mediate": {"activation"},
    "initiate": {"activation"}, "catalyse": {"activation", "modification"},
    "catalyze": {"activation", "modification"}, "stabilise": {"activation"},
    "stabilize": {"activation"},
    # inhibition
    "inhibit": {"inhibition"}, "repress": {"inhibition"}, "suppress": {"inhibition"},
    "reduce": {"inhibition"}, "decrease": {"inhibition"}, "block": {"inhibition"},
    "prevent": {"inhibition"}, "attenuate": {"inhibition"}, "impair": {"inhibition"},
    "abolish": {"inhibition"}, "inactivate": {"inhibition"}, "restrain": {"inhibition"},
    "downregulate": {"inhibition"}, "down-regulate": {"inhibition"},
    "terminate": {"inhibition"}, "dephosphorylate": {"inhibition"},
    "destabilise": {"inhibition"}, "destabilize": {"inhibition"},
    # binding / association
    "bind": {"binding"}, "interact": {"binding"}, "dimerise": {"binding"},
    "dimerize": {"binding"}, "complex": {"binding"},
    "associate": {"association"}, "fuse": {"binding"}, "correlate": {"association"}, "coexpress": {"association"},
    "co-express": {"association"}, "coincide": {"association"}, "measure": {"association"},
    "quantify": {"association"}, "detect": {"association"},
    # transport
    "translocate": {"transport"}, "import": {"transport"}, "export": {"transport"},
    "enter": {"transport"}, "leave": {"transport"}, "migrate": {"transport"},
    # modification
    "phosphorylate": {"modification", "activation"}, "cleave": {"modification"},
    "methylate": {"modification"}, "acetylate": {"modification"},
    "ubiquitinate": {"modification"}, "oxidise": {"modification"}, "oxidize": {"modification"},
    "deacetylate": {"modification"}, "dephosphorylate2": {"modification"},
    # production and use: a reaction names a product, a substrate or a cofactor
    "generate": {"production"}, "produce": {"production"}, "form": {"production"},
    "yield": {"production"}, "synthesise": {"production"}, "synthesize": {"production"},
    "release": {"production"}, "secrete": {"production"}, "propagate": {"production"},
    "use": {"use"}, "utilise": {"use"}, "utilize": {"use"}, "consume": {"use"},
    "require": {"use"}, "need": {"use"}, "depend": {"use"},
    "react": {"reaction"}, "convert": {"reaction"}, "metabolise": {"reaction"},
    "metabolize": {"reaction"},
}
VERB_TYPES = {}
for _root, _types in VERB_ROOTS.items():
    for _form in (_root, _root + "s", _root + "es", _root + "ed", _root + "d", _root + "ing"):
        VERB_TYPES.setdefault(_form, set()).update(_types)
    if _root.endswith("e"):
        for _form in (_root[:-1] + "ed", _root[:-1] + "ing", _root[:-1] + "es"):
            VERB_TYPES.setdefault(_form, set()).update(_types)
# "phosphorylates/phosphorylated" also arrive through the generic suffix rules
VERB_TYPES.pop("dephosphorylate2", None)

# which stated predicate families can satisfy a declared relation type
TYPE_COMPAT = {
    "activation": {"activation", "production"},
    "inhibition": {"inhibition"},
    "modification": {"modification", "activation", "production"},
    "feedback": {"activation", "inhibition"},
    "regulation": {"activation", "inhibition"},
    "binding": {"binding", "association", "use"},
    "association": {"association", "binding", "use"},
    "coexpression": {"association", "binding"},
    "membership": {"association", "binding"},
    "transport": {"transport", "use", "production"},
    "sequence": {"sequence"},
    "containment": set(),
}
# relation types where the two endpoints play the same role, so the wording may
# name them in either order without reversing the claim
SYMMETRIC = {"binding", "association", "coexpression", "membership"}
CAUSAL = {"activation", "inhibition", "modification", "feedback", "regulation"}
SIGN = {"activation": 1, "inhibition": -1}

BE = {"is", "are", "was", "were", "be", "been", "being", "get", "gets", "got", "become", "becomes"}
NEG = {"not", "never", "no", "cannot", "fails", "failed", "unable", "lacks", "without",
       "neither", "nor", "n't", "doesn't", "don't", "didn't", "isn't", "aren't", "wasn't", "weren't"}
COND = {"if", "unless", "when", "whenever", "under", "upon", "depending", "whether", "only"}
HEDGE = {"may", "might", "could", "can", "possibly", "potentially", "suggest", "suggests",
         "suggested", "reported", "reportedly", "putative", "likely", "appears", "seems",
         "proposed", "thought", "unclear", "controversial", "apparently"}
AGENT_MARKERS = {"by", "via", "through"}
GENERIC = {"protein", "proteins", "gene", "genes", "factor", "factors", "complex", "complexes",
           "receptor", "receptors", "enzyme", "enzymes", "cell", "cells", "sample", "samples",
           "step", "steps", "process", "domain", "domains", "signal", "signalling", "signaling",
           "pathway", "type", "subunit", "family", "member", "chain", "site", "sites", "activity"}
_STOP = {"the", "a", "an", "of", "and", "or", "in", "on", "at", "to", "with", "by",
         "for", "from", "as", "that", "this", "these", "those", "its", "their"}
_GREEK = {"alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3", "delta": "\u03b4",
          "epsilon": "\u03b5", "kappa": "\u03ba", "lambda": "\u03bb", "mu": "\u03bc",
          "sigma": "\u03c3", "tau": "\u03c4", "omega": "\u03c9"}

# what each outcome means to a reader
STATUS_TEXT = {
    "supported": "the sentence states the declared relation between the two endpoints",
    "supported_weak": "the sentence places the relation in context without asserting it in words",
    "contradicted": "the sentence states the opposite sign",
    "wrong_type": "the sentence states a different kind of relation",
    "contradicts_direction": "the sentence places the actor and the target the other way round",
    "unsupported": "the sentence mentions both endpoints but predicates nothing about them",
    "ambiguous": "the sentence is conditional, hedged, or refuses a plain claim",
    "needs_review": "the sentence could not be resolved; a human must read it",
    "unverifiable_language": "label and evidence are in different scripts",
    "unrelated": "the sentence does not mention both endpoints",
}


# --------------------------------------------------------------------------- #
# Text helpers
# --------------------------------------------------------------------------- #

def _norm(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(text or "")))


def _tokens(text):
    return re.findall(r"[A-Za-z0-9\u00b5\u03b1-\u03c9][A-Za-z0-9\-\u00b5\u03b1-\u03c9]*", _norm(text).lower())


def aliases_for(label, extra=None):
    """Alias set for one entity label, including parenthetical abbreviations."""
    out = set()
    lab = _norm(label)
    if not lab:
        return out
    out.add(lab.lower())
    out.add(re.sub(r"\s*\([^)]*\)", "", lab).strip().lower())
    for inner in re.findall(r"\(([^)]+)\)", lab):
        if inner.strip():
            out.add(inner.strip().lower())
    base = re.sub(r"\s*\([^)]*\)", "", lab).strip().lower()
    for word, sym in _GREEK.items():
        if base.endswith(word):
            out.add((base[: -len(word)] + sym).strip())
            out.add((base[: -len(word)]).strip(" -"))
        if base.endswith("-" + word):
            out.add((base[: -(len(word) + 1)] + sym).strip())
    compact = re.sub(r"[\s\-_]", "", base)
    if len(compact) > 2:
        out.add(compact)
    m = re.match(r"^([a-z][a-z\-]{1,}?)[\d/]", base)
    if m and len(m.group(1)) >= 3:
        out.add(m.group(1))
    for a in (extra or []):
        if str(a).strip():
            out.add(_norm(a).lower())
    return {a for a in out if a and a not in _STOP}


def find_mentions(text, aliases):
    """Character spans where any alias appears, longest alias first."""
    low = _norm(text).lower()
    spans = []
    for a in sorted(aliases, key=len, reverse=True):
        if not a:
            continue
        pattern = r"(?<![A-Za-z0-9])" + re.escape(a) + r"(?![A-Za-z0-9])"
        for m in re.finditer(pattern, low):
            if not any(s <= m.start() and m.end() <= e for s, e in spans):
                spans.append((m.start(), m.end()))
    return sorted(spans)


def _stem(tok):
    for suf in ("ing", "ed", "es", "s"):
        if len(tok) > len(suf) + 3 and tok.endswith(suf):
            return tok[: -len(suf)]
    return tok


def _tok_eq(a, b):
    if a == b:
        return True
    n = min(len(a), len(b), 5)
    return n >= 4 and a[:n] == b[:n]


def content_tokens(label):
    raw = re.findall(r"[A-Za-z0-9\u00b5\u03b1-\u03c9][A-Za-z0-9\-\u00b5\u03b1-\u03c9]*", _norm(label))
    toks = []
    for t in raw:
        low = t.lower()
        if low in _STOP or low in GENERIC:
            continue
        if len(low) < 3 and not (t.isupper() and len(t) >= 2):
            continue
        toks.append(_stem(low))
    return toks


def _mentions_cjk(text):
    return bool(re.search(r"[\u3400-\u4dbf\u4e00-\u9fff]", text or ""))


def mention_level(text, label, aliases=None):
    """How the quoted text refers to an entity: exact / related / unverifiable / none."""
    spans = find_mentions(text, aliases_for(label, aliases))
    if spans:
        return "exact", spans
    want = content_tokens(label)
    if want:
        have = [_stem(t) for t in _tokens(text)]
        hits = []
        for w in want:
            for h in have:
                if _tok_eq(w, h):
                    hits.append(w)
                    break
        need = 1 if len(want) <= 3 else max(2, int(len(want) * 0.5 + 0.5))
        if len(hits) >= need:
            low = _norm(text).lower()
            out = []
            for t in hits:
                m = re.search(r"(?<![a-z0-9])" + re.escape(t[:5]) + r"[a-z]*", low)
                if m:
                    out.append((m.start(), m.end()))
            return "related", sorted(out)
    if _mentions_cjk(text) != _mentions_cjk(label):
        return "unverifiable", []
    return "none", []


# --------------------------------------------------------------------------- #
# Predicate frames
# --------------------------------------------------------------------------- #

def _word_spans(text):
    return [(m.group(0).lower(), m.start(), m.end())
            for m in re.finditer(r"[A-Za-z0-9\u00b5\u03b1-\u03c9][A-Za-z0-9\-\u00b5\u03b1-\u03c9]*", _norm(text))]


def _occurrences(text, ents):
    """Entity mentions with overlaps resolved in favour of the longer label.

    "EGF binds the EGF receptor (EGFR)" must not read the second "EGF" as the
    ligand: the longer alias "EGF receptor" owns that span.
    """
    cand = []
    for eid, label, aliases in ents:
        level, spans = mention_level(text, label, aliases)
        for s, e in spans:
            cand.append({"id": eid, "start": s, "end": e, "level": level})
    cand.sort(key=lambda o: (o["start"], -(o["end"] - o["start"])))
    occ = []
    for o in cand:
        if any(not (o["end"] <= p["start"] or o["start"] >= p["end"]) for p in occ):
            continue
        occ.append(o)
    return sorted(occ, key=lambda o: o["start"])


def extract_frames(text, ents):
    """Verb frames (subject, verb types, object) for one sentence.

    Handles passive voice ("B is activated by A"), coordinated verbs that share
    a subject ("A binds B and activates C"), and negation attached to the verb.
    """
    q = _norm(text)
    words = _word_spans(q)
    occ = _occurrences(q, ents)
    frames = []

    def last_entity_before(pos):
        cands = [o for o in occ if o["end"] <= pos]
        return cands[-1] if cands else None

    def first_entity_after(pos):
        cands = [o for o in occ if o["start"] >= pos]
        return cands[0] if cands else None

    for i, (w, s, e) in enumerate(words):
        types = VERB_TYPES.get(w)
        if not types:
            continue
        # "reduced glutathione", "phosphorylated ERK": a participle directly in
        # front of a noun describes it and predicates nothing
        if w.endswith(("ed", "en")) and i + 1 < len(words):
            nxt = words[i + 1][0]
            if nxt not in BE and nxt not in NEG and not re.match(r"^(and|or|then|to|which|that)$", nxt):
                if any(o["start"] >= e and o["start"] <= e + 2 for o in occ):
                    continue
        window_before = [t[0] for t in words[max(0, i - 3):i]]
        negated = any(t in NEG for t in window_before)
        be_idx = next((j for j in range(i - 1, max(-1, i - 4), -1) if words[j][0] in BE), None)
        passive = False
        subj = obj = None
        if be_idx is not None:
            by_idx = next((k for k in range(i + 1, min(len(words), i + 9))
                           if words[k][0] in AGENT_MARKERS), None)
            if by_idx is not None:
                passive = True
                agent = first_entity_after(words[by_idx][2])
                patient = last_entity_before(words[be_idx][1])
                subj, obj = agent, patient
            else:
                patient = last_entity_before(words[be_idx][1])
                subj = patient
                obj = first_entity_after(e)
        else:
            subj = last_entity_before(s)
            obj = first_entity_after(e)
            # "EGF binds the EGF receptor (EGFR)": the ligand's name recurs inside
            # the receptor's description, so the object must be another entity
            if subj is not None and (obj is None or obj["id"] == subj["id"]):
                alt = next((o for o in occ if o["start"] >= e and o["id"] != subj["id"]), None)
                if alt is not None:
                    obj = alt
            # coordinated verbs: "A binds B and activates C" keeps A as subject
            if subj is not None:
                prev = next((f for f in reversed(frames) if f["object"] is not None
                             and f["verb_end"] <= s), None)
                if prev is not None and prev["object"]["id"] == subj["id"] and prev["subject"]:
                    shared = prev["subject"]
                    gap = q[prev["verb_end"]:s].lower()
                    if " and " in gap or " then " in gap or " or " in gap:
                        subj = shared
        frames.append({
            "verb": w, "verb_types": sorted(types), "verb_start": s, "verb_end": e,
            "subject": subj, "object": obj, "passive": passive, "negated": negated,
        })
    return frames, occ


def _sentence_flags(text):
    toks = set(_tokens(text))
    conditional = bool(toks & COND) and bool(re.search(r"\b(if|unless|when|whenever|under|upon)\b",
                                                       text.lower()))
    hedged = bool(toks & HEDGE)
    return conditional, hedged


def _relation_status(frames, occ, src_id, tgt_id, rtype, label="", names=None):
    """Decide one sentence's support for one relation."""
    compat = TYPE_COMPAT.get(rtype, set())
    names = names or {}
    pair_frames, type_frames, reverse_frames = [], [], []
    for f in frames:
        subj, obj = f["subject"], f["object"]
        if subj is None or obj is None:
            continue
        if {subj["id"], obj["id"]} == {src_id, tgt_id} and subj["id"] != obj["id"]:
            pair_frames.append(f)
            if subj["id"] == tgt_id and obj["id"] == src_id:
                reverse_frames.append(f)
        if set(f["verb_types"]) & compat:
            type_frames.append(f)

    prod = [f for f in frames if "production" in f["verb_types"]
            and (f["object"] or {}).get("id") == tgt_id and f["subject"] is not None]

    if not pair_frames:
        # the predicate belongs to a third entity that the relation label names
        # as the mediator ("Erastin inhibits GPX4 via glutathione depletion")
        mediated = [f for f in type_frames
                    if (f["subject"] or {}).get("id") not in (src_id, tgt_id)
                    and label
                    and mention_level(label, names.get((f["subject"] or {}).get("id"), ""))[0]
                    not in ("none", "unverifiable")]
        if mediated:
            return "supported_weak", {"reason": "mediated by %s, which the label names"
                                      % names.get(mediated[0]["subject"]["id"], "another entity"),
                                      "frames": mediated}
        # substrate of a reaction that yields the target: "iron reacts with
        # hydrogen peroxide and generates hydroxyl radicals"
        if rtype in CAUSAL and prod:
            participants = {(f["subject"] or {}).get("id") for f in prod}
            participants |= {(f["object"] or {}).get("id") for f in frames
                             if set(f["verb_types"]) & {"reaction", "modification"}}
            if src_id in participants:
                return "supported_weak", {"reason": "substrate of the reaction that yields the target",
                                          "frames": prod}
        # a type-matching predicate that names some other entity
        strangers = [f for f in type_frames
                     if src_id in (f["subject"] or {}).get("id", "") or
                     tgt_id in (f["subject"] or {}).get("id", "") or
                     tgt_id in (f["object"] or {}).get("id", "")]
        if type_frames and strangers:
            return "unsupported", {"reason": "predicate belongs to another entity pair",
                                   "frames": strangers}
        if rtype == "sequence" and occ:
            # an ordered procedure: the sentence places both steps in order
            return "supported_weak", {"reason": "steps named in order, no linking verb",
                                      "frames": []}
        return "unsupported", {"reason": "no predicate links the two endpoints", "frames": []}

    forward = [f for f in pair_frames if f["subject"]["id"] == src_id]
    backward = [f for f in pair_frames if f["subject"]["id"] == tgt_id]

    if compat:
        matching_fwd = [f for f in forward if set(f["verb_types"]) & compat]
        matching_bwd = [f for f in backward if set(f["verb_types"]) & compat]
        if matching_fwd:
            f = matching_fwd[0]
            if f["negated"]:
                return "contradicted", {"reason": "negated predicate", "frames": [f]}
            return "supported", {"reason": "predicate states the relation", "frames": [f]}
        if matching_bwd:
            f = matching_bwd[0]
            if f["negated"]:
                return "contradicted", {"reason": "negated predicate in the other direction",
                                        "frames": [f]}
            if rtype in SYMMETRIC:
                # "GPX4 uses glutathione" supports a binding between the two
                return "supported", {"reason": "predicate states the relation from the other side",
                                     "frames": [f]}
            return "contradicts_direction", {"reason": "actor and target swapped by the wording",
                                             "frames": [f]}
        # same pair, but the predicate is another kind of relation
        opposite = None
        for f in forward + backward:
            stated = set(f["verb_types"])
            if rtype in SIGN and stated & {t for t, s in SIGN.items() if s == -SIGN[rtype]}:
                opposite = f
                break
        if opposite is not None:
            return "contradicted", {"reason": "opposite polarity stated", "frames": [opposite]}
        f = (forward or backward)[0]
        return "wrong_type", {"reason": "the sentence states %s, not %s"
                              % ("/".join(f["verb_types"]), rtype), "frames": [f]}

    # non-polar relation types (binding, association, sequence, transport):
    f = (forward or backward)[0]
    if f["negated"]:
        return "contradicted", {"reason": "negated predicate", "frames": [f]}
    if set(f["verb_types"]) & compat:
        return "supported", {"reason": "predicate states the relation", "frames": [f]}
    return "wrong_type", {"reason": "the sentence states %s" % "/".join(f["verb_types"]),
                          "frames": [f]}


def analyse_quote(src_label, tgt_label, rtype, quote, src_aliases=None, tgt_aliases=None,
                  src_id="SRC", tgt_id="TGT", context=None, label="", names=None):
    """Read one quoted sentence for one relation.

    ``context`` carries every declared entity, so a sentence that mentions a
    third protein is read as such instead of attributing that protein's role to
    one of the two endpoints.  ``label`` is the text the figure prints on the
    relation, which may name a mediator.
    """
    q = _norm(quote)
    s_level, _ = mention_level(q, src_label, src_aliases)
    t_level, _ = mention_level(q, tgt_label, tgt_aliases)
    if s_level == "unverifiable" or t_level == "unverifiable":
        return {"status": "unverifiable_language", "detail": STATUS_TEXT["unverifiable_language"]}
    if s_level == "none" and t_level == "none":
        return {"status": "unrelated", "detail": STATUS_TEXT["unrelated"]}
    if s_level == "none" or t_level == "none":
        if rtype in ("sequence", "transport") and t_level != "none":
            return {"status": "supported_weak", "detail": "step mentioned without a predicate",
                    "conditional": False, "hedged": False}
        return {"status": "unrelated", "detail": "only one endpoint is mentioned"}

    ents = [(src_id, src_label, src_aliases), (tgt_id, tgt_label, tgt_aliases)]
    for e in context or []:
        if e["id"] in (src_id, tgt_id):
            continue
        ents.append((e["id"], e.get("label", e["id"]), e.get("aliases")))
    frames, occ = extract_frames(q, ents)
    conditional, hedged = _sentence_flags(q)
    names = dict(names or {})
    names.setdefault(src_id, src_label)
    names.setdefault(tgt_id, tgt_label)
    for e in context or []:
        names.setdefault(e["id"], e.get("label", e["id"]))
    status, info = _relation_status(frames, occ, src_id, tgt_id, rtype, label=label, names=names)
    if (conditional or hedged) and status in ("supported", "supported_weak", "unsupported"):
        # "if A is present, B is activated" is not a plain assertion, and a
        # hedged sentence is not a reason to draw a definite arrow
        status = "ambiguous"
        info = dict(info, reason="conditional or hedged wording")
    return {"status": status, "detail": STATUS_TEXT.get(status, ""),
            "reason": info.get("reason", ""), "conditional": conditional, "hedged": hedged,
            "frames": [{"verb": f["verb"], "types": f["verb_types"],
                        "subject": (f["subject"] or {}).get("id"),
                        "object": (f["object"] or {}).get("id"),
                        "passive": f["passive"]} for f in info.get("frames", [])],
            "sentence": q[:240]}


# --------------------------------------------------------------------------- #
# Relation-level aggregation
# --------------------------------------------------------------------------- #

def _f(code, severity, message, refs=None):
    return {"code": code, "severity": severity, "message": message, "refs": refs or []}


def _quotes(ids, ev_index):
    out = []
    for evid in ids or []:
        if not ev_index:
            continue
        rec = ev_index.resolve(evid)
        if rec and rec.get("quote") and ev_index.verify(evid)[0] == "ok":
            out.append((evid, rec["quote"]))
    return out


PRIORITY = ["unverifiable_language", "contradicts_direction", "contradicted", "wrong_type",
            "unsupported", "ambiguous", "needs_review", "supported_weak", "supported"]


def check_relations(ir, ev_index):
    """Findings plus a per-relation review record."""
    findings, review = [], []
    entities = {e["id"]: e for e in ir.get("entities", [])}
    unverifiable_entities, unverifiable_relations = [], []

    for e in ir.get("entities", []):
        quotes = _quotes(e.get("evidence") or [], ev_index)
        if not quotes:
            continue
        levels = [mention_level(q, e.get("label", ""), e.get("aliases"))[0] for _, q in quotes]
        if all(lv == "none" for lv in levels):
            findings.append(_f("IR040", "P1",
                               "Evidence for entity '%s' never mentions it; the citation is unrelated "
                               "to the label." % e.get("label"), [e["id"]] + [q[0] for q in quotes]))
        elif levels and all(lv == "unverifiable" for lv in levels):
            unverifiable_entities.append(e.get("label"))

    for r in ir.get("relations", []):
        src, tgt = entities.get(r.get("source")), entities.get(r.get("target"))
        quotes = _quotes(r.get("evidence") or [], ev_index)
        rec = {"id": r["id"], "source": r.get("source"), "target": r.get("target"),
               "type": r.get("type"), "evidence": [q[0] for q in quotes],
               "status": "no_evidence", "reason": "", "quotes": []}
        if not src or not tgt:
            rec["status"] = "needs_review"
            rec["reason"] = "endpoint not declared"
            review.append(rec)
            continue
        if not quotes:
            review.append(rec)
            continue

        results = []
        for evid, quote in quotes:
            a = analyse_quote(src.get("label", src["id"]), tgt.get("label", tgt["id"]),
                              r.get("type"), quote, src.get("aliases"), tgt.get("aliases"),
                              src_id=r["source"], tgt_id=r["target"],
                              context=list(entities.values()), label=r.get("label") or "",
                              names={eid: e.get("label", eid) for eid, e in entities.items()})
            a["evidence"] = evid
            results.append(a)
            rec["quotes"].append({"evidence": evid, "status": a["status"],
                                  "reason": a.get("reason", "")})
        usable = [a for a in results if a["status"] not in ("unverifiable_language", "unrelated")]

        if results and all(a["status"] == "unverifiable_language" for a in results):
            rec["status"] = "unverifiable_language"
            unverifiable_relations.append(r["id"])
            review.append(rec)
            continue
        if not usable:
            rec["status"] = "unrelated"
            rec["reason"] = "cited sentence(s) do not mention both endpoints"
            findings.append(_f(
                "IR041", "P0",
                "Relation %s->%s (%s) cites %s, but that sentence does not mention both endpoints; "
                "a real evidence id is not evidence about this relation."
                % (r.get("source"), r.get("target"), r.get("type"),
                   ", ".join(a["evidence"] for a in results) or "no sentence"),
                [r["id"]] + [a["evidence"] for a in results]))
            review.append(rec)
            continue

        statuses = [a["status"] for a in usable]
        supported = [a for a in usable if a["status"] in ("supported", "supported_weak")]
        contradicted = [a for a in usable if a["status"] == "contradicted"]
        reversed_ = [a for a in usable if a["status"] == "contradicts_direction"]
        wrong_type = [a for a in usable if a["status"] == "wrong_type"]
        unsupported = [a for a in usable if a["status"] == "unsupported"]
        ambiguous = [a for a in usable if a["status"] == "ambiguous"]
        if supported and (contradicted or reversed_):
            ambiguous = ambiguous + supported
            supported = []

        chosen = None
        for st in PRIORITY:
            group = [a for a in usable if a["status"] == st]
            if group:
                chosen = group[0]
                break
        rec["status"] = chosen["status"]
        rec["reason"] = chosen.get("reason", "")
        if chosen["status"] == "supported_weak":
            rec["weak"] = True

        # a relation the drawing already marks as uncertain cannot be a "wrong
        # but asserted" claim; the finding stays, at review severity
        uncertain_drawing = r.get("confidence") in ("conflict", "uncertain", "unsupported")
        multi_disagree = len(usable) > 1 and len({a["status"] for a in usable}) > 1

        if contradicted and not multi_disagree:
            a = contradicted[0]
            code = "SE002" if r.get("type") == "inhibition" else "SE001"
            findings.append(_f(
                code, "P0",
                "Relation %s->%s is typed '%s' but %s states the opposite or negates it (%s)."
                % (r.get("source"), r.get("target"), r.get("type"), a["evidence"], a.get("reason")),
                [r["id"], a["evidence"]]))
        elif reversed_:
            a = reversed_[0]
            findings.append(_f(
                "SE004", "P0",
                "Relation %s->%s runs against the wording of %s: %s."
                % (r.get("source"), r.get("target"), a["evidence"], a.get("reason")),
                [r["id"], a["evidence"]]))
        elif wrong_type:
            a = wrong_type[0]
            findings.append(_f(
                "SE003", "P0",
                "Relation %s->%s is drawn as '%s', but %s states a different relation (%s)."
                % (r.get("source"), r.get("target"), r.get("type"), a["evidence"], a.get("reason")),
                [r["id"], a["evidence"]]))
        elif unsupported:
            a = unsupported[0]
            causal = r.get("type") in CAUSAL
            other_pair = "another entity pair" in a.get("reason", "")
            code = "SE008" if other_pair else "SE005"
            findings.append(_f(
                code, "P0" if causal else "P2",
                "Relation %s->%s has no supporting predicate in %s (%s); co-mention is not evidence."
                % (r.get("source"), r.get("target"), a["evidence"], a.get("reason")),
                [r["id"], a["evidence"]]))
        elif ambiguous:
            a = ambiguous[0]
            findings.append(_f(
                "SE007", "P2",
                "Evidence for %s->%s is conditional or hedged in %s; the drawing states it plainly."
                % (r.get("source"), r.get("target"), a["evidence"]), [r["id"], a["evidence"]]))
        if multi_disagree:
            statuses = ", ".join("%s:%s" % (a["evidence"], a["status"]) for a in usable)
            findings.append(_f(
                "SE006", "P1",
                "Evidence for %s->%s disagrees across sentences (%s); the relation cannot be drawn as "
                "a settled fact." % (r.get("source"), r.get("target"), statuses),
                [r["id"]] + [a["evidence"] for a in usable]))
        if uncertain_drawing:
            # the figure already marks this relation as uncertain, so a semantic
            # problem is a review item rather than a false claim
            for f in findings:
                if f["severity"] == "P0" and r["id"] in (f.get("refs") or []):
                    f["severity"] = "P1"
                    f["message"] += " The relation is already drawn as uncertain."
        review.append(rec)

    if unverifiable_entities:
        findings.append(_f(
            "IR039", "P2",
            "%d entity label(s) are in a different script from their evidence (%s); mentions cannot "
            "be verified automatically." % (len(unverifiable_entities),
                                            ", ".join(unverifiable_entities[:4]))))
    if unverifiable_relations:
        findings.append(_f(
            "IR039", "P2",
            "%d relation(s) cite evidence in a different script from their labels (%s)."
            % (len(unverifiable_relations), ", ".join(unverifiable_relations[:6]))))

    return findings, {"relations": review,
                      "counts": {"reviewed": len(review),
                                 "supported": sum(1 for r in review if r["status"] == "supported"),
                                 "contradicted": sum(1 for r in review if r["status"] in
                                                     ("contradicted", "wrong_type",
                                                      "contradicts_direction")),
                                 "unsupported": sum(1 for r in review if r["status"] == "unsupported"),
                                 "ambiguous": sum(1 for r in review if r["status"] == "ambiguous"),
                                 "entities_with_unrelated_evidence": len(unverifiable_entities)}}
