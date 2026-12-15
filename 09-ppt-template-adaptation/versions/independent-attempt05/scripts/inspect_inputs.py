"""Input discovery and boundary checks.

Only files under the declared input roots are inspected. Links are refused, archive
member names are checked for traversal, and every role is decided from file content
rather than from the file name or a domain label.
"""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import zipfile
from typing import Dict, List, Optional

IMAGE_MAGIC = {
    b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8": "jpeg", b"GIF87a": "gif", b"GIF89a": "gif",
    b"BM": "bmp", b"\x01\x00\x00\x00": "emf", b"\xd7\xcd\xc6\x9a": "wmf",
}


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def zip_kind(path: str) -> Dict[str, object]:
    """Return the OOXML kind and a traversal report without extracting anything."""
    info = {"kind": "zip", "safe_members": True, "unsafe": []}
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
    except zipfile.BadZipFile:
        return {"kind": "corrupt_zip"}
    for name in names:
        norm = posixpath.normpath(name)
        if name.startswith("/") or norm.startswith("..") or "\\" in name:
            info["safe_members"] = False
            info["unsafe"].append(name)
    if "[Content_Types].xml" not in names:
        return info
    try:
        with zipfile.ZipFile(path) as zf:
            ct = zf.read("[Content_Types].xml").decode("utf-8", "replace")
    except Exception:
        return info
    if "presentationml.presentation.main+xml" in ct:
        info["kind"] = "pptx"
    elif "presentationml.template.main+xml" in ct:
        info["kind"] = "potx"
    elif "presentationml.slideshow.main+xml" in ct:
        info["kind"] = "ppsx"
    elif "wordprocessingml.document.main+xml" in ct:
        info["kind"] = "docx"
    elif "spreadsheetml.sheet.main+xml" in ct:
        info["kind"] = "xlsx"
    return info


def sniff(path: str) -> Dict[str, object]:
    with open(path, "rb") as handle:
        head = handle.read(16)
    entry = {"path": path, "bytes": os.path.getsize(path), "sha256": sha256(path)}
    if head[:4] == b"PK\x03\x04":
        entry.update(zip_kind(path))
    elif head[:4] == b"%PDF":
        entry["kind"] = "pdf"
    elif head[:5] in (b"<?xml", b"<!DOC"):
        entry["kind"] = "xml"
    else:
        fmt = next((v for k, v in IMAGE_MAGIC.items() if head.startswith(k)), None)
        if fmt:
            entry["kind"] = "image"
            entry["format"] = fmt
        elif head.lstrip()[:1] in (b"{", b"["):
            entry["kind"] = "json"
        elif head.strip():
            entry["kind"] = "text"
        else:
            entry["kind"] = "empty"
    return entry


def discover(input_dir: str, case_path: Optional[str] = None, max_files: int = 200,
             task_path: Optional[str] = None) -> Dict[str, object]:
    input_dir = os.path.abspath(input_dir)
    root = os.path.realpath(input_dir)
    files = []
    refused = []
    for current, dirs, names in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in sorted(names):
            path = os.path.join(current, name)
            real = os.path.realpath(path)
            if os.path.islink(path):
                refused.append({"path": path, "reason": "symlink"})
                continue
            if not real.startswith(root):
                refused.append({"path": path, "reason": "outside input root"})
                continue
            if len(files) >= max_files:
                refused.append({"path": path, "reason": "file budget reached"})
                continue
            try:
                entry = sniff(path)
                entry["rel"] = os.path.relpath(path, input_dir).replace("\\", "/")
                files.append(entry)
            except OSError as exc:
                refused.append({"path": path, "reason": str(exc)})
    for entry in files:
        entry["role"] = None
        if entry["kind"] == "potx":
            entry["role"] = "target_template"
        elif entry["kind"] == "pptx":
            entry["role"] = "candidate_deck"
        elif entry["kind"] == "pdf":
            entry["role"] = "paper"
        elif entry["kind"] == "image":
            entry["role"] = "figure"
        elif entry["kind"] == "json":
            entry["role"] = "json_input"
    case_data = None
    if case_path and os.path.exists(case_path):
        with open(case_path, "r", encoding="utf-8") as handle:
            case_data = json.load(handle)
        for entry in files:
            if os.path.abspath(entry["path"]) == os.path.abspath(case_path):
                entry["role"] = "case"
    constraints = {}
    case_id = None
    if isinstance(case_data, dict):
        case_id = case_data.get("case_id") or case_data.get("id")
        for key in ("audience", "duration_minutes", "slide_count", "language",
                    "must_keep", "must_not_change", "template", "source_deck", "paper"):
            if key in case_data:
                constraints[key] = case_data[key]
    task_text = ""
    if task_path and os.path.exists(task_path):
        with open(task_path, "r", encoding="utf-8", errors="replace") as handle:
            task_text = handle.read()
    roles = assign_roles(files, case_data, task_text)
    return {
        "input_dir": input_dir,
        "case_id": case_id,
        "files": files,
        "refused": refused,
        "constraints": constraints,
        "roles": roles,
        "counts": {
            "total": len(files),
            "templates": sum(1 for f in files if f["role"] == "target_template"),
            "decks": sum(1 for f in files if f["role"] == "candidate_deck"),
        },
        "notes": ["role hints from case.json take precedence over file name and directory order",
                  "symlinks and paths outside the input root are refused and listed"],
    }


TEMPLATE_KEYS = ("template", "target_template", "template_hint", "layout_template", "ppt_template")
SOURCE_KEYS = ("source_deck", "source", "source_ppt", "original_deck", "old_deck")


