#!/usr/bin/env python3
"""M1 - runtime contract parsing and capability probing.

The official interface example and ``environment/resources.yaml`` were not
obtainable at the time this Skill was written, so the real shape of
``case.json`` is unknown. This module therefore normalises several plausible
shapes instead of assuming one, and records, for every decision it makes,
whether the value came from the case (``observed``), from the task text
(``from_task_text``) or from a heuristic (``heuristic``).

Nothing here asserts an official schema.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sgab_core as core  # noqa: E402

CASE_ID_KEYS = ["case_id", "caseId", "caseID", "id", "case"]
MATERIAL_KEYS = ["materials", "files", "inputs", "resources", "attachments", "assets", "source_files"]
CONTRACT_KEYS = ["output_contract", "outputContract", "deliverables", "outputs", "expected_outputs",
                 "contract", "output_spec", "result_contract", "artifacts_contract"]
TASK_TEXT_KEYS = ["task", "instruction", "instructions", "prompt", "question", "goal", "request", "brief"]
EDIT_KEYS = ["edit_target", "editTarget", "source_svg", "sourceSvg", "input_svg", "target_figure",
             "existing_figure", "figure", "artifact"]
CANVAS_KEYS = ["canvas", "page", "figure_size", "size"]

EDIT_CUES = ["edit", "modify", "revise", "update", "retain", "preserve", "keep the",
             "修改", "编辑", "修订", "更新", "保留", "在原图", "局部"]
GENERATE_CUES = ["generate", "create", "draw", "produce", "design", "make a",
                 "生成", "绘制", "制作", "画出", "新建"]


def _find_first(d, keys):
    for k in keys:
        if isinstance(d, dict) and k in d and d[k] not in (None, "", [], {}):
            return k, d[k]
    return None, None


def _iter_materials(value, base_dir):
    out = []
    if value is None:
        return out
    if isinstance(value, str):
        value = [value]
    if isinstance(value, dict):
        # either {"name": {...}} or a single descriptor
        if any(k in value for k in ("path", "file", "name", "href", "uri")):
            value = [value]
        else:
            value = [dict(v, name=k) if isinstance(v, dict) else {"name": k, "path": v}
                     for k, v in value.items()]
    for item in value:
        if isinstance(item, str):
            path, name, mtype = item, os.path.basename(item), None
        else:
            path = item.get("path") or item.get("file") or item.get("href") or item.get("uri") or item.get("name")
            name = item.get("name") or os.path.basename(str(path or ""))
            mtype = item.get("type") or item.get("mime") or item.get("media_type")
        if not path:
            continue
        sp = core.safe_path(path, base_dir)
        out.append({
            "declared_path": path,
            "resolved_path": sp.get("real") or sp.get("normalized"),
            "normalized_path": sp.get("normalized"),
            "within_root": bool(sp.get("ok")),
            "path_issue": sp.get("reason", ""),
            "has_parent_segment": bool(sp.get("has_parent_segment")),
            "is_symlink": bool(sp.get("is_symlink")),
            "name": name,
            "declared_type": mtype,
            "exists": bool(sp.get("ok")) and os.path.exists(sp.get("real") or ""),
        })
    return out


def _flatten_contract(obj, prefix=""):
    """Turn a contract of unknown shape into a flat field list.

    A field entry that carries a literal scalar is treated as a *definition*
    (a type hint or a requirement), which is recorded but never copied into the
    result as if it were a value.
    """
    fields = []
    if obj is None:
        return fields
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = "%s.%s" % (prefix, k) if prefix else k
            if isinstance(v, (dict, list)):
                fields.append({"path": path, "kind": "container",
                               "value_type": type(v).__name__, "definition": None})
                fields.extend(_flatten_contract(v, path))
            else:
                fields.append({"path": path, "kind": "leaf",
                               "value_type": type(v).__name__,
                               "definition": v})
    elif isinstance(obj, list):
        if all(isinstance(x, str) for x in obj):
            for i, x in enumerate(obj):
                fields.append({"path": "%s[%d]" % (prefix, i), "kind": "leaf",
                               "value_type": "str", "definition": x})
        else:
            for i, x in enumerate(obj):
                fields.extend(_flatten_contract(x, "%s[%d]" % (prefix, i)))
    else:
        fields.append({"path": prefix, "kind": "leaf", "value_type": type(obj).__name__,
                       "definition": obj})
    return fields


def probe_capabilities():
    caps = {"python": sys.version.split()[0], "tools": {}}
    for name, cmd in (("pdftotext", "pdftotext"), ("pdftoppm", "pdftoppm"),
                      ("rsvg-convert", "rsvg-convert"), ("inkscape", "inkscape"),
                      ("chromium", "chromium"), ("chromium-browser", "chromium-browser"),
                      ("google-chrome", "google-chrome"), ("chrome", "chrome"),
                      ("msedge", "msedge"), ("soffice", "soffice"), ("tesseract", "tesseract")):
        caps["tools"][name] = shutil.which(cmd) or ""
    for mod in ("PIL", "lxml", "cairosvg", "numpy", "matplotlib"):
        try:
            __import__(mod)
            caps["tools"]["py:" + mod] = "importable"
        except Exception:
            caps["tools"]["py:" + mod] = ""
    # explicit browser paths for Windows/macOS, since they are often not on PATH
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if os.path.exists(p):
            caps["tools"].setdefault("browser-path", p)
    return caps


def detect_task_type(text, has_edit_target):
    low = (text or "").lower()
    edit = any(c in low for c in EDIT_CUES)
    gen = any(c in low for c in GENERATE_CUES)
    if has_edit_target and edit:
        return ("mixed" if gen else "edit"), {"edit_cues": edit, "generate_cues": gen,
                                             "has_edit_target": True}
    if has_edit_target and not edit:
        return "edit", {"edit_cues": False, "generate_cues": gen, "has_edit_target": True}
    return "generate", {"edit_cues": edit, "generate_cues": gen, "has_edit_target": False}


def run(case_path, task_md_path, out_dir):
    warnings, uncertainties = [], []
    case_raw = core.load_json(case_path)
    if case_raw is None:
        return {"ok": False, "error": "case.json missing or unparsable", "path": case_path}
    base_dir = os.path.dirname(os.path.abspath(case_path))
    task_text = core.read_text(task_md_path) if task_md_path and os.path.exists(task_md_path) else ""

    ck, case_id = _find_first(case_raw, CASE_ID_KEYS)
    if ck is None:
        warnings.append("case_id not found in case.json under any known key")
        uncertainties.append({"item": "case_id", "state": "unknown",
                              "note": "no case_id key matched; result must not invent one"})

    mk, mval = _find_first(case_raw, MATERIAL_KEYS)
    materials = _iter_materials(mval, base_dir)
    missing = [m for m in materials if not m["exists"]]
    for m in missing:
        if m.get("path_issue"):
            warnings.append("material path refused (%s): %s" % (m["path_issue"], m["declared_path"]))
            uncertainties.append({"item": "material_path_refused", "material": m["declared_path"],
                                  "state": "refused", "note": m["path_issue"]})
        else:
            warnings.append("declared material not found: %s" % m["declared_path"])

    ok_, contract = _find_first(case_raw, CONTRACT_KEYS)
    contract_fields = _flatten_contract(contract)

    tk, ttext = _find_first(case_raw, TASK_TEXT_KEYS)
    combined_task_text = "\n".join(x for x in [ttext if isinstance(ttext, str) else "", task_text] if x)

    ek, eval_ = _find_first(case_raw, EDIT_KEYS)
    edit_target = None
    if isinstance(eval_, str):
        sp = core.safe_path(eval_, base_dir)
        p = sp.get("real") or sp.get("normalized") or ""
        if sp.get("ok") and os.path.exists(p) and os.path.splitext(p)[1].lower() in (".svg", ".png", ".jpg", ".jpeg", ".pdf"):
            edit_target = {"declared": eval_, "resolved": p,
                           "format": os.path.splitext(p)[1].lower().lstrip("."),
                           "editable_vector": p.lower().endswith(".svg")}
        elif not sp.get("ok"):
            warnings.append("edit target path refused (%s): %s" % (sp.get("reason"), eval_))

    task_type, type_evidence = detect_task_type(combined_task_text, edit_target is not None)
    if task_type in ("edit", "mixed") and edit_target and not edit_target["editable_vector"]:
        uncertainties.append({"item": "edit_fidelity", "state": "degraded",
                              "note": "edit target is %s, not SVG; object-level editing is not possible"
                                      % edit_target["format"]})

    ck2, canvas = _find_first(case_raw, CANVAS_KEYS)
    canvas_norm = {"width": 1200, "height": 750, "units": "px", "source": "default"}
    if isinstance(canvas, dict):
        canvas_norm.update({k: canvas[k] for k in ("width", "height", "units") if k in canvas})
        canvas_norm["source"] = "case"
    elif isinstance(canvas, str):
        m = re.findall(r"\d+", canvas)
        if len(m) >= 2:
            canvas_norm.update({"width": float(m[0]), "height": float(m[1]), "source": "case-string"})

    unmapped = [k for k in case_raw.keys() if k not in
                (CASE_ID_KEYS + MATERIAL_KEYS + CONTRACT_KEYS + TASK_TEXT_KEYS + EDIT_KEYS + CANVAS_KEYS)]
    if contract is None:
        uncertainties.append({"item": "output_contract", "state": "absent",
                              "note": "case.json carries no recognisable output contract; "
                                      "the result will be written with a self-described shape"})

    caps = probe_capabilities()
    report = {
        "schema": "scigraph.preflight/1",
        "skill": {"name": core.SKILL_NAME, "version": core.VERSION},
        "inputs": {"case_path": case_path, "case_sha256": core.sha256_file(case_path),
                   "task_md_path": task_md_path,
                   "task_md_sha256": core.sha256_file(task_md_path) if task_md_path and os.path.exists(task_md_path) else None},
        "case_id": {"value": case_id, "key_path": ck, "state": "observed" if ck else "unknown"},
        "task_type": {"value": task_type, "evidence": type_evidence},
        "canvas": canvas_norm,
        "materials": materials,
        "missing_materials": [m["declared_path"] for m in missing],
        "output_contract": {"raw": contract, "key_path": ok_, "fields": contract_fields,
                            "field_count": len(contract_fields)},
        "edit_target": edit_target,
        "task_text_excerpt": combined_task_text[:1500],
        "unmapped_case_keys": unmapped,
        "capabilities": caps,
        "warnings": warnings,
        "uncertainties": uncertainties,
    }
    os.makedirs(out_dir, exist_ok=True)
    core.save_json(os.path.join(out_dir, "run_inputs.json"), report)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description="M1 preflight: parse case.json and task.md")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task-md", default="/input/task.md")
    ap.add_argument("--out", "--work", dest="out", default="/app/work")
    a = ap.parse_args(argv)
    rep = run(a.case, a.task_md, a.out)
    ok = bool(rep.get("ok", True)) and rep.get("case_id", {}).get("state") == "observed"
    print(json.dumps({"ok": ok, "case_id": rep.get("case_id"), "task_type": rep.get("task_type", {}).get("value"),
                      "materials": len(rep.get("materials", [])),
                      "missing_materials": rep.get("missing_materials", []),
                      "contract_fields": rep.get("output_contract", {}).get("field_count"),
                      "warnings": len(rep.get("warnings", []))}, ensure_ascii=False, indent=2))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
