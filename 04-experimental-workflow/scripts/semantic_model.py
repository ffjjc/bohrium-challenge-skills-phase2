#!/usr/bin/env python3
"""semantic_model.py — the internal, contract-independent semantic model.

The model is deliberately *not* the official result contract. The agent fills it
from the real materials; the scripts validate, lay out, render and check it. A
constrained declarative form (SWD, SciWorkflow Declaration) is also supported so
that a deterministic extractor can build the same model from structured blocks.
"""
from __future__ import annotations

import json
import os
import re

RELATION_TYPES = [
    "material_flow", "energy_flow", "signal_flow", "assembly", "spatial_relation",
    "temporal_order", "dependency", "conditional_branch", "feedback", "recycle",
    "undirected_connection", "unknown",
]
DIRECTED_TYPES = {"material_flow", "energy_flow", "signal_flow", "temporal_order", "dependency",
                  "conditional_branch", "feedback", "recycle"}
DIAGRAM_TYPES = {"apparatus", "workflow", "roadmap", "edit", "auto"}

REQUIRED = {
    "entity": ["id", "name"],
    "port": ["id", "entity"],
    "relation": ["id", "type"],
    "step": ["id", "name"],
    "group": ["id", "name"],
}


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return [v]


def load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def normalize(spec: dict) -> dict:
    spec = dict(spec or {})
    spec.setdefault("schema", "sciworkflow/semantic-spec/v1")
    spec.setdefault("diagram_type", "auto")
    spec["entities"] = [dict(e) for e in _as_list(spec.get("entities"))]
    spec["ports"] = [dict(p) for p in _as_list(spec.get("ports"))]
    spec["relations"] = [dict(r) for r in _as_list(spec.get("relations"))]
    spec["steps"] = [dict(s) for s in _as_list(spec.get("steps"))]
    spec["groups"] = [dict(g) for g in _as_list(spec.get("groups"))]
    spec["uncertainties"] = [dict(u) for u in _as_list(spec.get("uncertainties"))]
    spec["changes"] = [dict(c) for c in _as_list(spec.get("changes"))]
    for e in spec["entities"]:
        e["evidence"] = _as_list(e.get("evidence"))
        e.setdefault("category", "generic")
        e.setdefault("params", {})
    for p in spec["ports"]:
        p["evidence"] = _as_list(p.get("evidence"))
        p.setdefault("role", "bidirectional")
    for r in spec["relations"]:
        r["evidence"] = _as_list(r.get("evidence"))
        r.setdefault("direction", "forward")
        r.setdefault("label", "")
    for s in spec["steps"]:
        s["evidence"] = _as_list(s.get("evidence"))
        s.setdefault("next", _as_list(s.get("next")))
    return spec


def index(spec: dict) -> dict:
    return {
        "entities": {e["id"]: e for e in spec["entities"] if e.get("id")},
        "ports": {p["id"]: p for p in spec["ports"] if p.get("id")},
        "relations": {r["id"]: r for r in spec["relations"] if r.get("id")},
        "steps": {s["id"]: s for s in spec["steps"] if s.get("id")},
        "groups": {g["id"]: g for g in spec["groups"] if g.get("id")},
    }


def ports_of(spec: dict, entity_id: str) -> list[dict]:
    return [p for p in spec["ports"] if p.get("entity") == entity_id]


def relation_endpoints(spec: dict, rel: dict) -> tuple:
    """Resolve a relation to (from_node_id, to_node_id); a node is a port or an entity.

    'from'/'to' may name a port or an entity. An entity with exactly one port
    resolves to that port; an entity with no ports is kept at entity level (used
    by step and phase models); an entity with several ports is ambiguous and is
    reported instead of guessed.
    """
    idx = index(spec)
    out = []
    for key in ("from", "to"):
        ref = rel.get(key)
        if ref in idx["ports"]:
            out.append(ref)
        elif ref in idx["entities"]:
            ports = ports_of(spec, ref)
            if len(ports) == 1:
                out.append(ports[0]["id"])
            elif not ports:
                out.append(ref)
            else:
                out.append(None)
        elif ref in idx["steps"]:
            out.append(ref)
        else:
            out.append(None)
    return tuple(out)


# --------------------------------------------------------------------------- #
# Constrained declaration parser (SWD)
# --------------------------------------------------------------------------- #
SWD_PATTERNS = {
    "ENTITY": re.compile(r"^ENTITY\s+(?P<id>[^|]+)\|(?P<name>[^|]+)\|(?P<category>[^|]*)(?:\|(?P<rest>.*))?$"),
    "PORT": re.compile(r"^PORT\s+(?P<id>[^|]+)\|(?P<entity>[^|]+)\|(?P<name>[^|]*)\|(?P<role>[^|]*)(?:\|(?P<rest>.*))?$"),
    "REL": re.compile(r"^REL\s+(?P<id>[^|]+)\|(?P<type>[^|]+)\|(?P<frm>[^-|]+)->(?P<to>[^|]+)\|(?P<rest>.*)$"),
    "STEP": re.compile(r"^STEP\s+(?P<id>[^|]+)\|(?P<index>[^|]*)\|(?P<name>[^|]+)\|(?P<rest>.*)$"),
    "GROUP": re.compile(r"^GROUP\s+(?P<id>[^|]+)\|(?P<name>[^|]+)\|(?P<kind>[^|]*)(?:\|(?P<rest>.*))?$"),
    "UNC": re.compile(r"^UNC\s+(?P<id>[^|]+)\|(?P<subject>[^|]+)\|(?P<note>.*)$"),
}


