"""AcadTemplate entry point.

Stages run against a monotonic clock. Each stage persists its result before the next
one starts, so a later failure never destroys an earlier real artifact. The deck is
rebuilt at most twice: the second pass only relaxes text that the estimator flagged.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import build_deck
import constraints as task_constraints
import content_manifest
import contract_adapter
import inspect_inputs
import layout_match
import render_check
import template_profile
from ooxml import Package, parse_xml, qn


def _iter_nested_shapes(shapes):
    for shape in shapes or []:
        yield shape
        children = shape.get("children") if isinstance(shape, dict) else None
        if children:
            for child in _iter_nested_shapes(children):
                yield child


def _evidence_objects(shapes):
    objects = []
    for shape in shapes or []:
        kind = shape.get("kind")
        if kind in ("table", "chart", "picture", "group", "diagram"):
            objects.append({"kind": kind, "name": shape.get("name")})
        if kind == "group":
            objects.extend(_evidence_objects(shape.get("children")))
    return objects


def check_planned_numbers(specs, deck_path, validate_deck):
    """Every numeric token planned for a page's title/body must survive on that same page."""
    out = content_manifest.deck_manifest(deck_path)
    slides = out.get("slides") or []
    checked = 0
    missing = []
    for index, spec in enumerate(specs):
        if index >= len(slides):
            missing.append({"page": spec.get("page"), "token": "<page_missing>"})
            continue
        parts = [str(spec.get("title") or ""), str(spec.get("subtitle") or "")]
        for item in spec.get("body") or []:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
        planned_text = "\n".join(parts)
        page_text = "\n".join(
            str(s.get("text") or "") for s in _iter_nested_shapes(slides[index].get("shapes", []))
            if s.get("kind") in ("text", "title"))
        norm = validate_deck._norm(page_text)
        for token in validate_deck._numbers(planned_text):
            checked += 1
            if token not in norm:
                missing.append({"page": spec.get("page"), "token": token})
    return {"checked": checked, "missing": missing[:20], "passed": not missing}


def write_json(path: str, data: object) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def pick_template(discovery: Dict[str, object]) -> Optional[str]:
    templates = [f["path"] for f in discovery["files"] if f.get("role") == "target_template"]
    if templates:
        return templates[0]
    decks = [f["path"] for f in discovery["files"] if f.get("role") == "candidate_deck"]
    return decks[0] if decks else None


def pick_source(discovery: Dict[str, object], template: Optional[str]) -> Optional[str]:
    for entry in discovery["files"]:
        if entry.get("role") == "candidate_deck" and os.path.abspath(entry["path"]) != os.path.abspath(template or ""):
            return entry["path"]
    return None


