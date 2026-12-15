"""Independent final-deliverable self-check (BioPath-Skill V2.0.0).

This module re-reads the delivered files from disk (not in-memory state) and
verifies that what a reviewer would open is internally consistent and actually
usable:

* result.json parses and declares every required field;
* case_id matches the authoritative case file when one is supplied;
* every referenced artifact path resolves inside the output directory, exists,
  is a regular non-empty file, and its byte count matches when declared;
* SVG is valid XML, exposes editable text, has semantic ids, and embeds no
  raster image (an <image> element would make it a bitmap wrapper, not an
  editable source);
* PNG has the PNG signature and a positive IHDR size; PDF has %PDF- header and
  %%EOF trailer;
* content_map entity/relation references are closed (no dangling endpoints)
  and entity ids that are declared as drawn are present in the SVG;
* status on disk agrees with run_status.json when that file exists.

It is deliberately independent of contract_adapter: it uses only the standard
library and the files on disk, so a bug in the writer cannot hide itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

OFFICIAL_FIELDS = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]
VALID_STATUS = {"success", "partial", "failed"}
ARTIFACT_EXT = (".svg", ".png", ".pdf")
SVG_NS = "{http://www.w3.org/2000/svg}"


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _issue(code: str, severity: str, message: str, ref: str = "") -> Dict[str, str]:
    return {"code": code, "severity": severity, "message": message, "ref": ref}


def _inside(out_dir: str, rel: Any) -> Tuple[Optional[str], Optional[str]]:
    """Resolve rel inside out_dir; return (abs, error)."""
    if not isinstance(rel, str) or not rel.strip():
        return None, "empty or non-string path"
    if os.path.isabs(rel) or re.match(r"^[A-Za-z]:[\\/]", rel):
        return None, "absolute path is not allowed"
    root = os.path.realpath(out_dir)
    cand = os.path.realpath(os.path.join(root, rel))
    try:
        common = os.path.commonpath([root, cand])
    except ValueError:
        return None, "path escapes output directory"
    if common != root:
        return None, "path escapes output directory"
    return cand, None


def _iter_file_refs(obj: Any, key: str = "") -> List[Tuple[str, str]]:
    """Collect (declared_rel_path, where) from result.json values."""
    out: List[Tuple[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_iter_file_refs(v, f"{key}.{k}" if key else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(_iter_file_refs(v, f"{key}[{i}]"))
    elif isinstance(obj, str):
        s = obj.strip()
        low = s.lower()
        if low.endswith(ARTIFACT_EXT) and len(s) < 400 and "\n" not in s:
            out.append((s, key or "value"))
        elif key.lower() in ("path", "file", "filepath", "source_path") and s and "\n" not in s:
            out.append((s, key))
    return out


def _png_info(path: str) -> Tuple[bool, Optional[Tuple[int, int]], str]:
    with open(path, "rb") as fh:
        head = fh.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return False, None, "bad PNG signature"
    if head[12:16] != b"IHDR":
        return False, None, "missing IHDR"
    w, h = struct.unpack(">II", head[16:24])
    if w <= 0 or h <= 0:
        return False, (w, h), "non-positive PNG size"
    return True, (w, h), ""


def _pdf_info(path: str) -> Tuple[bool, str]:
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(b"%PDF-"):
        return False, "missing %PDF- header"
    if b"%%EOF" not in data[-4096:]:
        return False, "missing %%EOF trailer"
    if b"/Subtype /Image" in data and b"/Font" not in data:
        return False, "PDF appears to contain only raster content"
    return True, ""


def _svg_info(path: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {"valid_xml": False, "text_count": 0, "image_count": 0,
                            "ids": [], "layers": [], "error": ""}
    try:
        tree = ET.parse(path)
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
        return info
    root = tree.getroot()
    if not str(root.tag).endswith("svg"):
        info["error"] = "root element is not <svg>"
        return info
    info["valid_xml"] = True

    def local(tag: str) -> str:
        return tag.split("}")[-1].lower()

    for el in root.iter():
        t = local(el.tag)
        if t == "text":
            if (el.text or "").strip():
                info["text_count"] += 1
            for ch in el:
                if (ch.tail or "").strip():
                    info["text_count"] += 1
        elif t == "image":
            info["image_count"] += 1
        elif t in ("g",):
            gid = el.attrib.get("id")
            if gid:
                info["ids"].append(gid)
                info["layers"].append(gid)
        if el.attrib.get("id"):
            info["ids"].append(el.attrib["id"])
    info["ids"] = sorted(set(info["ids"]))
    return info


def verify(out_dir: str, case_path: Optional[str] = None, write: bool = True,
           result_name: str = "result.json") -> Dict[str, Any]:
    issues: List[Dict[str, str]] = []
    checks: Dict[str, Any] = {}
    out_dir = os.path.abspath(out_dir)
    result_path = os.path.join(out_dir, result_name)

    if not os.path.isdir(out_dir):
        issues.append(_issue("D001", "P0", "output directory does not exist", out_dir))
        return _finish(out_dir, result_path, None, issues, checks, write)
    if not os.path.isfile(result_path):
        issues.append(_issue("D002", "P0", "result.json missing from output directory", result_name))
        return _finish(out_dir, result_path, None, issues, checks, write)

    try:
        with open(result_path, "r", encoding="utf-8") as fh:
            result = json.load(fh)
    except Exception as exc:
        issues.append(_issue("D003", "P0", f"result.json is not valid UTF-8 JSON: {exc}",
                             result_name))
        return _finish(out_dir, result_path, None, issues, checks, write)
    if not isinstance(result, dict):
        issues.append(_issue("D003", "P0", "result.json top level is not an object", result_name))
        return _finish(out_dir, result_path, None, issues, checks, write)

    # 1) contract fields
    missing = [f for f in OFFICIAL_FIELDS if f not in result]
    checks["fields_present"] = {f: (f in result) for f in OFFICIAL_FIELDS}
    checks["fields_missing"] = missing
    if missing:
        issues.append(_issue("D004", "P0", f"required fields missing: {missing}", result_name))
    if "status" in result and result.get("status") not in VALID_STATUS:
        issues.append(_issue("D005", "P0",
                             f"status {result.get('status')!r} not in {sorted(VALID_STATUS)}",
                             "status"))
    if not isinstance(result.get("editable_source"), (dict, str, list)):
        issues.append(_issue("D006", "P0", "editable_source is absent or null", "editable_source"))
    if not isinstance(result.get("export_artifact"), (dict, str, list)):
        issues.append(_issue("D007", "P0", "export_artifact is absent or null", "export_artifact"))
    if not isinstance(result.get("content_map"), (dict, list)):
        issues.append(_issue("D008", "P0", "content_map is absent or null", "content_map"))
    if not isinstance(result.get("compliance_checks"), (dict, list)):
        issues.append(_issue("D009", "P0", "compliance_checks is absent or null", "compliance_checks"))
    if "exceptions" in result and not isinstance(result.get("exceptions"), (list, dict)):
        issues.append(_issue("D010", "P1", "exceptions is neither list nor object", "exceptions"))

    # 2) case_id binding
    actual_case_id = result.get("case_id")
    if case_path and os.path.isfile(case_path):
        try:
            with open(case_path, "r", encoding="utf-8-sig") as fh:
                case = json.load(fh)
            auth = case.get("case_id") if isinstance(case, dict) else None
            checks["case_id_authoritative"] = auth
            checks["case_id_matches"] = (auth is not None and auth == actual_case_id)
            if auth is not None and auth != actual_case_id:
                issues.append(_issue("D011", "P0",
                                     f"result case_id {actual_case_id!r} != case.json {auth!r}",
                                     "case_id"))
        except Exception as exc:
            issues.append(_issue("D012", "P1", f"could not read case file: {exc}", case_path))
    elif case_path:
        issues.append(_issue("D012", "P1", "case file given but not found", case_path))
    checks["case_id"] = actual_case_id

    # 3) artifact references: existence, containment, non-empty, declared bytes, hashes
    refs = _iter_file_refs(result.get("editable_source"), "editable_source")
    refs += _iter_file_refs(result.get("export_artifact"), "export_artifact")
    seen = set()
    files: List[Dict[str, Any]] = []
    svg_infos: List[Tuple[str, Dict[str, Any]]] = []
    for rel, where in refs:
        if rel in seen:
            continue
        seen.add(rel)
        abs_path, err = _inside(out_dir, rel)
        if err:
            issues.append(_issue("D013", "P0", f"artifact path rejected: {err}", f"{where}={rel}"))
            continue
        if not os.path.isfile(abs_path):
            issues.append(_issue("D014", "P0", "referenced artifact missing", f"{where}={rel}"))
            continue
        if os.path.islink(abs_path):
            issues.append(_issue("D015", "P0", "artifact is a symbolic link", f"{where}={rel}"))
            continue
        size = os.path.getsize(abs_path)
        rec: Dict[str, Any] = {"path": rel, "bytes": size, "sha256": _sha256(abs_path)}
        if size == 0:
            issues.append(_issue("D016", "P0", "referenced artifact is empty", f"{where}={rel}"))
        low = rel.lower()
        if low.endswith(".svg"):
            info = _svg_info(abs_path)
            rec["svg"] = {k: info[k] for k in ("valid_xml", "text_count", "image_count")}
            svg_infos.append((rel, info))
            if not info["valid_xml"]:
                issues.append(_issue("D017", "P0", f"SVG is not valid XML: {info['error']}",
                                     f"{where}={rel}"))
            if info["valid_xml"] and info["text_count"] < 1:
                issues.append(_issue("D018", "P0", "SVG has no editable <text> elements",
                                     f"{where}={rel}"))
            if info["image_count"] > 0:
                issues.append(_issue("D019", "P0",
                                     f"SVG embeds {info['image_count']} raster <image> element(s); "
                                     "not an editable vector source", f"{where}={rel}"))
        elif low.endswith(".png"):
            ok, dims, why = _png_info(abs_path)
            rec["png"] = {"valid": ok, "width": dims[0] if dims else None,
                          "height": dims[1] if dims else None}
            if not ok:
                issues.append(_issue("D020", "P0", f"PNG invalid: {why}", f"{where}={rel}"))
            elif size < 1000:
                issues.append(_issue("D021", "P1", "PNG suspiciously small", f"{where}={rel}"))
        elif low.endswith(".pdf"):
            ok, why = _pdf_info(abs_path)
            rec["pdf"] = {"valid": ok}
            if not ok:
                issues.append(_issue("D022", "P0", f"PDF invalid: {why}", f"{where}={rel}"))
        files.append(rec)
    checks["artifacts"] = files
    if not files:
        issues.append(_issue("D023", "P0", "no artifact file referenced by result.json", "result.json"))

    # declared byte counts, if any
    def check_bytes(obj: Any, where: str) -> None:
        if isinstance(obj, dict):
            if isinstance(obj.get("bytes"), int) and isinstance(obj.get("path"), str):
                abs_path, err = _inside(out_dir, obj["path"])
                if abs_path and not err and os.path.isfile(abs_path):
                    if os.path.getsize(abs_path) != obj["bytes"]:
                        issues.append(_issue("D024", "P1",
                                             f"declared bytes {obj['bytes']} != actual "
                                             f"{os.path.getsize(abs_path)}",
                                             f"{where}:{obj['path']}"))
            for k, v in obj.items():
                check_bytes(v, f"{where}.{k}")
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                check_bytes(v, f"{where}[{i}]")
    check_bytes(result.get("editable_source"), "editable_source")
    check_bytes(result.get("export_artifact"), "export_artifact")

    # 4) content_map closure and SVG id consistency
    cm = result.get("content_map")
    if isinstance(cm, dict):
        ents = cm.get("entities") or []
        rels = cm.get("relations") or cm.get("interactions") or []
        ent_ids = [e.get("id") for e in ents if isinstance(e, dict) and e.get("id")]
        ent_set = set(ent_ids)
        if not ent_ids:
            issues.append(_issue("D025", "P0", "content_map.entities is empty", "content_map"))
        dangling = []
        for r in rels:
            if not isinstance(r, dict):
                continue
            src = r.get("source", r.get("src"))
            tgt = r.get("target", r.get("tgt"))
            if src not in ent_set or tgt not in ent_set:
                dangling.append({"relation": r.get("id"), "source": src, "target": tgt})
        checks["content_map"] = {"entities": len(ent_ids), "relations": len(rels),
                                 "dangling": dangling}
        if dangling:
            issues.append(_issue("D026", "P0",
                                 f"{len(dangling)} relation endpoint(s) reference undeclared entities",
                                 "content_map.relations"))
        if len(ent_set) != len(ent_ids):
            issues.append(_issue("D027", "P1", "duplicate entity ids in content_map", "content_map"))
        if svg_infos:
            rel_svg, info = svg_infos[0]
            if info["valid_xml"] and info["ids"]:
                drawn = set()
                for i in info["ids"]:
                    if i.startswith("entity:") and not i.startswith("entity:legend"):
                        drawn.add(i[len("entity:"):].split(":")[0])
                if drawn:
                    missing_in_svg = sorted(set(ent_ids) - drawn)
                    extra_in_svg = sorted(drawn - set(ent_ids))
                    checks["content_map"]["entities_missing_in_svg"] = missing_in_svg
                    checks["content_map"]["svg_entities_not_in_map"] = extra_in_svg
                    if missing_in_svg or extra_in_svg:
                        issues.append(_issue("D028", "P1",
                                             "entity ids differ between content_map and SVG ids",
                                             rel_svg))
                # relations that are drawn should also exist
                drawn_rels = set()
                for i in info["ids"]:
                    if i.startswith("rel:") and not i.startswith("rel:legend"):
                        drawn_rels.add(i[len("rel:"):].split(":")[0])
                rel_ids = {r.get("id") for r in rels if isinstance(r, dict) and r.get("id")}
                if drawn_rels:
                    unknown_drawn = sorted(drawn_rels - rel_ids)
                    checks["content_map"]["svg_relations_not_in_map"] = unknown_drawn
                    if unknown_drawn:
                        issues.append(_issue("D029", "P1",
                                             "SVG contains relation ids absent from content_map",
                                             rel_svg))

    # 5) status consistency with run_status.json when present
    rs_path = os.path.join(out_dir, "run_status.json")
    if os.path.isfile(rs_path):
        try:
            with open(rs_path, "r", encoding="utf-8") as fh:
                rs = json.load(fh)
            checks["run_status"] = rs.get("status")
            if isinstance(rs, dict) and rs.get("result_status_on_disk") is not None:
                if rs.get("result_status_on_disk") != result.get("status"):
                    issues.append(_issue("D030", "P1",
                                         f"run_status.result_status_on_disk "
                                         f"{rs.get('result_status_on_disk')!r} != result.status "
                                         f"{result.get('status')!r}", "run_status.json"))
            if isinstance(rs, dict) and rs.get("case_id") not in (None, actual_case_id):
                issues.append(_issue("D031", "P1", "run_status.case_id differs from result.case_id",
                                     "run_status.json"))
        except Exception as exc:
            issues.append(_issue("D032", "P1", f"run_status.json unreadable: {exc}",
                                 "run_status.json"))

    return _finish(out_dir, result_path, result, issues, checks, write)


def _finish(out_dir: str, result_path: str, result: Optional[Dict[str, Any]],
            issues: List[Dict[str, str]], checks: Dict[str, Any], write: bool) -> Dict[str, Any]:
    p0 = [i for i in issues if i["severity"] == "P0"]
    p1 = [i for i in issues if i["severity"] == "P1"]
    report: Dict[str, Any] = {
        "schema_version": "biopath-delivery-selfcheck/v2",
        "out_dir": out_dir,
        "result_path": result_path,
        "passed": len(p0) == 0,
        "summary": {"p0": len(p0), "p1": len(p1), "issues": len(issues)},
        "issues": issues,
        "checks": checks,
        "sha256": {},
    }
    if os.path.isfile(result_path):
        report["sha256"]["result.json"] = _sha256(result_path)
    if isinstance(checks.get("artifacts"), list):
        for a in checks["artifacts"]:
            report["sha256"][a["path"]] = a["sha256"]
    if write and os.path.isdir(out_dir):
        with open(os.path.join(out_dir, "delivery_selfcheck.json"), "w",
                  encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    return report
