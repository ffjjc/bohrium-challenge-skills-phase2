#!/usr/bin/env python3
"""SciDiagram command line entry point.

    python pipeline.py doctor  --out /app/work
    python pipeline.py intake  --input /input --work /app/work
    python pipeline.py build   --input /input --work /app/work --spec spec.json --out /app/output
    python pipeline.py edit    --input /input --work /app/work --out /app/output --ops ops.json
    python pipeline.py validate --work /app/work --out /app/output
    python pipeline.py demo    --out ./demo-out

Every command is dependency-light and writes machine-readable logs.  Nothing
here reads a network, a personal path, or an environment secret.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from scidiagram import contract, edit, ir as irmod, layout, materials, pdfout, render  # noqa: E402
from scidiagram import svgimport, svgout, util, safety, validate as validate_mod  # noqa: E402
from scidiagram.textmetrics import FontBook  # noqa: E402

RESOURCES = HERE.parent / "resources"
VERSION = "1.2.0"


# --------------------------------------------------------------------------- #
# Shared helpers
# --------------------------------------------------------------------------- #


def _choose_dir(value, fallback_candidates, create=True):
    if value:
        p = Path(value)
    else:
        p = next((Path(c) for c in fallback_candidates if Path(c).exists()), Path(fallback_candidates[-1]))
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


def _json_out(args, payload):
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def _redact(value, home):
    if isinstance(value, str):
        return value.replace(home, "~") if home and home in value else value
    if isinstance(value, list):
        return [_redact(v, home) for v in value]
    if isinstance(value, dict):
        return {k: _redact(v, home) for k, v in value.items()}
    return value


def _env_report(fonts):
    info = render.probe_backends()
    info.update({
        "os": sys.platform,
        "python_executable": sys.executable,
        "cwd": os.getcwd(),
        "fonts": fonts.describe(),
        "scidiagram_version": VERSION,
        "notes": ("cairosvg and Inkscape are optional. PNG falls back to Chrome/Edge, then to the built-in "
                  "Pillow rasteriser; PDF is written by the built-in vector writer (fontTools subsetting) "
                  "and falls back to browser print-to-PDF."),
    })
    # the report travels with the submission: keep capability data, drop the home path
    try:
        home = str(Path.home())
    except Exception:
        home = ""
    return _redact(info, home)


def ensure_digest(input_dir, work, case, log, refresh=False):
    path = Path(work) / "digest.json"
    if path.exists() and not refresh:
        try:
            return util.read_json(path)
        except Exception:
            pass
    t0 = time.perf_counter()
    digest = materials.build_digest(input_dir, work, case.get("case"), log=log)
    digest["built_in_seconds"] = round(time.perf_counter() - t0, 2)
    util.write_json(path, digest)
    log.event("intake", "digest built", evidence=digest["evidence_count"],
              materials=len(digest["materials"]), seconds=digest["built_in_seconds"])
    return digest


def write_brief(case, digest, work):
    lines = ["# Case brief", ""]
    if case.get("case_id"):
        lines.append("- case_id: `%s`" % case["case_id"])
    if case.get("contract"):
        lines.append("- output_contract: %d field(s) from %s" % (len(case["contract"]["fields"]), case.get("contract_source")))
    else:
        lines.append("- output_contract: **not provided** (fallback semantic result will be used)")
    lines.append("- task.md: %s" % ("present" if case.get("task_md") else "missing"))
    lines.append("")
    lines.append("## Materials")
    lines.append("")
    lines.append("| id | file | kind | pages/rows | readable | sha256 |")
    lines.append("|---|---|---|---|---|---|")
    for m in digest.get("materials", []):
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            m["id"], m.get("name"), m.get("kind"), m.get("pages") or m.get("n_rows") or "-",
            "yes" if m.get("read_ok") else "**no**", (m.get("sha256") or "")[:12]))
    lines += ["", "## Evidence ids (first 40 of %d)" % digest.get("evidence_count", 0), ""]
    for e in digest.get("evidence", [])[:40]:
        loc = e.get("locator", {})
        where = ", ".join("%s=%s" % (k, v) for k, v in loc.items() if v not in (None, ""))
        lines.append("- `%s` (%s) %s" % (e["id"], where, (e.get("quote") or "")[:180]))
    if digest.get("warnings"):
        lines += ["", "## Warnings", ""] + ["- " + w for w in digest["warnings"]]
    lines += ["", "## Next step", "",
              "Write an authoring spec (JSON) citing the evidence ids above, then run:", "",
              "```bash", "python pipeline.py build --input <input> --work <work> --spec spec.json --out <output>", "```"]
    util.write_text(Path(work) / "brief.md", "\n".join(lines) + "\n")


def gather_cited(ir):
    cited = set()
    for e in ir.get("entities", []):
        cited.update(e.get("evidence", []))
    for r in ir.get("relations", []):
        cited.update(r.get("evidence", []))
    return cited


def artifact(path, out_dir, fmt, role, **extra):
    p = Path(path)
    rec = {
        "id": fmt,
        "role": role,
        "path": util.rel_posix(p, out_dir),
        "format": fmt,
        "bytes": p.stat().st_size if p.exists() else 0,
        "sha256": util.sha256_file(p) if p.exists() else None,
    }
    rec.update({k: v for k, v in extra.items() if v is not None})
    return rec


DEGRADING_CODES = {"SV014"}


def status_from(validation, exports, has_svg):
    p0 = (validation or {}).get("counts", {}).get("P0", 0)
    if not has_svg:
        return "failed", "No editable SVG source was produced."
    if p0:
        first = next((f for f in validation["findings"] if f["severity"] == "P0"), None)
        return "partial", "P0 findings remain: %s" % (first["message"] if first else "-")
    failed = [k for k, v in (exports or {}).items() if not v.get("ok") and k != "svg"]
    if failed:
        return "partial", "Exports failed: %s" % ", ".join(failed)
    degraded = [f for f in (validation or {}).get("findings", []) if f["code"] in DEGRADING_CODES]
    if degraded:
        return "partial", degraded[0]["message"]
    return "success", "Editable SVG, rendered previews and source mappings produced."


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #


def run_build(args):
    t_start = time.perf_counter()
    input_dir = _choose_dir(args.input, ["/input", "./input"], create=False)
    work = _choose_dir(args.work, ["/app/work", "./work"])
    out = _choose_dir(args.out, ["/app/output", "./output"])
    log = util.RunLog(work / "logs" / ("build-%s.jsonl" % time.strftime("%Y%m%d-%H%M%S")))
    fonts = FontBook()

    case = contract.load_case(input_dir, log)
    digest = ensure_digest(input_dir, work, case, log, refresh=args.refresh)
    spec = util.read_json(args.spec)
    if args.task_type:
        spec["task_type"] = args.task_type
    if args.preset:
        spec.setdefault("export", {})["preset"] = args.preset
    if args.dpi:
        spec.setdefault("export", {})["dpi"] = int(args.dpi)
    if args.formats:
        spec.setdefault("export", {})["formats"] = [f.strip() for f in args.formats.split(",") if f.strip()]
    import copy as _copy

    ablate = getattr(args, "ablate", "none")
    if ablate == "evidence":
        spec = _copy.deepcopy(spec)
        for e in spec.get("entities", []):
            if isinstance(e, dict):
                e["evidence"] = []
                e["confidence"] = "unsupported"
        for r in spec.get("relations", []):
            if isinstance(r, dict):
                r["evidence"] = []
                r["confidence"] = "unsupported"
        spec["uncertainties"] = []

    log.event("spec", "authoring spec loaded", path=str(args.spec),
              entities=len(spec.get("entities", [])), relations=len(spec.get("relations", [])))
    ir, findings = irmod.build_ir(spec, digest, input_dir, RESOURCES, case_id=case.get("case_id"))
    ir["meta"]["spec_path"] = str(args.spec)
    ir["meta"]["build_findings"] = findings
    ir["meta"]["ablation"] = ablate
    for f in findings:
        log.event("ir", f["message"], severity="warn", code=f["code"])

    name = args.name or "figure"
    ev_index = materials.EvidenceIndex(digest, work)

    def produce(options):
        eng = layout.LayoutEngine(ir, fonts=fonts, options=options)
        sc = eng.run()
        info = svgout.write_svg(sc, ir, out / (name + ".svg"))
        exp = {"svg": {"exists": True, "bytes": info["bytes"], "ok": True}}
        png = pdf = None
        if not args.skip_render:
            dpi = int(ir["export_profile"].get("dpi", 300))
            formats = ir["export_profile"].get("formats", ["svg", "png", "pdf"])
            if "png" in formats:
                png = render.render_png(sc, out / (name + ".svg"), out / (name + ".png"), dpi, fonts=fonts, log=log)
                exp["png"] = png
            if "pdf" in formats:
                pdf = render.render_pdf(sc, ir, out / (name + ".svg"), out / (name + ".pdf"), fonts=fonts, log=log)
                exp["pdf"] = pdf
        val = validate_mod.validate(ir, sc, out / (name + ".svg"), ev_index, input_dir, fonts, exp,
                                    skip_layout_checks=(ablate == "layout"),
                                    skip_evidence=(ablate == "evidence"))
        return {"scene": sc, "svg": info, "exports": exp, "validation": val, "png": png, "pdf": pdf}

    best = produce({})
    repair = {"attempted": False, "attempts": 1,
              "before": dict(best["validation"]["counts"]),
              "after": dict(best["validation"]["counts"])}
    need_repair = any(f["code"] in ("SV008", "SV009", "SV010") for f in best["validation"]["findings"])
    if need_repair and not getattr(args, "no_repair", False):
        log.event("repair", "layout issues found; retrying with wider channels", severity="info")
        repair["attempted"] = True
        repair["attempts"] = 2
        alt = produce({"gap_scale": 1.32, "label_scale": 0.94})
        score = lambda v: (v["counts"]["P0"], v["counts"]["P1"], v["counts"]["P2"])
        if score(alt["validation"]) < score(best["validation"]):
            best = alt
            repair["after"] = dict(alt["validation"]["counts"])
            repair["outcome"] = "replacement layout accepted"
        else:
            best = produce({})
            repair["after"] = dict(best["validation"]["counts"])
            repair["outcome"] = "original layout kept (repair did not improve it)"
        log.event("repair", "repair finished: %s" % repair["outcome"],
                  before=repair["before"], after=repair["after"])

    scene = best["scene"]
    svg_info = best["svg"]
    exports = best["exports"]
    validation = best["validation"]
    png_res = best["png"]
    pdf_res = best["pdf"]
    svg_path = out / (name + ".svg")

    ir_rel = "ir.json"
    scene_dump = {
        "width": scene["width"], "height": scene["height"], "scale": scene.get("scale", 1.0),
        "nodes": scene.get("nodes", {}), "edges": scene.get("edges", {}), "groups": scene.get("groups", {}),
        "warnings": scene.get("warnings", []), "metrics": scene.get("metrics", {}),
        "mode": scene.get("mode"),
    }
    util.write_json(out / ir_rel, ir)
    util.write_json(out / "scene.json", scene_dump)
    util.write_json(out / "digest.json", digest)

    util.write_json(out / "validation.json", validation)
    validate_mod.write_report(validation, out / "validation.json")
    log.event("validate", "validation complete", p0=validation["counts"]["P0"],
              p1=validation["counts"]["P1"], p2=validation["counts"]["P2"])

    artifacts = [artifact(svg_path, out, "svg", "editable vector source",
                          width=round(scene["width"], 1), height=round(scene["height"], 1),
                          text_elements=svg_info["text_elements"], groups=svg_info["groups"])]
    if png_res and png_res.get("ok"):
        insp = png_res["inspection"]
        artifacts.append(artifact(out / (name + ".png"), out, "png", "raster preview",
                                  width=insp.get("width"), height=insp.get("height"),
                                  dpi=insp.get("dpi"), backend=png_res["backend"]))
    if pdf_res and pdf_res.get("ok"):
        insp = pdf_res["inspection"]
        artifacts.append(artifact(out / (name + ".pdf"), out, "pdf", "vector export",
                                  width_mm=insp.get("page_mm", [None])[0], height_mm=insp.get("page_mm", [None, None])[1],
                                  fonts_embedded=insp.get("font_files"), backend=pdf_res["backend"]))
    if args.skip_render:
        artifacts.append({"id": "render", "role": "render skipped by request", "path": None, "format": None})

    status, reason = status_from(validation, exports, svg_path.exists())
    summary = ("%s: %d entities, %d relations, %d groups, %d dataset(s); %d evidence citation(s)."
               % (ir.get("title") or "Diagram", len(ir["entities"]), len(ir["relations"]),
                  len(ir["groups"]), len(ir["datasets"]),
                  sum(len(e["evidence"]) for e in ir["entities"]) + sum(len(r["evidence"]) for r in ir["relations"])))
    uncertainties = [dict(u) for u in ir.get("uncertainties", [])]
    for w in scene.get("warnings", []):
        uncertainties.append({"id": "L%d" % (len(uncertainties) + 1), "kind": "layout", "statement": w, "affects": [], "evidence": []})
    for w in digest.get("warnings", []):
        uncertainties.append({"id": "M%d" % (len(uncertainties) + 1), "kind": "material", "statement": w, "affects": [], "evidence": []})

    changes = [{"kind": "repair", **repair}] if repair["attempted"] else []
    result = contract.build_result(
        case, status=status, status_reason=reason, artifacts=artifacts, ir=ir,
        validation=validation, digest=digest, cited_evidence=gather_cited(ir),
        changes=changes, uncertainties=uncertainties, environment=_env_report(fonts),
        task_type=ir.get("task_type", "generate"), summary=summary, out_dir=out,
        extra={"layout": {"mode": scene.get("mode"), "warnings": scene.get("warnings", []),
                          "scale": scene.get("scale", 1.0), "repair": repair},
               "spec": {"path": util.rel_posix(args.spec, out) if Path(args.spec).exists() else str(args.spec),
                        "sha256": util.sha256_file(args.spec) if Path(args.spec).exists() else None},
               "ablation": ablate,
               "fidelity": render.fidelity_report(png_res, pdf_res),
               "semantic_review": (validation or {}).get("semantic_review"),
               "timing": {"seconds": round(time.perf_counter() - t_start, 2)}})
    contract.write_result(result, out)
    file_check = contract.finalize(out, case.get("contract"), result.get("status"))
    if not file_check.get("ok"):
        log.event("contract", "result.json failed re-validation: %s" % file_check.get("errors"),
                  severity="warn")
    log.event("build", "done", status=status, seconds=round(time.perf_counter() - t_start, 2))
    payload = {"status": status, "out": str(out), "svg": str(svg_path), "validation": validation["counts"],
               "png": bool(png_res and png_res.get("ok")), "pdf": bool(pdf_res and pdf_res.get("ok")),
               "repair": repair, "ablation": ablate, "seconds": round(time.perf_counter() - t_start, 2)}
    _json_out(args, payload)
    if not args.json:
        print("\nbuilt %s\n  status: %s\n  P0/P1/P2: %d/%d/%d\n  out: %s\n  seconds: %.1f"
              % (ir.get("title"), status, validation["counts"]["P0"], validation["counts"]["P1"],
                 validation["counts"]["P2"], out, time.perf_counter() - t_start))
    return 0 if status != "failed" else 1


# --------------------------------------------------------------------------- #
# edit
# --------------------------------------------------------------------------- #


def _descendant_ids(svg_text, root_id):
    from lxml import etree

    root = etree.fromstring(svg_text.encode("utf-8"))
    out = set()
    for el in root.iter():
        if isinstance(el.tag, str) and el.get("id") == root_id:
            out.add(root_id)
            for d in el.iter():
                if isinstance(d.tag, str) and d.get("id"):
                    out.add(d.get("id"))
            break
    return out


def run_edit(args):
    t_start = time.perf_counter()
    input_dir = _choose_dir(args.input, ["/input", "./input"], create=False)
    work = _choose_dir(args.work, ["/app/work", "./work"])
    out = _choose_dir(args.out, ["/app/output", "./output"])
    log = util.RunLog(work / "logs" / ("edit-%s.jsonl" % time.strftime("%Y%m%d-%H%M%S")))
    fonts = FontBook()
    case = contract.load_case(input_dir, log)
    digest = ensure_digest(input_dir, work, case, log)

    ops_payload = util.read_json(args.ops)
    ops = ops_payload.get("operations") if isinstance(ops_payload, dict) else ops_payload
    ops = ops or []
    name = args.name or "figure"
    before_svg = Path(args.svg) if args.svg else out / (name + ".svg")
    if not before_svg.exists():
        print("error: source SVG not found: %s" % before_svg, file=sys.stderr)
        return 2
    ir_path = Path(args.ir) if args.ir else out / "ir.json"
    ir = util.read_json(ir_path) if ir_path.exists() else None
    mode = args.mode
    text_only = {"set_label", "set_style", "set_text_attribute", "set_font_size", "delete_element"}
    if mode == "auto":
        mode = "ir" if (ir is not None and any(o.get("op") not in text_only for o in ops)) else "dom"

    before_text = before_svg.read_text(encoding="utf-8")
    before_map = edit.canonical_elements(before_text)
    allowed = set()
    records, warnings, errors = [], [], []

    # keep the pre-edit artifact next to the edited one
    before_base = out / (name + "-before.svg")
    if before_svg.resolve() != before_base.resolve():
        util.write_text(before_base, before_text)

    if mode == "ir" and ir is not None:
        log.event("edit", "applying %d operation(s) to the IR" % len(ops))
        ir2, records, warnings, errors = edit.ir_apply(ir, ops, input_dir)
        scene_old = None
        if (out / "scene.json").exists():
            try:
                scene_old = util.read_json(out / "scene.json")
            except Exception:
                scene_old = None
        pins = edit.pins_from_scene(scene_old) if scene_old and not getattr(args, "no_pins", False) else {}
        pins = edit.apply_moves(pins, ops)
        # scene coordinates are post-scale; the engine works in model units, so
        # divide the pins by the scale the previous render applied.
        base_scale = float((scene_old or {}).get("scale") or 1.0) if pins else 1.0
        if base_scale and base_scale != 1.0:
            pins = {k: (x / base_scale, y / base_scale) for k, (x, y) in pins.items()}
        eng = layout.LayoutEngine(ir2, fonts=fonts, options={"pins": pins, "pin_scale": base_scale})
        scene = eng.run()
        svg_info = svgout.write_svg(scene, ir2, out / (name + ".svg"))
        exports = {"svg": {"exists": True, "bytes": svg_info["bytes"], "ok": True}}
        dpi = int(ir2["export_profile"].get("dpi", 300))
        png_res = render.render_png(scene, out / (name + ".svg"), out / (name + ".png"), dpi, fonts=fonts, log=log)
        pdf_res = render.render_pdf(scene, ir2, out / (name + ".svg"), out / (name + ".pdf"), fonts=fonts, log=log)
        exports.update({"png": png_res, "pdf": pdf_res})
        util.write_json(out / "ir.json", ir2)
        util.write_json(out / "scene.json", {
            "width": scene["width"], "height": scene["height"], "nodes": scene["nodes"],
            "edges": scene["edges"], "groups": scene["groups"], "warnings": scene["warnings"],
            "metrics": scene["metrics"], "mode": scene.get("mode"), "scale": scene.get("scale", 1.0)})
        # allowed change set: edited targets, their relations, groups, legend
        edited_targets = {o.get("target") for o in ops if o.get("target")}
        for op in ops:
            t = op.get("target")
            if t:
                allowed |= _descendant_ids(before_text, "ent-" + util.safe_id(t))
                allowed |= _descendant_ids(before_text, "rel-" + util.safe_id(t))
            if op.get("op") in ("set_data", "set_legend"):
                allowed |= {i for i in before_map if i.startswith(("legend-", "chart-"))}
            if op.get("op") in ("add_entity", "remove_entity", "add_relation", "remove_relation"):
                allowed |= set(scene["nodes"].keys())
        # connectors touch the edited nodes, so their geometry may legitimately change
        for r in ir2["relations"]:
            if r["source"] in edited_targets or r["target"] in edited_targets:
                allowed |= _descendant_ids(before_text, "rel-" + util.safe_id(r["id"]))
        allowed |= {i for i in before_map if i.startswith("grp-")}
        allowed.add("scidiagram-metadata")
        allowed |= {k for k, v in before_map.items() if v["tag"] == "svg"}
        ev_index = materials.EvidenceIndex(digest, work)
        validation = validate_mod.validate(ir2, scene, out / (name + ".svg"), ev_index, input_dir, fonts, exports)
        final_ir = ir2
        final_scene = scene
    else:
        log.event("edit", "applying %d operation(s) in place" % len(ops))
        after_text, records, warnings, touched = edit.dom_apply(before_text, ops, fonts)
        after_text, meta_sync = edit.sync_metadata(after_text, records)
        if meta_sync.get("updated"):
            log.event("edit", "embedded metadata updated for %d field(s)" % meta_sync["updated"])
        util.write_text(out / (name + ".svg"), after_text)
        allowed = set()
        for t in touched:
            if not t:
                continue
            allowed |= {i for i in before_map if i == t or i.startswith(t + "/")}
            allowed |= _descendant_ids(before_text, t)
        allowed.add("scidiagram-metadata")
        allowed |= {i for i in before_map if str(i).startswith("scidiagram-metadata")}
        scene = svgimport.scene_from_svg(out / (name + ".svg"))
        # an external SVG may use markers, CSS, nested transforms or images the
        # internal scene reader cannot reproduce: render the real file instead.
        features = svgimport.unsupported_features(after_text)
        safety_in = safety.scan(before_text)
        safety_out = safety.scan(after_text)
        safety_report = {
            "active": safety_in["active"] + [a for a in safety_out["active"] if a not in safety_in["active"]],
            "external": safety_in["external"] + [e for e in safety_out["external"] if e not in safety_in["external"]],
            "reasons": safety_in["reasons"] + [r for r in safety_out["reasons"] if r not in safety_in["reasons"]],
            "safe_to_open_in_browser": safety_in["safe_to_open_in_browser"] and safety_out["safe_to_open_in_browser"],
            "safe_to_parse": safety_in["safe_to_parse"] and safety_out["safe_to_parse"],
        }
        allow_browser = safety_report["safe_to_open_in_browser"]
        prefer = "browser" if allow_browser else "pillow"
        dpi = int((ir or {}).get("export_profile", {}).get("dpi", 300))
        png_res = render.render_png(scene, out / (name + ".svg"), out / (name + ".png"), dpi,
                                    fonts=fonts, log=log, prefer=prefer, allow_browser=allow_browser)
        pdf_res = render.render_pdf(scene, ir or {"export_profile": {}}, out / (name + ".svg"),
                                    out / (name + ".pdf"), fonts=fonts, log=log, prefer=prefer,
                                    allow_browser=allow_browser)
        exports = {"svg": {"exists": True, "bytes": (out / (name + ".svg")).stat().st_size, "ok": True},
                   "png": png_res, "pdf": pdf_res}
        fidelity = render.fidelity_report(png_res, pdf_res, features, allow_browser,
                                          safety_report["reasons"])
        faithful = fidelity["all_formats_faithful"]
        ev_index = materials.EvidenceIndex(digest, work) if digest else None
        validation = validate_mod.validate(
            {"entities": [], "relations": [], "groups": [], "datasets": [], "title": "",
             "uncertainties": [], "legends": []},
            scene, out / (name + ".svg"), ev_index, input_dir, fonts, exports,
            skip_ir=True, skip_relation_checks=True)
        if features and not faithful:
            validation["findings"].append({"code": "EX004", "severity": "P1",
                                           "message": "The edited SVG uses %s, which the scene rebuild cannot "
                                                      "reproduce; the previews are approximate." % ", ".join(features),
                                           "refs": []})
            validation["counts"]["P1"] = validation["counts"].get("P1", 0) + 1
        if not safety_report["safe_to_open_in_browser"]:
            active = [a["feature"] for a in safety_report["active"]]
            external = [e["feature"] for e in safety_report["external"]]
            active = list(dict.fromkeys(active))
            external = list(dict.fromkeys(external))
            msg = ("The edited SVG was not opened in a browser: %s. The vector file is kept as edited, "
                   "but the previews come from a sanitised rebuild."
                   % "; ".join(filter(None, [
                       "active content: " + ", ".join(active) if active else "",
                       "external references: " + ", ".join(external) if external else ""])))
            validation["findings"].append({"code": "SV017", "severity": "P0" if active else "P1",
                                           "message": msg, "refs": []})
            validation["counts"]["P0" if active else "P1"] = \
                validation["counts"].get("P0" if active else "P1", 0) + 1
            # the edited file could not be opened by an SVG engine, so the run
            # cannot claim the preview is what a reader will see
            refused = True
        else:
            refused = False
        final_ir = ir
        final_scene = scene

    after_text = (out / (name + ".svg")).read_text(encoding="utf-8")
    after_map = edit.canonical_elements(after_text)
    # structural keys ("ent-x/tspan[0]") inherit the permission of their parent
    prefixes = tuple(a + "/" for a in allowed if a)
    if prefixes:
        allowed |= {i for i in before_map if i.startswith(prefixes)}
    # labels and their backgrounds live outside the owner group ("rel-r3-label"),
    # so an edited element also covers its own label primitives
    owners = tuple(a + "-" for a in allowed if a)
    if owners:
        allowed |= {i for i in before_map if i.startswith(owners)}
    diff = edit.diff_elements(before_map, after_map, allowed)
    util.write_json(out / "edit_log.json", {"operations": ops, "records": records,
                                            "warnings": warnings, "errors": errors,
                                            "mode": mode, "diff": diff})
    util.write_json(out / "validation.json", validation)
    validate_mod.write_report(validation, out / "validation.json")

    # before preview (for side-by-side evidence)
    before_png = out / (name + "-before.png")
    try:
        scene_b = svgimport.scene_from_svg(before_base)
        render.render_png(scene_b, before_base, before_png, int((final_ir or {}).get("export_profile", {}).get("dpi", 300)),
                          fonts=fonts, log=log)
    except Exception as exc:
        log.event("edit", "before preview failed: %s" % exc, severity="warn")

    artifacts = [artifact(out / (name + ".svg"), out, "svg", "edited editable source")]
    for f in ("png", "pdf"):
        if exports.get(f, {}).get("ok"):
            insp = exports[f]["inspection"]
            artifacts.append(artifact(out / (name + "." + f), out, f,
                                      "edited preview" if f == "png" else "edited vector export",
                                      width=insp.get("width"), height=insp.get("height"),
                                      width_mm=(insp.get("page_mm") or [None])[0],
                                      backend=exports[f].get("backend")))
    artifacts.append(artifact(before_base, out, "svg", "original source (before edit)"))
    if before_png.exists():
        artifacts.append(artifact(before_png, out, "png", "original preview (before edit)"))

    status, reason = status_from(validation, exports, True)
    failed_ops = [r for r in records if r.get("status") == "error"]
    if failed_ops:
        status = "partial" if status == "success" else status
        reason = (reason + " | " if reason else "") + \
            "%d of %d edit operation(s) failed: %s" % (
                len(failed_ops), len(records),
                "; ".join("%s(%s): %s" % (r.get("op"), r.get("target"), r.get("error")) for r in failed_ops[:3]))
    if diff["unexpected_changes"]:
        status = "partial" if status == "success" else status
        reason += " | %d element(s) changed outside the declared edit scope." % len(diff["unexpected_changes"])
    if locals().get("refused"):
        status = "partial" if status == "success" else status
        reason = (reason + " | " if reason else "") + \
            ("the edited SVG was not opened in a browser because it carries active content or "
             "external references; previews come from a sanitised rebuild")
    uncertainties = [dict(u) for u in (final_ir or {}).get("uncertainties", [])]
    for w in warnings + (final_scene or {}).get("warnings", []):
        uncertainties.append({"id": "E%d" % (len(uncertainties) + 1), "kind": "edit",
                              "statement": w, "affects": [], "evidence": []})
    extra = {"timing": {"seconds": round(time.perf_counter() - t_start, 2)}}
    if mode != "ir":
        extra["fidelity"] = fidelity
        extra["metadata_sync"] = meta_sync
        if fidelity["mode"] != "faithful-svg-engine" and fidelity["features_detected"]:
            uncertainties.append({"id": "E%d" % (len(uncertainties) + 1), "kind": "rendering",
                                  "statement": "The edited SVG uses %s; previews were rebuilt from a simplified "
                                               "scene and may not match the source exactly."
                                               % ", ".join(fidelity["features_detected"]),
                                  "affects": [], "evidence": []})
    result = contract.build_result(
        case, status=status, status_reason=reason, artifacts=artifacts, ir=final_ir,
        validation=validation, digest=digest,
        cited_evidence=gather_cited(final_ir) if final_ir else set(),
        changes={"mode": mode, "operations": records, "diff": diff},
        uncertainties=uncertainties, environment=_env_report(fonts),
        task_type="edit" if mode == "ir" else "edit_dom",
        summary="Edited %s in %s mode: %d operation(s), %d element(s) changed, %.1f%% of elements unchanged."
                % (name, mode, len(records), len(diff["changed"]), diff["unchanged_ratio"] * 100),
        extra=extra, out_dir=out)
    contract.write_result(result, out)
    file_check = contract.finalize(out, case.get("contract"), result.get("status"))
    if not file_check.get("ok"):
        log.event("contract", "result.json failed re-validation: %s" % file_check.get("errors"),
                  severity="warn")
    log.event("edit", "done", status=status, unchanged=diff["unchanged_ratio"],
              unexpected=len(diff["unexpected_changes"]))
    _json_out(args, {"status": status, "diff": {k: diff[k] for k in ("added", "removed", "unchanged_ratio", "unexpected_changes")},
                     "operations": len(records)})
    if not args.json:
        print("\nedited %s (%s)\n  operations: %d\n  unchanged elements: %.1f%%\n  unexpected changes: %d\n  status: %s"
              % (name, mode, len(records), diff["unchanged_ratio"] * 100,
                 len(diff["unexpected_changes"]), status))
    return 0 if status != "failed" else 1


# --------------------------------------------------------------------------- #
# intake / doctor / validate / demo
# --------------------------------------------------------------------------- #


def run_intake(args):
    input_dir = _choose_dir(args.input, ["/input", "./input"], create=False)
    work = _choose_dir(args.work, ["/app/work", "./work"])
    log = util.RunLog(work / "logs" / ("intake-%s.jsonl" % time.strftime("%Y%m%d-%H%M%S")))
    case = contract.load_case(input_dir, log)
    digest = ensure_digest(input_dir, work, case, log, refresh=args.refresh)
    write_brief(case, digest, work)
    util.write_json(work / "case_context.json", {
        "case_id": case.get("case_id"), "case_path": case.get("case_path"),
        "contract": case.get("contract"), "contract_source": case.get("contract_source"),
        "constraints": case.get("constraints"),
        "task_md_chars": len(case.get("task_md") or ""),
    })
    rendered = []
    if args.render_pages:
        pages = [int(p) for p in str(args.render_pages).replace(" ", "").split(",") if p.strip().isdigit()]
        for m in digest.get("materials", []):
            if m.get("kind") == "pdf":
                p = Path(input_dir) / (m.get("rel_path") or m.get("name"))
                res = materials.render_pdf_pages(p, work / "pages", pages)
                rendered = res.get("files", [])
                log.event("intake", "page renders", files=len(rendered), ok=res.get("ok"))
                break
    _json_out(args, {"case_id": case.get("case_id"), "materials": len(digest.get("materials", [])),
                     "evidence": digest.get("evidence_count"), "contract": bool(case.get("contract")),
                     "work": str(work), "pages": rendered})
    if not args.json:
        print("intake complete: %d material(s), %d evidence id(s) -> %s"
              % (len(digest.get("materials", [])), digest.get("evidence_count", 0), work))
        if case.get("contract"):
            print("output_contract fields: %s" % ", ".join(f["name"] for f in case["contract"]["fields"]))
        else:
            print("no output_contract found; result.json will use the fallback semantic schema")
    return 0


def run_doctor(args):
    work = _choose_dir(args.work, ["/app/work", "./work"])
    fonts = FontBook()
    info = _env_report(fonts)
    util.write_json(work / "environment_report.json", info)
    lines = ["# Environment", "", "| item | value |", "|---|---|"]
    for k in ("python", "python_executable", "os", "scidiagram_version", "pillow", "cairosvg",
              "browser", "inkscape", "rsvg_convert", "fonttools", "pdftotext", "pdftoppm"):
        lines.append("| %s | %s |" % (k, info.get(k)))
    lines += ["", "## Fonts", "", "- measurement: %s" % info["fonts"]["measurement"],
              "- CJK font: %s" % info["fonts"]["cjk_font"], "- fonts found: %d" % info["fonts"]["fonts_found"]]
    (work / "environment_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _json_out(args, info)
    if not args.json:
        print("python %s | pillow %s | cairosvg %s | browser %s | fonts %d"
              % (info["python"], info["pillow"], info["cairosvg"], info["browser"], info["fonts"]["fonts_found"]))
        print("report: %s" % (work / "environment_report.json"))
    return 0


def run_validate(args):
    work = _choose_dir(args.work, ["/app/work", "./work"])
    out = _choose_dir(args.out, ["/app/output", "./output"])
    fonts = FontBook()
    ir_path = Path(args.ir) if args.ir else out / "ir.json"
    svg_path = Path(args.svg) if args.svg else out / "figure.svg"
    if not svg_path.exists():
        print("error: SVG not found: %s" % svg_path, file=sys.stderr)
        return 2
    ir = util.read_json(ir_path) if ir_path.exists() else {"entities": [], "relations": [], "groups": [],
                                                           "datasets": [], "legends": [], "uncertainties": [],
                                                           "title": ""}
    scene = svgimport.scene_from_svg(svg_path) if not (out / "scene.json").exists() else util.read_json(out / "scene.json")
    digest_path = Path(args.digest) if args.digest else work / "digest.json"
    digest = util.read_json(digest_path) if digest_path.exists() else None
    ev_index = materials.EvidenceIndex(digest, work) if digest else None
    exports = {"svg": {"exists": True, "bytes": svg_path.stat().st_size, "ok": True}}
    validation = validate_mod.validate(ir, scene, svg_path, ev_index, args.input or None, fonts, exports)
    util.write_json(out / "validation.json", validation)
    validate_mod.write_report(validation, out / "validation.json")
    _json_out(args, validation["counts"])
    if not args.json:
        print("P0/P1/P2: %d/%d/%d -> %s" % (validation["counts"]["P0"], validation["counts"]["P1"],
                                            validation["counts"]["P2"], out / "validation.json"))
    return 0 if validation["ok"] else 1


def run_demo(args):
    demo_dir = Path(__file__).resolve().parent.parent / "examples" / "demo_case"
    out = _choose_dir(args.out, ["./demo-out"])
    work = out / "work"
    spec = demo_dir / "spec.json"
    ns = argparse.Namespace(input=str(demo_dir / "input"), work=str(work), out=str(out),
                            spec=str(spec), name="demo-figure", formats=None, dpi=300,
                            preset=None, skip_render=False, task_type=None, refresh=True, json=args.json)
    rc = run_build(ns)
    return rc


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main(argv=None):
    p = argparse.ArgumentParser(prog="scidiagram", description="Source-grounded scientific diagram generator and editor")
    p.add_argument("--version", action="version", version="SciDiagram %s" % VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--input", help="input directory (default: /input, else ./input)")
        sp.add_argument("--work", help="work directory (default: /app/work, else ./work)")
        sp.add_argument("--out", help="output directory (default: /app/output, else ./output)")
        sp.add_argument("--json", action="store_true", help="print machine-readable summary")

    d = sub.add_parser("doctor", help="probe renderers and fonts")
    d.add_argument("--work", default=None)
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=run_doctor)

    i = sub.add_parser("intake", help="read materials and build the evidence digest")
    common(i)
    i.add_argument("--refresh", action="store_true")
    i.add_argument("--render-pages", default=None, help="comma-separated PDF pages to rasterise for inspection")
    i.set_defaults(func=run_intake)

    b = sub.add_parser("build", help="build a figure from an authoring spec")
    common(b)
    b.add_argument("--spec", required=True)
    b.add_argument("--name", default="figure")
    b.add_argument("--formats", default=None, help="comma list, e.g. svg,png,pdf")
    b.add_argument("--dpi", type=int, default=None)
    b.add_argument("--preset", default=None)
    b.add_argument("--task-type", default=None)
    b.add_argument("--skip-render", action="store_true")
    b.add_argument("--refresh", action="store_true")
    b.add_argument("--no-repair", action="store_true")
    b.add_argument("--ablate", choices=["none", "evidence", "layout"], default="none",
                   help="ablation switch used for fair module comparisons; 'evidence' strips source ids, "
                        "'layout' disables geometry checks")
    b.set_defaults(func=run_build)

    e = sub.add_parser("edit", help="apply source-preserving edits to an existing SVG")
    common(e)
    e.add_argument("--ops", required=True)
    e.add_argument("--svg", default=None)
    e.add_argument("--ir", default=None)
    e.add_argument("--mode", choices=["auto", "dom", "ir"], default="auto")
    e.add_argument("--name", default="figure")
    e.add_argument("--no-pins", action="store_true", help="ablation: re-layout everything instead of preserving positions")
    e.set_defaults(func=run_edit)

    v = sub.add_parser("validate", help="re-run validation on an existing output")
    common(v)
    v.add_argument("--ir", default=None)
    v.add_argument("--svg", default=None)
    v.add_argument("--digest", default=None)
    v.set_defaults(func=run_validate)

    dm = sub.add_parser("demo", help="run the bundled non-official example")
    dm.add_argument("--out", default=None)
    dm.add_argument("--json", action="store_true")
    dm.set_defaults(func=run_demo)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except json.JSONDecodeError as exc:
        print("ERROR: input file is not valid JSON: %s (line %d column %d)"
              % (exc.msg, exc.lineno, exc.colno), file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print("ERROR: required file not found: %s" % exc, file=sys.stderr)
        return 2
    except Exception as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