def page_specs_from_manifest(manifest: Dict[str, object], plan: Dict[str, object]) -> List[Dict[str, object]]:
    """Adaptation: reuse the source text and native objects, one output page per source page.

    Source shapes are addressed by their cNvPr id first and by name only as a fallback
    with a per-name cursor, so two shapes that share a name can never overwrite each
    other. Every source shape receives a planned disposition that the builder records.
    """
    pkg = Package(manifest["source"]["path"])
    index: Dict[str, Dict[str, object]] = {}
    for slide in manifest["slides"]:
        root = parse_xml(pkg.read(slide["part"]))
        tree = root.find("%s/%s" % (qn("p:cSld"), qn("p:spTree")))
        by_id: Dict[str, ET.Element] = {}
        by_name: Dict[str, List[ET.Element]] = {}
        for child in list(tree):
            nv = child.find(".//%s" % qn("p:cNvPr"))
            if nv is not None:
                if nv.get("id"):
                    by_id[str(nv.get("id"))] = child
                by_name.setdefault(nv.get("name"), []).append(child)
        index[slide["part"]] = {"by_id": by_id, "by_name": by_name}
    specs = []
    for page in plan["pages"]:
        slide = manifest["slides"][page["source_slide"] - 1]
        body, objects, subtitle = [], [], ""
        plan_map: List[Dict[str, object]] = []
        used: Dict[str, int] = {}
        title_taken = False
        lookup = index.get(slide["part"]) or {"by_id": {}, "by_name": {}}
        for shape in slide["shapes"]:
            ph = (shape.get("ph") or {}).get("type")
            element = None
            if shape.get("id") is not None:
                element = lookup["by_id"].get(str(shape.get("id")))
            if element is None:
                bucket = lookup["by_name"].get(shape.get("name")) or []
                position = used.get(shape.get("name"), 0)
                if position < len(bucket):
                    element = bucket[position]
                used[shape.get("name")] = position + 1
            if shape["kind"] == "title" and not title_taken:
                title_taken = True
                plan_map.append({"id": shape.get("id"), "name": shape.get("name"),
                                 "kind": shape["kind"], "plan": "title"})
                continue
            if ph == "subTitle":
                subtitle = shape.get("text") or ""
                plan_name = "subtitle"
            elif element is None:
                plan_name = "missing_element"
            elif shape.get("kind") == "picture" and (shape.get("picture") or {}).get("missing"):
                # the bytes the position refers to do not exist in the source package
                plan_name = "source_media_missing"
            elif ph in ("body", "obj") or (shape["kind"] == "title" and shape.get("geom") is None):
                # body/object placeholder, or a second title-type shape without geometry
                plan_name = "body"
                body.extend({"text": p["text"], "level": p["level"]}
                            for p in shape.get("paragraphs") or [])
            elif shape.get("geom") is None and shape.get("text"):
                # placeholder-anchored text without explicit geometry: keep the words
                plan_name = "body"
                body.extend({"text": p["text"], "level": p["level"]}
                            for p in shape.get("paragraphs") or [])
            elif shape.get("geom") is None:
                # object anchored to a placeholder whose geometry never resolved
                plan_name = "no_geometry"
            else:
                plan_name = "object"
                objects.append({"element": element, "src_part": slide["part"],
                                "geometry": shape.get("geom"),
                                "shape_id": shape.get("id"), "name": shape.get("name"),
                                "kind": shape.get("kind")})
            plan_map.append({"id": shape.get("id"), "name": shape.get("name"),
                             "kind": shape["kind"], "plan": plan_name})
        specs.append({
            "page": page["page"], "layout": page["layout"], "role": page["role"],
            "title": slide.get("title") or "", "subtitle": subtitle,
            "body": body, "notes": slide.get("notes") or "",
            "source_slide": slide["order"], "objects": objects,
            "source_shapes": plan_map,
        })
    return specs


def page_specs_from_plan(plan_file: str, base_dir: str) -> List[Dict[str, object]]:
    with open(plan_file, "r", encoding="utf-8") as handle:
        plan = json.load(handle)
    specs = []
    for index, page in enumerate(plan.get("pages", []), start=1):
        figures = []
        for figure in page.get("figures") or []:
            candidate = figure if os.path.isabs(figure) else os.path.join(base_dir, figure)
            if os.path.exists(candidate):
                figures.append(candidate)
        specs.append({
            "page": index, "role": page.get("role", "content"),
            "layout_hint": page.get("layout"),
            "title": page.get("title", ""), "subtitle": page.get("subtitle", ""),
            "body": [{"text": b, "level": 0} if isinstance(b, str) else b
                     for b in page.get("bullets", [])],
            "figures": figures, "notes": page.get("notes", ""),
        })
    return specs


def match_generated(specs: List[Dict[str, object]], profile: Dict[str, object],
                    policy: Dict[str, object]) -> Dict[str, object]:
    """Layout choice for generated pages: role and figure count drive the score."""
    slides = []
    for spec in specs:
        slides.append({
            "order": spec["page"], "title": spec.get("title", ""),
            "counts": {"text": 1, "picture": len(spec.get("figures") or []),
                       "table": 0, "chart": 0},
            "shapes": [{"kind": "text", "paragraphs": [{"text": p["text"], "level": p["level"]}
                                                       for p in spec.get("body") or []],
                        "geom": None}],
        })
    return layout_match.match(slides, profile, policy)


def autofit_for_pages(specs: List[Dict[str, object]],
                      plan: Dict[str, object]) -> Dict[int, Dict[str, int]]:
    """Shrink body text that cannot fit its slot, once, before building."""
    autofit: Dict[int, Dict[str, int]] = {}
    for spec, page in zip(specs, plan["pages"]):
        fill = page.get("estimated_overflow") or 0.0
        if not spec.get("body"):
            continue
        body_pt = float(page.get("body_font_pt") or 18.0)
        scale = 1.0
        if body_pt > 24.0:
            scale = 24.0 / body_pt
        if isinstance(fill, (int, float)) and fill > 0.9:
            scale = min(scale, 0.92 / float(fill))
        if scale < 0.98:
            scale = max(0.62, min(0.95, scale))
            autofit[spec["page"]] = {"body": int(scale * 100000)}
    return autofit


