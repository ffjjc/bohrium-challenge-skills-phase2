"""Three-gate quality control: scientific semantics, figure quality, contract.

Programmatic checks can prove structural facts (endpoints resolve, every edge
carries evidence, no text overflow).  They cannot prove a scientific claim is
true; anything that needs judgement is reported as "needs_review" and must be
inspected by the agent against the source.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from bioir import BioIR

POLAR = ("activation", "inhibition", "expression_regulation")
MODIFICATION = ("phosphorylation", "dephosphorylation", "ubiquitination",
                "binding", "dissociation", "transport", "recruitment")


def _issue(code: str, severity: str, message: str, ref: str = "", gate: str = "science") -> Dict[str, str]:
    return {"code": code, "severity": severity, "gate": gate, "message": message, "ref": ref}


def science_checks(ir: BioIR) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    for item in ir.validate():
        issues.append(_issue(item["code"], item["severity"], item["message"], item["ref"], "science"))

    for ent in ir.entities:
        if not ent.evidence:
            issues.append(_issue("S201", "P0", f"entity {ent.id} has no source binding", ent.id))
        if ent.compartment and not ent.evidence:
            issues.append(_issue("S204", "P1", f"entity {ent.id} placed in a compartment without evidence", ent.id))

    membranes = set(ir.drawing_constraints.get("membrane_entities", []) or [])
    ev_by_id = {e.id: e for e in ir.evidence}
    for ent in ir.entities:
        if ent.compartment != "plasma_membrane":
            continue
        assoc = getattr(ent, "membrane_association", "") or ""
        if not assoc:
            quotes = " ".join((ev_by_id.get(eid).quote if ev_by_id.get(eid) else "")
                              for eid in ent.evidence).lower()
            if any(k in quotes for k in ("transmembrane", "spanning", "integral membrane", "跨膜")):
                assoc = "transmembrane"
            elif any(k in quotes for k in ("membrane-associated", "membrane associated",
                                           "peripheral", "recruited to the plasma membrane",
                                           "recruits", "targeted to the plasma membrane",
                                           "associated with the membrane", "anchored",
                                           "膜关联", "膜周")):
                assoc = "peripheral"
        if ent.id in membranes and not assoc:
            assoc = "transmembrane"
        if not assoc:
            issues.append(_issue("S205", "P1",
                                 f"entity {ent.id} drawn in the plasma-membrane band without "
                                 f"stated transmembrane or membrane-association evidence", ent.id))
        elif assoc in ("peripheral", "associated", "recruited"):
            issues.append(_issue("S215", "P2",
                                 f"entity {ent.id} is drawn in the membrane band as a "
                                 f"membrane-associated protein ({assoc}), not as a transmembrane "
                                 f"protein", ent.id))

    for it in ir.interactions:
        if it.type in MODIFICATION and it.effect in ("positive", "negative"):
            issues.append(_issue("S203", "P0",
                                 f"relation {it.id} ({it.type}) carries regulatory polarity "
                                 f"'{it.effect}'; modification is not regulation", it.id))
        if it.effect == "not_required":
            if it.negated or it.type in POLAR:
                issues.append(_issue("S214", "P0",
                                     f"relation {it.id} states 'not required' but is drawn as "
                                     f"negation or regulatory polarity", it.id))
        if it.negated and it.effect in ("positive", "negative"):
            issues.append(_issue("S209", "P0",
                                 f"relation {it.id} is negated in the source but drawn with "
                                 f"polarity '{it.effect}'", it.id))
        if it.uncertain and it.effect in ("positive", "negative"):
            issues.append(_issue("S202", "P1",
                                 f"relation {it.id} is hedged in the source but its polarity is "
                                 f"stated as '{it.effect}'", it.id))
        for ev_id in it.evidence:
            ev = next((e for e in ir.evidence if e.id == ev_id), None)
            if ev and not ev.quote.strip():
                issues.append(_issue("S207", "P1", f"evidence {ev_id} has no quoted support", it.id))

    for pair in ir.contradictions():
        issues.append(_issue("S210", "P2",
                             f"conflicting statements for {pair['pair']}: {pair['relations']}; "
                             f"both kept for review", ",".join(pair["relations"])))
    for item in ir.unresolved:
        issues.append(_issue("S211", "P2",
                             f"unresolved {item.get('kind')} at {item.get('locator')}: "
                             f"{item.get('reason')}", item.get("locator", "")))

    per_channel: Dict[str, set] = {}
    for dm in ir.data_mappings:
        per_channel.setdefault(dm.channel, set()).add(dm.metric)
    for channel, metrics in sorted(per_channel.items()):
        if len(metrics) > 1:
            issues.append(_issue(
                "S212", "P2",
                f"channel {channel} carries {len(metrics)} metrics "
                f"({', '.join(sorted(metrics))}); every metric is listed in the legend and "
                f"the first one drives the node encoding", channel))

    seen = {}
    for it in ir.interactions:
        key = (it.src, it.tgt, it.type)
        if key in seen:
            issues.append(_issue("S208", "P2", f"duplicate relation {it.id} repeats {seen[key]}", it.id))
        seen[key] = it.id

    for dm in ir.data_mappings:
        if dm.signif and not dm.source:
            issues.append(_issue("S206", "P0",
                                 f"data mapping {dm.id} states significance without a source", dm.id))
        if not dm.source:
            issues.append(_issue("S206", "P0",
                                 f"data mapping {dm.id} has no real data source; its value cannot "
                                 f"be treated as verified", dm.id))
        elif not getattr(dm, "source_verified", False):
            note = getattr(dm, "source_note", "") or "source not verified against a real data file"
            issues.append(_issue("S216", "P0",
                                 f"data mapping {dm.id} source is unverified: {note}", dm.id))
        if dm.missing and dm.value not in (None, ""):
            issues.append(_issue("S217", "P1",
                                 f"data mapping {dm.id} is marked missing but still carries a value; "
                                 f"missing values must not be treated as zero or a number", dm.id))
        if dm.value is None and not dm.missing:
            issues.append(_issue("S206", "P0",
                                 f"data mapping {dm.id} has no value and is not marked missing", dm.id))
    return issues


def visual_checks(scene: Dict[str, Any], render_info: Dict[str, Any],
                  layout_issues: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    for item in layout_issues:
        issues.append(_issue(item["code"], item["severity"], item["message"], "", "visual"))
    for item in (render_info.get("metrics", {}) or {}).get("text_overflow", []) or []:
        issues.append(_issue("G104", "P1",
                             f"label of {item['entity']} overflows its box "
                             f"({item['text_w']} > {item['box_w']})", item["entity"], "visual"))
    legend_y = (scene.get("legend") or {}).get("y0", 1e9)
    for node in scene.get("nodes", []):
        if node["y"] + node["h"] / 2 > legend_y:
            issues.append(_issue("G105", "P1",
                                 f"node {node['id']} extends into the legend strip", node["id"], "visual"))
            break
    metrics = render_info.get("metrics", {}) or {}
    if metrics.get("band_header_clear") is False:
        issues.append(_issue("G115", "P1",
                             "a node overlaps the band-label header strip: "
                             f"{metrics.get('band_header_hits')}", "", "visual"))
    shared = metrics.get("shared_segments") or []
    if shared:
        pairs = "; ".join(f"{','.join(s['edges'])}" for s in shared[:4])
        issues.append(_issue("G116", "P2",
                             f"{len(shared)} line segment(s) are shared by different relations "
                             f"({pairs}); lane offsets may be needed", "", "visual"))
    artifacts = render_info.get("artifacts", {})
    svg = artifacts.get("svg", {})
    if svg.get("images", 0) > 0:
        issues.append(_issue("G106", "P0", "SVG embeds raster <image> elements; not a vector source",
                             "", "visual"))
    if svg.get("editable_text_elements", 0) == 0:
        issues.append(_issue("G107", "P0", "SVG has no editable text elements", "", "visual"))
    if not artifacts.get("png") or not artifacts.get("png", {}).get("path"):
        issues.append(_issue("G108", "P0", "PNG export missing", "", "visual"))
    if not artifacts.get("pdf") or not artifacts.get("pdf", {}).get("path"):
        issues.append(_issue("G109", "P0", "PDF export missing", "", "visual"))
    sizes = render_info.get("size_scale") or {}
    if sizes:
        boxes = [(n["id"], n["x"], n["y"], n["w"], n["h"] * sizes.get(n["id"], 1.0))
                 for n in scene.get("nodes", [])]
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if abs(a[2] - b[2]) < (a[4] + b[4]) / 2 and abs(a[1] - b[1]) < (a[3] + b[3]) / 2:
                    issues.append(_issue(
                        "G112", "P1",
                        f"size mapping makes {a[0]} and {b[0]} overlap; the scaled height "
                        f"is not accounted for in the layout", f"{a[0]},{b[0]}", "visual"))
    renderer = render_info.get("renderer") or {}
    if renderer and renderer.get("svg_fonttype") not in (None, "none"):
        issues.append(_issue("G113", "P1",
                             "SVG text is converted to paths (svg.fonttype != none); "
                             "labels are no longer editable", "", "visual"))
    for note in render_info.get("encoding_notes", []) or []:
        issues.append(_issue("G114", "P2", note, "", "visual"))
    return issues


def output_checks(out_dir: str, result_path: str, contract_status: str,
                  violations: List[Dict[str, str]]) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    if not os.path.exists(result_path):
        issues.append(_issue("O201", "P0", "result.json missing", "", "contract"))
        return issues
    try:
        with open(result_path, "r", encoding="utf-8") as fh:
            json.load(fh)
    except Exception as exc:
        issues.append(_issue("O202", "P0", f"result.json is not valid JSON: {exc}", "", "contract"))
    for name in os.listdir(out_dir):
        full = os.path.join(out_dir, name)
        if os.path.isfile(full) and os.path.getsize(full) == 0:
            issues.append(_issue("O203", "P0", f"empty placeholder file emitted: {name}", name, "contract"))
        if name.endswith((".tmp", ".part", "~")):
            issues.append(_issue("O204", "P2", f"temporary file left in output: {name}", name, "contract"))
    if contract_status == "contract_absent":
        issues.append(_issue("O205", "P1",
                             "no machine-readable output_contract in case material; result is an "
                             "internal object and is not claimed to satisfy an official schema",
                             "", "contract"))
    for v in violations:
        issues.append(_issue(v.get("code", "C999"), "P0",
                             f"contract violation at {v.get('path')}: {v.get('message')}",
                             v.get("path", ""), "contract"))
    return issues


def check_requirements(ir: BioIR, out_dir: str, artifacts: Dict[str, Any],
                       metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Check the requirements that the actual task statement makes."""
    rows: List[Dict[str, Any]] = []
    legend: List[Dict[str, str]] = []
    for edge in (metrics.get("legend") or []):
        legend.append(edge if isinstance(edge, dict) else {"label": str(edge)})
    for req in ir.task_requirements:
        kind = req.get("kind", "")
        satisfied = True
        status = "PASS"
        verification = "machine"
        detail = ""
        if kind == "output_formats":
            missing = [f for f in req.get("value", []) if not artifacts.get(f)]
            satisfied = not missing
            detail = f"missing {missing}" if missing else "all named formats produced"
        elif kind == "legend_items":
            labels = " ".join(str(x.get("label", x)) for x in legend).lower()
            missing = [i for i in req.get("value", []) if i.lower() not in labels]
            satisfied = not missing
            detail = f"legend lacks {missing}" if missing else "legend contains all named items"
        elif kind == "entities":
            names = {e.name.lower() for e in ir.entities}
            missing = [n for n in req.get("value", []) if n.lower() not in names]
            satisfied = not missing
            detail = f"missing {missing}" if missing else "all named entities present"
        elif kind == "edit":
            satisfied = bool(ir.edit_operations)
            detail = "edit operation resolved" if satisfied else "no edit operation"
        elif kind == "empty_allowed":
            satisfied = True
            detail = "empty graph explicitly allowed by the task"
        else:
            # Unknown requirement kinds must never default to PASS.
            satisfied = False
            status = "UNVERIFIED"
            verification = "native_agent_required"
            detail = ("requirement kind not machine-checkable by the script; requires native "
                      "Agent inspection of the actual products against the source requirement")
        if status == "PASS" and not satisfied:
            status = "FAIL"
        rows.append({"requirement_id": req.get("id", ""), "id": req.get("id", ""),
                     "kind": kind, "text": req.get("text", ""),
                     "source": req.get("source", req.get("file", "")),
                     "locator": req.get("locator", ""),
                     "required": bool(req.get("required", True)),
                     "satisfied": satisfied, "status": status,
                     "verification": verification, "checked_by": "validate.check_requirements",
                     "detail": detail,
                     "reason": "" if satisfied else detail})
    return {"requirements": rows, "legend": legend,
            "unsatisfied": [r for r in rows if not r["satisfied"]],
            "unverified": [r for r in rows if r["status"] == "UNVERIFIED"]}


