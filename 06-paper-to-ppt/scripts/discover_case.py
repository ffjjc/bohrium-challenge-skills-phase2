"""Discover the actual case contract instead of assuming a schema.

The official output_contract may be nested, renamed, or missing. This module
walks the real case.json, records where each recognised concept lives, resolves
input files, and writes a machine-readable contract view plus a manifest.

Nothing is invented: unrecognised keys are reported as unknown, and a missing
contract is reported as missing.
"""

import argparse
import hashlib
import json
import os
import sys

# Concept -> candidate key names (matched case-insensitively, any depth).
ALIASES = {
    "case_id": ["case_id", "caseid", "id", "case"],
    "task": ["task", "task_md", "task_file", "instructions"],
    "paper": ["paper", "paper_pdf", "pdf", "source", "sources", "papers"],
    "template": ["template", "template_pptx", "template_file", "deck_template"],
    "starting_deck": ["starting_deck", "starting_pptx", "existing_deck", "starting_file"],
    "audience": ["audience", "listeners"],
    "language": ["language", "lang"],
    "duration": ["duration", "duration_minutes", "minutes", "time"],
    "slide_count": ["slide_count", "slides", "num_slides", "target_slides"],
    "contract": ["output_contract", "contract", "outputs", "expected_outputs", "result_contract"],
    "required_sections": ["required_sections", "sections", "must_cover"],
    "must_cite": ["must_cite", "required_citations", "citations"],
    "locked": ["locked_elements", "protected", "do_not_modify"],
    "edit": ["edit_instruction", "edit", "existing_slides"],
}


def walk(obj, path=""):
    """Yield (path, key, value) for every dict entry, depth first."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = "%s.%s" % (path, k) if path else k
            yield p, k, v
            for item in walk(v, p):
                yield item
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            p = "%s[%d]" % (path, i)
            for item in walk(v, p):
                yield item


def find_concepts(data):
    found = {}
    for concept, names in ALIASES.items():
        hits = []
        for p, k, v in walk(data):
            if str(k).lower() in names:
                hits.append({"path": p, "key": k, "value_type": type(v).__name__,
                             "preview": v if isinstance(v, (str, int, float, bool)) else None})
        if hits:
            found[concept] = hits
    return found


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def resolve_files(case_dir, data, concepts, contract_path=None):
    """Resolve referenced input files; contract output paths are not inputs."""
    out = []
    refs = []
    for concept in ("paper", "template", "starting_deck"):
        for hit in concepts.get(concept, []):
            value = hit.get("preview")
            if isinstance(value, str):
                refs.append((concept, value))
    for p, k, v in walk(data):
        if contract_path and (p == contract_path or p.startswith(contract_path + ".")):
            continue
        if isinstance(v, str) and v.lower().endswith((".pdf", ".pptx", ".potx", ".docx", ".png", ".jpg", ".csv", ".xlsx")):
            refs.append(("file", v))
    bases = [case_dir, os.path.join(case_dir, "input"),
             os.path.dirname(case_dir), os.path.dirname(os.path.dirname(case_dir))]
    for concept, rel in refs:
        entry = {"concept": concept, "declared": rel}
        if os.path.isabs(rel):
            entry["path"] = os.path.abspath(rel)
            entry["resolved_from"] = "absolute"
        else:
            entry["path"] = os.path.abspath(os.path.join(case_dir, rel))
            for base in bases:
                cand = os.path.abspath(os.path.join(base, rel))
                if os.path.isfile(cand):
                    entry["path"] = cand
                    entry["resolved_from"] = base
                    break
        path = entry["path"]
        entry["exists"] = os.path.isfile(path)
        if entry["exists"]:
            entry["size_bytes"] = os.path.getsize(path)
            entry["sha256"] = sha256(path)
            entry["ext"] = os.path.splitext(path)[1].lower()
        out.append(entry)
    # de-duplicate by absolute path
    seen, uniq = set(), []
    for e in out:
        if e["path"] in seen:
            continue
        seen.add(e["path"])
        uniq.append(e)
    return uniq


def contract_view(contract):
    """Describe a contract recursively without interpreting it as data."""
    if contract is None:
        return {"present": False, "reason": "no output_contract key found in case.json"}
    view = {"present": True, "type": type(contract).__name__, "fields": []}
    if isinstance(contract, dict):
        for k, v in contract.items():
            spec = {"name": k, "declared_type": None, "required": None,
                    "path": None, "item": None, "enum": None, "raw_keys": []}
            if isinstance(v, dict):
                spec["raw_keys"] = sorted(v.keys())
                spec["declared_type"] = v.get("type")
                spec["required"] = v.get("required")
                spec["path"] = v.get("path")
                spec["item"] = v.get("item")
                spec["enum"] = v.get("enum")
            else:
                spec["declared_type"] = type(v).__name__
            view["fields"].append(spec)
    return view


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True, help="path to case.json")
    ap.add_argument("--out", required=True, help="work directory")
    args = ap.parse_args()
    case_dir = os.path.dirname(os.path.abspath(args.case))
    os.makedirs(args.out, exist_ok=True)
    data = json.load(open(args.case, encoding="utf-8"))
    concepts = find_concepts(data)
    contract_hits = concepts.get("contract", [])
    contract = None
    contract_path = None
    if contract_hits:
        scored = []
        for h in contract_hits:
            key = str(h.get("key", "")).lower()
            is_dict = h.get("value_type") == "dict"
            # a real output contract is an object; a file list or a nested id
            # merely sharing a key name must not win.
            if key == "outputs" and not is_dict:
                continue
            if not is_dict and key not in ("output_contract", "contract", "result_contract", "expected_outputs"):
                continue
            score = (10 if is_dict else 0)
            score += {"output_contract": 10, "result_contract": 8, "contract": 6,
                      "expected_outputs": 4, "outputs": 2}.get(key, 0)
            score -= len(h.get("path", "").split("."))
            scored.append((score, h))
        if scored:
            scored.sort(key=lambda x: (-x[0], x[1]["path"]))
            contract_path = scored[0][1]["path"]
    files = resolve_files(case_dir, data, concepts, contract_path)
    if contract_hits:
        node = data
        for part in contract_path.replace("]", "").replace("[", ".").split("."):
            if part == "":
                continue
            if part.isdigit():
                node = node[int(part)]
            else:
                node = node[part]
        contract = node
    result = {
        "schema": "paper2deck/case-contract/v1",
        "case_json": os.path.abspath(args.case),
        "case_dir": case_dir,
        "concepts": concepts,
        "contract_path": contract_path,
        "contract": contract_view(contract),
        "contract_raw": contract,
        "files": files,
        "unknowns": [c for c in ("audience", "duration", "slide_count", "language") if c not in concepts],
    }
    with open(os.path.join(args.out, "case_contract.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "input_manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"case_json": os.path.abspath(args.case), "files": files}, f, ensure_ascii=False, indent=2)
    print(json.dumps({"concepts": list(concepts.keys()), "files": len(files),
                      "contract": bool(contract), "unknowns": result["unknowns"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