def title_autofit(specs: List[Dict[str, object]], plan: Dict[str, object],
                  profile: Dict[str, object]) -> Dict[int, int]:
    """Shrink overlong titles before building so the title placeholder height is respected."""
    import textfit
    geom_by_layout: Dict[str, Dict[str, int]] = {}
    for master in profile.get("masters", []):
        for layout in master.get("layouts", []):
            for ph in layout.get("placeholders", []):
                if ph.get("role") == "title" and ph.get("geom"):
                    geom_by_layout[layout["part"]] = ph["geom"]
                    break
    out: Dict[int, int] = {}
    for spec, page in zip(specs, plan["pages"]):
        title = spec.get("title") or ""
        geom = geom_by_layout.get(spec.get("layout"))
        if not title or not geom:
            continue
        fit = textfit.estimate([{"text": title, "level": 0}], geom["cx"], geom["cy"], 32.0)
        ratio = fit.get("overflow") or 0
        if ratio > 1.0:
            out[spec["page"]] = int(max(0.55, min(0.95, 0.95 / ratio)) * 100000)
    return out


def _attempt_score(fidelity: Optional[Dict[str, object]],
                   render_report: Optional[Dict[str, object]]):
    """Rank build attempts: passed validation, rendered ok, then fewer defects/overflows."""
    if not fidelity:
        return (-1, -1, -99, -99)
    metrics = fidelity.get("metrics", {})
    hard = len((fidelity.get("structural") or {}).get("hard_failures") or [])
    overflow = len(metrics.get("overflow_pages_estimate") or [])
    return (1 if fidelity.get("status") == "pass" else 0,
            1 if (render_report or {}).get("status") == "ok" else 0,
            -hard, -overflow)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AcadTemplate: adapt or generate an editable deck")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--task", default="/input/task.md")
    parser.add_argument("--input-dir", default="/input")
    parser.add_argument("--template")
    parser.add_argument("--source")
    parser.add_argument("--plan", help="page plan JSON for generate mode")
    parser.add_argument("--mode", choices=["adapt", "generate", "auto"], default="auto")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--budget", type=float, default=900.0)
    parser.add_argument("--facts")
    parser.add_argument("--policy")
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(argv)

    clock = time.monotonic()
    deadline = clock + args.budget
    out_dir = os.path.abspath(args.out)
    work_dir = os.path.abspath(args.work)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    stage_times = {}
    stage_start = time.monotonic()

    def stage(name: str) -> None:
        nonlocal stage_start
        now = time.monotonic()
        stage_times[name] = round(now - stage_start, 2)
        stage_start = now

    discovery = inspect_inputs.discover(args.input_dir, args.case, task_path=args.task)
    stage("discover")
    write_json(os.path.join(out_dir, "discovery.json"), discovery)

    roles = discovery.get("roles") or {}
    role_ambiguities = roles.get("ambiguities") or []
    ambiguous_template = any(a.get("kind") == "template_role_ambiguous" for a in role_ambiguities)
    ambiguous_source = any(a.get("kind") == "multiple_source_candidates" for a in role_ambiguities)
    template = args.template or roles.get("template")
    if template is None and not ambiguous_template:
        template = pick_template(discovery)
    source = args.source or roles.get("source")
    if source is None and template and not ambiguous_source:
        source = pick_source(discovery, template)
    mode = args.mode
    if mode == "auto":
        mode = "generate" if (args.plan or not source) else "adapt"

    facts = None
    if args.facts and os.path.exists(args.facts):
        with open(args.facts, "r", encoding="utf-8") as handle:
            facts = json.load(handle)
    constraints = task_constraints.from_case(args.case, args.task)
    write_json(os.path.join(out_dir, "task_constraints.json"), constraints.to_dict())

    outputs = {"case_id": discovery.get("case_id"), "status": "failed", "uncertainty": []}
    if role_ambiguities:
        outputs["uncertainty"].append("input roles not fully resolved: " + json.dumps(
            role_ambiguities, ensure_ascii=False))
    if not template or not os.path.exists(template):
        if ambiguous_template:
            outputs["uncertainty"].append("template role ambiguous; refusing to assume the first .pptx")
        else:
            outputs["uncertainty"].append("no usable template found in the input directory")
        write_json(os.path.join(out_dir, "result.json"),
                   contract_adapter.adapt(args.case, outputs, out_dir)["result"])
        return 2

    profile = template_profile.build_profile(template)
    write_json(os.path.join(out_dir, "template_profile.json"), profile)
    stage("template")

    policy = layout_match.load_policy(args.policy or os.path.join(HERE, "..", "rules", "layout_policy.json"))
    policy = constraints.apply_policy(policy)
    if mode == "adapt":
        if not source:
            outputs["uncertainty"].append("adapt mode requested but no source deck was found")
            write_json(os.path.join(out_dir, "result.json"),
                       contract_adapter.adapt(args.case, outputs, out_dir)["result"])
            return 2
        manifest = content_manifest.deck_manifest(source)
        write_json(os.path.join(out_dir, "content_manifest.json"), manifest)
        layout_plan = layout_match.match(manifest["slides"], profile, policy)
        write_json(os.path.join(out_dir, "layout_plan.json"), layout_plan)
        specs = page_specs_from_manifest(manifest, layout_plan)
        src_pkg = Package(source)
        stage("manifest")
    else:
        materials = [f["path"] for f in discovery["files"] if f.get("role") in ("figure", "paper")]
        manifest = content_manifest.material_manifest(materials)
        write_json(os.path.join(out_dir, "content_manifest.json"), manifest)
        if not args.plan:
            outputs["uncertainty"].append("generate mode needs a page plan; none was supplied")
            write_json(os.path.join(out_dir, "result.json"),
                       contract_adapter.adapt(args.case, outputs, out_dir)["result"])
            return 2
        specs = page_specs_from_plan(args.plan, args.input_dir)
        layout_plan = match_generated(specs, profile, policy)
        for spec, page in zip(specs, layout_plan["pages"]):
            spec["layout"] = spec.get("layout_hint") or page["layout"]
        write_json(os.path.join(out_dir, "layout_plan.json"), layout_plan)
        src_pkg = None
        stage("manifest")

    autofit: Dict[int, Dict[str, int]] = autofit_for_pages(specs, layout_plan)
    for page_no, value in title_autofit(specs, layout_plan, profile).items():
        autofit.setdefault(page_no, {})["title"] = value
    source_pages = len(manifest.get("slides") or []) if mode == "adapt" else None
    plan_conflicts = constraints.check_plan(len(specs), source_pages)
    if plan_conflicts:
        outputs["uncertainty"].append("task constraint conflicts: " +
                                      json.dumps(plan_conflicts, ensure_ascii=False))
        write_json(os.path.join(out_dir, "task_constraints.json"), constraints.to_dict())
    deck_path = os.path.join(out_dir, "adapted.pptx")
    build_result = None
    fidelity = None
    render_report = None
    best: Optional[Dict[str, object]] = None
    best_score = None
    for attempt in range(1, 3):
        if time.monotonic() > deadline - 60:
            outputs["uncertainty"].append("budget exhausted before build attempt %d" % attempt)
            break
        attempt_path = deck_path if attempt == 1 else os.path.join(out_dir, "adapted-repair%d.pptx" % (attempt - 1))
        try:
            builder = build_deck.DeckBuilder(template, profile, policy)
            if src_pkg is not None:
                builder.set_source(src_pkg)
            builder.prepare()
            for spec in specs:
                payload = dict(spec)
                if spec["page"] in autofit:
                    payload["autofit"] = autofit[spec["page"]]
                builder.add_page(payload, spec.get("source_slide_part"), spec.get("objects") or [])
            attempt_build = builder.save(attempt_path)
        except Exception as exc:
            outputs["uncertainty"].append("build attempt %d failed: %r" % (attempt, exc))
            break
        build_result = attempt_build
        build_result["attempt"] = attempt
        write_json(os.path.join(out_dir, "change_log.json"),
                   {"attempt": attempt, "change_log": builder.change_log,
                    "unsupported": builder.unsupported})
        stage("build%d" % attempt)

        import validate_deck
        fidelity = validate_deck.validate(attempt_path, profile, manifest, layout_plan, facts)
        planned_check = check_planned_numbers(specs, attempt_path, validate_deck)
        fidelity["planned_number_check"] = planned_check
        if not planned_check["passed"] and fidelity.get("status") == "pass":
            fidelity["status"] = "partial"
        if not planned_check["passed"]:
            outputs["uncertainty"].append(
                "planned numeric tokens missing from their page: " +
                json.dumps(planned_check["missing"][:8], ensure_ascii=False))
        fidelity["attempt"] = attempt
        write_json(os.path.join(out_dir, "fidelity_report.json"), fidelity)
        stage("validate%d" % attempt)

        needs_repair = []
        too_dense = []
        for item in fidelity["metrics"].get("overflow_pages_estimate", []):
            # autofit can recover a mild overflow; a page needing 2.5x its slot is a
            # content problem the author must solve, and is reported instead of hidden
            if item["ratio"] > 2.5:
                too_dense.append(item["page"])
            else:
                needs_repair.append(item["page"])
        if too_dense:
            outputs["uncertainty"].append(
                "text density exceeds the layout on pages %s; the deck keeps the "
                "source wording and reports the overflow instead of deleting it"
                % sorted(set(too_dense)))
        for item in fidelity["metrics"].get("title_overflow_pages_estimate") or []:
            if item["page"] not in needs_repair:
                needs_repair.append(item["page"])
        if not args.no_render and time.monotonic() < deadline - 5:
            render_dir = os.path.join(out_dir, "render", "attempt%d" % attempt)
            if os.path.isdir(render_dir):
                shutil.rmtree(render_dir, ignore_errors=True)
            render_report = render_check.render(attempt_path, render_dir, dpi=110,
                                                deadline=deadline - 2.0,
                                                expected_pages=len(specs))
            render_report["attempt"] = attempt
            write_json(os.path.join(out_dir, "render_report.json"), render_report)
            stage("render%d" % attempt)
            for page in (render_report.get("text") or {}).get("empty_pages", []) or []:
                if page not in needs_repair:
                    needs_repair.append(page)
        score = _attempt_score(fidelity, render_report)
        if best is None or score >= best_score:
            best = {"deck": attempt_path, "fidelity": fidelity,
                    "render": render_report, "build": build_result}
            best_score = score
        deck_path = attempt_path
        if not needs_repair or attempt == 2:
            break
        body_overflows = {i["page"]: i["ratio"] for i in
                          fidelity["metrics"].get("overflow_pages_estimate") or []}
        title_overflows = {i["page"]: i["ratio"] for i in
                           fidelity["metrics"].get("title_overflow_pages_estimate") or []}
        for page in sorted(set(needs_repair)):
            current = dict(autofit.get(page) or {})
            entry = dict(current)
            ratio = body_overflows.get(page)
            if isinstance(ratio, (int, float)) and ratio > 1.0:
                entry["body"] = max(55000, min(95000, int(current.get("body", 100000) * 0.95 / ratio)))
            tr = title_overflows.get(page)
            if isinstance(tr, (int, float)) and tr > 1.0:
                entry["title"] = max(45000, min(95000, int(current.get("title", 100000) * 0.95 / tr)))
            if not entry:
                entry = {"title": 95000, "body": 90000}
            autofit[page] = entry
        outputs["uncertainty"].append("repaired pages: %s" % sorted(set(needs_repair)))

    if best is not None:
        # a failed or worse second pass must never replace the better verified deck
        deck_path = best["deck"]
        fidelity = best["fidelity"]
        render_report = best["render"]
        build_result = best["build"]
        write_json(os.path.join(out_dir, "fidelity_report.json"), fidelity)
        if render_report is not None:
            write_json(os.path.join(out_dir, "render_report.json"), render_report)
        write_json(os.path.join(out_dir, "change_log.json"),
                   {"attempt": (build_result or {}).get("attempt"),
                    "change_log": (build_result or {}).get("change_log") or [],
                    "unsupported": (build_result or {}).get("unsupported") or []})
    deck_exists = bool(best is not None and os.path.exists(deck_path))

    # migration manifest: one disposition per source shape, from the builder itself
    migration = {"pages": [], "counts": {"total": 0, "placeholder_bound": 0,
                                         "copied_native": 0, "dropped": 0},
                 "dropped": []}
    for entry in (build_result or {}).get("change_log") or []:
        if entry.get("action") != "add_page":
            continue
        disps = entry.get("dispositions") or []
        migration["pages"].append({"page": entry.get("page"), "dispositions": disps})
        for item in disps:
            disposition = item.get("disposition") or ""
            migration["counts"]["total"] += 1
            if disposition.startswith("dropped"):
                migration["counts"]["dropped"] += 1
                migration["dropped"].append({"page": entry.get("page"),
                                             "name": item.get("name"),
                                             "reason": disposition})
            elif "placeholder" in disposition or "fallback" in disposition:
                migration["counts"]["placeholder_bound"] += 1
            elif disposition.startswith("empty_"):
                migration["counts"]["placeholder_bound"] += 1
            else:
                migration["counts"]["copied_native"] += 1
    write_json(os.path.join(out_dir, "migration_manifest.json"), migration)
    if migration["counts"]["dropped"]:
        outputs["uncertainty"].append(
            "source objects not carried over: " + json.dumps(migration["dropped"], ensure_ascii=False))

    # evidence map: page -> real material files, source objects and matched facts
    def _page_text(spec: Dict[str, object]) -> str:
        parts = [str(spec.get("title") or ""), str(spec.get("subtitle") or "")]
        for item in spec.get("body") or []:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
        return "\n".join(parts)

    fact_list = (facts or {}).get("facts") or []
    source_slides = manifest.get("slides") or []
    evidence = []
    for spec, page in zip(specs, layout_plan["pages"]):
        entry: Dict[str, object] = {
            "page": spec["page"], "role": spec.get("role"),
            "layout": spec.get("layout"), "title": spec.get("title"),
            "source_slide": spec.get("source_slide"),
            "notes": bool(spec.get("notes")),
        }
        text = _page_text(spec)
        matched = [f.get("id") for f in fact_list
                   if f.get("must_contain") and all(n in text for n in f["must_contain"])]
        if matched:
            entry["facts"] = matched
        if spec.get("figures"):
            entry["materials"] = [os.path.basename(p) for p in spec["figures"]]
        if spec.get("source_slide") and source_slides:
            slide = source_slides[int(spec["source_slide"]) - 1]
            entry["source_part"] = slide.get("part")
            entry["source_title"] = slide.get("title")
            entry["objects"] = _evidence_objects(slide.get("shapes", []))
            excerpts = [str(s.get("text")) for s in _iter_nested_shapes(slide.get("shapes", []))
                        if s.get("kind") in ("text", "title") and s.get("text")]
            if excerpts:
                entry["source_excerpt"] = " ".join(excerpts)[:160]
        layout_page = next((p for p in layout_plan.get("pages", [])
                            if p.get("page") == spec["page"]), {})
        if layout_page.get("layout_name"):
            entry["layout_name"] = layout_page["layout_name"]
        entry["claim"] = spec.get("title") or ""
        if fidelity and fidelity.get("planned_number_check") is not None:
            entry["numbers_checked"] = bool(fidelity["planned_number_check"].get("passed"))
        evidence.append(entry)
    write_json(os.path.join(out_dir, "evidence_map.json"),
               {"pages": evidence, "template": profile["template"]["path"],
                "template_fonts": profile["template"]["theme_fonts"]})

    previews = []
    preview_source = None
    if render_report and render_report.get("pdf"):
        preview_dir = os.path.join(os.path.dirname(render_report["pdf"]), "previews")
        preview_source = preview_dir
        if os.path.isdir(preview_dir):
            previews = sorted(os.path.join(preview_dir, f) for f in os.listdir(preview_dir)
                              if f.endswith(".png"))

    # the deliverable and its render must be the same bytes
    render_binding = None
    if render_report:
        import hashlib
        deck_sha = hashlib.sha256(open(deck_path, "rb").read()).hexdigest().upper()
        render_sha = render_report.get("deck_sha256")
        render_binding = {"deck_sha256": deck_sha, "render_deck_sha256": render_sha,
                          "same_file": bool(render_sha) and deck_sha == render_sha}
        if render_sha and not render_binding["same_file"]:
            outputs["uncertainty"].append("rendered PDF was produced from a different deck revision")
            render_report["binding_mismatch"] = True
        write_json(os.path.join(out_dir, "render_report.json"), render_report)

    status = "complete"
    if not fidelity or fidelity["status"] != "pass":
        status = "partial"
    if render_report is None or render_report.get("status") != "ok":
        status = "partial"
        outputs["uncertainty"].append("rendering unavailable or failed; previews are absent")
    if build_result and build_result.get("unsupported"):
        status = "partial"
    if plan_conflicts:
        status = "partial"
    if render_report and render_report.get("binding_mismatch"):
        status = "partial"
    actual_pages = None
    if fidelity:
        actual_pages = fidelity["metrics"].get("slide_count")
        deck_conflicts = constraints.check_deck(actual_pages)
        if deck_conflicts:
            status = "partial"
            outputs["uncertainty"].append("deck violates a hard constraint: " +
                                          json.dumps(deck_conflicts, ensure_ascii=False))
    if fidelity and fidelity.get("content_status") not in (None, "pass"):
        status = "partial"
    if migration["counts"]["dropped"]:
        status = "partial"
    if render_report and render_report.get("status") not in (None, "ok"):
        status = "partial"
        outputs["uncertainty"].append(
            "render quality is %s: %s" % (render_report.get("status"),
                                          render_report.get("reasons")))
    write_json(os.path.join(out_dir, "task_constraints.json"), constraints.to_dict())
    if not deck_exists:
        status = "failed"
        outputs["uncertainty"].append(
            "no deck was produced inside the budget; no deliverable path is referenced")
    outputs.update({
        "status": status,
        "page_count": actual_pages if deck_exists else None,
        "deck": deck_path if deck_exists else None,
        "pdf": (render_report or {}).get("pdf") if deck_exists else None,
        "previews": previews if deck_exists else [],
        "evidence": evidence,
        "changes": (build_result or {}).get("change_log") or [],
        "metrics": {
            "stage_seconds": stage_times,
            "wall_seconds": round(time.monotonic() - clock, 2),
            "inheritance_rate": (fidelity or {}).get("metrics", {}).get("inheritance_rate"),
            "facts": (fidelity or {}).get("factual"),
            "planned_numbers": (fidelity or {}).get("planned_number_check"),
            "validation": (fidelity or {}).get("status"),
            "render": (render_report or {}).get("status"),
            "model_requests": "UNKNOWN",
        },
    })
    adapted = contract_adapter.adapt(args.case, outputs, out_dir)
    if adapted.get("kind") != "absent" and not adapted.get("valid", False) and status == "complete":
        status = "partial"
        outputs["status"] = "partial"
        reasons = {"missing": adapted.get("missing"), "unmapped": adapted.get("unmapped"),
                   "violations": adapted.get("violations")}
        outputs["uncertainty"] = list(outputs.get("uncertainty") or []) + [
            "output_contract not satisfied: " + json.dumps(reasons, ensure_ascii=False)]
        adapted = contract_adapter.adapt(args.case, outputs, out_dir)
    violations = adapted.get("violations") or []
    result = adapted["result"]
    write_json(os.path.join(out_dir, "result.json"), result)
    write_json(os.path.join(out_dir, "contract_mapping.json"),
               {"kind": adapted["kind"], "contract_path": adapted["contract_path"],
                "missing": adapted["missing"], "unmapped": adapted["unmapped"],
                "violations": violations, "validation": adapted.get("validation"),
                "valid": adapted.get("valid"), "injected": adapted.get("injected"),
                "conflicts": adapted.get("conflicts"),
                "uncertainty": outputs.get("uncertainty") or [],
                "contract_available": adapted.get("kind") != "absent"})
    print(json.dumps({"status": status, "deck": deck_path if deck_exists else None,
                      "pages": len(specs), "wall_seconds": outputs["metrics"]["wall_seconds"],
                      "contract": adapted["kind"], "contract_valid": adapted.get("valid"),
                      "uncertainty": len(outputs.get("uncertainty") or [])},
                     ensure_ascii=False))
    return 0 if (status in ("complete", "partial") and deck_exists) else 1


if __name__ == "__main__":
    raise SystemExit(main())