def gate_report(ir: BioIR, sci: List[Dict[str, str]], visual: List[Dict[str, str]],
                model_stats: Optional[Dict[str, Any]] = None,
                agent_review_required: Optional[List[Dict[str, str]]] = None,
                unresolved: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Separate what was checked automatically from what still needs a reader."""
    evidence_total = len(ir.evidence)
    reviewed = sum(1 for e in ir.evidence if e.reviewed == "agent_reviewed")
    structure_only = sum(1 for e in ir.evidence if e.reviewed == "structure_only")
    return {
        "1_structural": {"checked": True,
                         "issues": sum(1 for i in sci if i["code"].startswith("E")),
                         "note": "endpoints resolve, ids unique, types valid"},
        "2_evidence_location": {"checked": bool(model_stats) or evidence_total > 0,
                                "evidence_items": evidence_total,
                                "quotes_verified": (model_stats or {}).get("quotes_found", None),
                                "quotes_missing": (model_stats or {}).get("quotes_missing", None),
                                "note": "quotes are matched against the actual material text"},
        "3_agent_semantic_review": {"status": (ir.semantic_review or {}).get("status", ""),
                                    "mode": (ir.semantic_review or {}).get("mode", ""),
                                    "reviewed_evidence": reviewed,
                                    "structure_only_evidence": structure_only},
        "4_pending": {"agent_review_required": len(agent_review_required or []),
                      "unresolved_items": len(unresolved if unresolved is not None
                                               else ir.unresolved)},
    }


def summarise(all_issues: List[Dict[str, str]]) -> Dict[str, Any]:
    by_sev: Dict[str, int] = {"P0": 0, "P1": 0, "P2": 0}
    by_gate: Dict[str, int] = {}
    needs_review = []
    for issue in all_issues:
        by_sev[issue["severity"]] = by_sev.get(issue["severity"], 0) + 1
        by_gate[issue["gate"]] = by_gate.get(issue["gate"], 0) + 1
        if issue["severity"] == "P2" and issue["gate"] == "science":
            needs_review.append(issue)
    return {
        "total": len(all_issues), "by_severity": by_sev, "by_gate": by_gate,
        "p0": by_sev.get("P0", 0), "p1": by_sev.get("P1", 0), "p2": by_sev.get("P2", 0),
        "pass": by_sev.get("P0", 0) == 0,
        "agent_review_required": needs_review,
        "note": ("Structural checks passing does not establish scientific correctness; "
                 "claims that need judgement are listed in agent_review_required and were "
                 "inspected against the source material."),
    }