def parse_rest(rest: str | None) -> dict:
    out = {}
    for part in (rest or "").split("|"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        k, v = k.strip(), v.strip()
        if k in ("ev", "evidence"):
            out.setdefault("evidence", []).extend(x.strip() for x in v.split(",") if x.strip())
        elif k == "next":
            out["next"] = [x.strip() for x in v.split(",") if x.strip()]
        elif k in ("label", "group", "symbol", "condition", "branch", "terminate", "basis"):
            out[k] = v
        elif k == "params":
            for pair in v.split(";"):
                if ":" in pair:
                    pk, pv = pair.split(":", 1)
                    out.setdefault("params", {})[pk.strip()] = pv.strip()
    return out


def from_declaration(text: str, case_id: str | None = None) -> dict:
    """Parse SWD blocks (one declaration per line) into a normalized model."""
    spec = {"schema": "sciworkflow/semantic-spec/v1", "case_id": case_id, "diagram_type": "auto",
            "entities": [], "ports": [], "relations": [], "steps": [], "groups": [],
            "uncertainties": [], "changes": [], "extraction": {"format": "swd", "parser": "semantic_model.from_declaration"}}
    unparsed = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head = line.split()[0]
        pat = SWD_PATTERNS.get(head)
        if not pat:
            if head in ("TITLE", "CANVAS", "DIAGRAM"):
                key, _, val = line.partition(" ")
                spec[key.lower()] = val.strip()
                continue
            if head.isupper() and head in ("ENTITY", "PORT", "REL", "STEP", "GROUP", "UNC"):
                unparsed.append(raw)
            else:
                spec["extraction"].setdefault("prose_lines", []).append(raw)
            continue
        m = pat.match(line)
        if not m:
            unparsed.append(raw)
            continue
        d = m.groupdict()
        rest = parse_rest(d.get("rest"))
        if head == "ENTITY":
            spec["entities"].append({"id": d["id"].strip(), "name": d["name"].strip(),
                                     "category": (d.get("category") or "generic").strip() or "generic",
                                     **{k: v for k, v in rest.items() if k in ("group", "symbol", "evidence", "params")}})
        elif head == "PORT":
            spec["ports"].append({"id": d["id"].strip(), "entity": d["entity"].strip(),
                                  "name": (d.get("name") or "").strip() or d["id"].strip(),
                                  "role": (d.get("role") or "bidirectional").strip() or "bidirectional",
                                  **{k: v for k, v in rest.items() if k in ("evidence",)}})
        elif head == "REL":
            rel = {"id": d["id"].strip(), "type": d["type"].strip(),
                   "from": d["frm"].strip(), "to": d["to"].strip(),
                   **{k: v for k, v in rest.items() if k in ("label", "condition", "evidence")}}
            if rest.get("basis"):
                rel["support"] = "supported"
                rel["support_basis"] = rest["basis"]
            spec["relations"].append(rel)
        elif head == "STEP":
            spec["steps"].append({"id": d["id"].strip(), "index": d["index"].strip(),
                                  "name": d["name"].strip(),
                                  **{k: v for k, v in rest.items() if k in ("branch", "next", "evidence", "terminate")}})
        elif head == "GROUP":
            spec["groups"].append({"id": d["id"].strip(), "name": d["name"].strip(),
                                   "kind": (d.get("kind") or "stage").strip() or "stage"})
        elif head == "UNC":
            spec["uncertainties"].append({"id": d["id"].strip(), "subject": d["subject"].strip(),
                                          "note": d["note"].strip()})
    if unparsed:
        spec["extraction"]["unparsed_lines"] = unparsed
    return normalize(spec)


def structural_errors(spec: dict) -> list[dict]:
    errs = []
    if spec.get("diagram_type") not in DIAGRAM_TYPES:
        errs.append({"code": "diagram_type", "detail": spec.get("diagram_type")})
    for kind, fields in REQUIRED.items():
        for item in spec.get(kind + "s", []):
            for f in fields:
                if not item.get(f):
                    errs.append({"code": f"missing_{f}", "kind": kind, "id": item.get("id")})
    for r in spec["relations"]:
        if r.get("type") not in RELATION_TYPES:
            errs.append({"code": "unknown_relation_type", "id": r.get("id"), "type": r.get("type")})
    return errs


def summarize(spec: dict) -> dict:
    from collections import Counter
    return {
        "entities": len(spec["entities"]),
        "ports": len(spec["ports"]),
        "relations": len(spec["relations"]),
        "steps": len(spec["steps"]),
        "groups": len(spec["groups"]),
        "uncertainties": len(spec["uncertainties"]),
        "relation_types": dict(Counter(r.get("type") for r in spec["relations"])),
        "entities_without_evidence": sum(1 for e in spec["entities"] if not e.get("evidence")),
        "relations_without_evidence": sum(1 for r in spec["relations"] if not r.get("evidence")),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Normalize or parse a semantic spec.")
    ap.add_argument("--spec", help="semantic spec JSON")
    ap.add_argument("--declaration", help="SWD text file to parse instead")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    if args.declaration:
        with open(args.declaration, "r", encoding="utf-8") as fh:
            spec = from_declaration(fh.read())
    elif args.spec:
        spec = normalize(load(args.spec))
    else:
        ap.error("provide --spec or --declaration")
        return 2
    payload = {"model": spec, "structural_errors": structural_errors(spec), "summary": summarize(spec)}
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