def _match_file(files: List[Dict[str, object]], value: object) -> Optional[str]:
    if not isinstance(value, str) or not value:
        return None
    needle = value.replace("\\", "/").lstrip("./")
    base = posixpath.basename(needle)
    for entry in files:
        rel = (entry.get("rel") or posixpath.basename(entry["path"])).replace("\\", "/")
        if rel == needle or rel.endswith("/" + needle) or posixpath.basename(entry["path"]) == base:
            return entry["path"]
    return None


TEMPLATE_WORDS = ("模板", "template", "母版", "版式模板", "layout template")
SOURCE_WORDS = ("源稿", "源文件", "源 ppt", "源演示", "原始", "旧稿", "旧 ppt", "待迁移",
                "source", "original", "convert this", "adapt this")


def _roles_from_task_text(files: List[Dict[str, object]], text: str):
    """Resolve roles from the task text when it names the files unambiguously."""
    if not text:
        return None, None
    lowered = text.lower()

    def _nearest(window: str, words, offset: int):
        best = None
        for word in words:
            start = 0
            while True:
                position = window.find(word, start)
                if position < 0:
                    break
                start = position + 1
                distance = abs(position - offset)
                if best is None or distance < best:
                    best = distance
        return best

    votes: Dict[str, Dict[str, int]] = {}
    for entry in files:
        if entry.get("kind") not in ("pptx", "potx"):
            continue
        name = os.path.basename(entry["path"])
        start = 0
        while True:
            index = lowered.find(name.lower(), start)
            if index < 0:
                break
            start = index + 1
            window_start = max(0, index - 60)
            window = lowered[window_start: index + len(name) + 60]
            offset = index - window_start
            template_distance = _nearest(window, TEMPLATE_WORDS, offset)
            source_distance = _nearest(window, SOURCE_WORDS, offset)
            bucket = votes.setdefault(entry["path"], {"template": 0, "source": 0})
            if template_distance is not None and (source_distance is None or
                                                  template_distance < source_distance):
                bucket["template"] += 1
            elif source_distance is not None and (template_distance is None or
                                                  source_distance < template_distance):
                bucket["source"] += 1
    template = [path for path, vote in votes.items() if vote["template"] > vote["source"] and vote["template"] > 0]
    source = [path for path, vote in votes.items() if vote["source"] > vote["template"] and vote["source"] > 0]
    template_path = template[0] if len(template) == 1 else None
    source_path = source[0] if len(source) == 1 else None
    if template_path and source_path and os.path.abspath(template_path) == os.path.abspath(source_path):
        return None, None
    return template_path, source_path


def assign_roles(files: List[Dict[str, object]], case_data: Optional[Dict[str, object]],
                 task_text: str = "") -> Dict[str, object]:
    """Decide which deck is the target template and which is the source deck.

    Order of authority: explicit case.json role hints -> file kind (.potx is always a
    template) -> element count. Two .pptx files without hints is an ambiguity and is
    reported as such; the first file is never assumed to be the template.
    """
    ambiguities: List[Dict[str, object]] = []
    template = None
    source = None
    template_source = None
    source_source = None
    if isinstance(case_data, dict):
        for key in TEMPLATE_KEYS:
            if key in case_data:
                found = _match_file(files, case_data[key])
                if found:
                    template = found
                    template_source = "case.json:%s" % key
                    break
                if isinstance(case_data[key], str):
                    ambiguities.append({"kind": "declared_template_not_found",
                                        "key": key, "value": case_data[key]})
        for key in SOURCE_KEYS:
            if key in case_data:
                found = _match_file(files, case_data[key])
                if found:
                    source = found
                    source_source = "case.json:%s" % key
                    break
                if isinstance(case_data[key], str):
                    ambiguities.append({"kind": "declared_source_not_found",
                                        "key": key, "value": case_data[key]})
    potx = [f["path"] for f in files if f.get("kind") == "potx"]
    pptx = [f["path"] for f in files if f.get("kind") == "pptx"]
    if (template is None or source is None) and task_text:
        text_template, text_source = _roles_from_task_text(files, task_text)
        if template is None and text_template:
            template = text_template
            template_source = "task.md role wording"
        if source is None and text_source:
            source = text_source
            source_source = "task.md role wording"
    if template is None and len(potx) == 1:
        template = potx[0]
        template_source = "only .potx in input"
    if template is None and source is None and len(potx) == 0 and len(pptx) == 1:
        template = pptx[0]
        template_source = "single pptx, no source deck supplied"
    if source is None and template is not None:
        others = [p for p in pptx if os.path.abspath(p) != os.path.abspath(template)]
        if len(others) == 1:
            source = others[0]
            source_source = "only remaining pptx"
        elif len(others) > 1:
            ambiguities.append({"kind": "multiple_source_candidates",
                                "candidates": [os.path.basename(p) for p in others]})
    if template is None and len(pptx) > 1:
        ambiguities.append({"kind": "template_role_ambiguous",
                            "candidates": [os.path.basename(p) for p in pptx],
                            "reason": "two or more .pptx and no case.json role hint"})
    for entry in files:
        path = entry["path"]
        if template and os.path.abspath(path) == os.path.abspath(template):
            entry["role"] = "target_template"
            entry["role_source"] = template_source
        elif source and os.path.abspath(path) == os.path.abspath(source):
            entry["role"] = "source_deck"
            entry["role_source"] = source_source
    return {
        "template": template,
        "template_source": template_source,
        "source": source,
        "source_source": source_source,
        "ambiguities": ambiguities,
        "resolved": bool(template),
    }


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Discover inputs and classify them")
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--case")
    parser.add_argument("--task")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    data = discover(args.input_dir, args.case, task_path=getattr(args, "task", None))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    print(json.dumps(data["counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
