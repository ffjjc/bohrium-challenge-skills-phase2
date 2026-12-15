#!/usr/bin/env python3
"""SciChart-Trace entry point.

  run      build, render, validate and report a figure from a case/spec
  validate re-run the independent checks on an existing output directory
  edit     style / annotation / data / foreign-svg edit with fidelity evidence
  probe    write the environment capability report
  selfcheck quick smoke test of the local toolchain

Paths default to the official runtime layout (/input, /app/work, /app/output)
and can be overridden for local testing.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import binding  # noqa: E402
import chart_model  # noqa: E402
import contract_adapter as contract  # noqa: E402
import data_model  # noqa: E402
import editor  # noqa: E402
import environment_probe  # noqa: E402
import export_check  # noqa: E402
import input_reader  # noqa: E402
import provenance  # noqa: E402
import text_coverage  # noqa: E402
import validator  # noqa: E402

VERSION = "1.4.0"
SKILL_ROOT = os.path.dirname(HERE)
PRESETS = os.path.join(SKILL_ROOT, "presets")

MATERIAL_ANOMALIES = {"nonnumeric_cell", "series_all_missing", "error_bounds_missing",
                      "error_magnitude_missing", "unknown_error_kind", "range_needs_bounds"}

# A defect in one of these makes the deliverable untrustworthy, whatever else
# passed: it is a "core" finding and no run may report complete while one exists.
CORE_CHECKS = ("SRC-", "SSG-", "ERR-LOG", "BIND-01", "BIND-02", "BIND-04", "TRA-01",
               "GEO-", "TXT-00",
               "TXT-01", "TXT-02", "TXT-03",
               "EXP-SVG-1", "EXP-SVG-2", "EXP-PNG", "EXP-PDF-1", "REF-01",
               "SEM-01", "SEM-02", "SEM-03", "SEM-06", "SEM-07", "AXIS-01")
# Evidence that could not be judged is a limitation, not a failure. A listed check
# that actually fails still counts as a failure: the list is about unverified
# evidence, never about tolerating a known defect.
AUX_CHECKS = ("EXP-CONS-1", "EXP-CONS-2", "EXP-CONS-3", "TXT-04", "TXT-05",
              "EXP-PDF-2", "EXP-PDF-3", "EXP-SVG-3", "EXP-PNG-DPI",
              "SEM-04", "SEM-05", "GEO-extra", "BIND-03")


def classify(check_id):
    """Which kind of finding a check belongs to: core, auxiliary, or unlisted."""
    base = check_id
    if any(base.startswith(c) for c in CORE_CHECKS):
        return "core"
    if any(base.startswith(c) for c in AUX_CHECKS):
        return "auxiliary"
    return "unclassified"


def core_findings(vrep):
    """Findings that mean the deliverable would be wrong if it shipped.

    A FAIL anywhere is core, even on an auxiliary check: the auxiliary list says
    which evidence may remain unverified, not which defects may be ignored. An
    unlisted check that fails is kept as core too, so a new check cannot slip past.
    """
    out = []
    for ch in vrep.get("checks", []):
        cid = ch["check_id"]
        kind = classify(cid)
        if ch["status"] == "FAIL" or (ch["status"] == "NOT_RUN" and kind != "auxiliary"):
            out.append({"check_id": cid, "status": ch["status"], "kind": kind,
                        "evidence": ch.get("evidence")})
    return out


def auxiliary_findings(vrep):
    """Checks whose evidence could not be judged, limited to the auxiliary list."""
    out = []
    for ch in vrep.get("checks", []):
        cid = ch["check_id"]
        if classify(cid) != "auxiliary":
            continue
        if ch["status"] in ("UNVERIFIED", "NOT_RUN"):
            out.append({"check_id": cid, "status": ch["status"],
                        "evidence": ch.get("evidence"), "reason": ch.get("rule")})
    return out



def get_renderer():
    """matplotlib when it imports, the built-in SVG backend when it does not."""
    try:
        import renderer as impl
        return impl
    except Exception as exc:  # matplotlib missing or broken
        import svg_fallback as impl
        log("matplotlib unavailable (%s); using the built-in SVG backend" % exc)
        return impl


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def log(msg):
    sys.stderr.write("[scichart] %s\n" % msg)


def load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def resolve(base, rel):
    if os.path.isabs(rel):
        return rel
    return os.path.normpath(os.path.join(base, rel))


def _write(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, default=str)
        fh.write("\n")
    os.replace(tmp, path)


# --------------------------------------------------------------------- build

def build(spec, spec_dir, work_dir):
    """Data + chart model. Returns (dataspec, tables, style_name, style, export_cfg)."""
    data_cfg = spec.get("data") or {}
    src = data_cfg.get("source")
    extra_sources = data_cfg.get("sources") or []
    if not src and not extra_sources:
        raise data_model.DataError("spec.data.source is required")
    tables = {}
    # the primary source is read first so that "the first table" is the primary
    # table, whatever order the joined sources were declared in
    primary_id = data_cfg.get("source_id") or "src1"

    def _check_declared_hash(sid_, table, declared):
        if declared and str(declared).lower() != str(table.sha256).lower():
            raise data_model.DataError(
                "source %s: the declared sha256 %r does not match the file %s (%s)"
                % (sid_, declared, table.path, table.sha256))

    if src:
        path = resolve(spec_dir, src)
        if not os.path.isfile(path):
            raise FileNotFoundError("data source not found: %s" % path)
        tables[primary_id] = input_reader.read_table(path, source_id=primary_id,
                                                     sheet=data_cfg.get("sheet"))
        _check_declared_hash(primary_id, tables[primary_id], data_cfg.get("sha256"))
    for s in extra_sources:
        if not isinstance(s, dict) or not s.get("path"):
            raise data_model.DataError(
                "every entry of data.sources needs a path; got %r" % (s,))
        p = resolve(spec_dir, s["path"])
        if not os.path.isfile(p):
            raise FileNotFoundError("data source not found: %s" % p)
        sid_ = s.get("source_id") or os.path.splitext(os.path.basename(p))[0]
        if sid_ in tables:
            raise data_model.DataError(
                "data source id %r is declared more than once (%s); one id must name one table"
                % (sid_, sorted(tables)))
        tables[sid_] = input_reader.read_table(p, source_id=sid_, sheet=s.get("sheet"))
        _check_declared_hash(sid_, tables[sid_], s.get("sha256"))
    source_id = data_cfg.get("source_id") or (next(iter(tables)) if tables else "src1")
    if source_id not in tables:
        raise FileNotFoundError("data source not found: primary source %r" % source_id)
    data_cfg = dict(data_cfg, source_id=source_id)
    table = tables[source_id]
    dataspec = data_model.build_dataspec(tables, data_cfg)
    mcfg = data_cfg.get("matrix")
    if mcfg:
        mat = data_model.build_matrix(table, mcfg)
        dataspec["records"].extend(mat.pop("records", []))
        dataspec["matrix"] = mat
    presets = chart_model.load_presets(PRESETS)
    style_name, style = chart_model.resolve_style(spec, presets)
    export_cfg = chart_model.export_settings(spec)
    return dataspec, tables, style_name, style, export_cfg


STATUS_RANK = {"complete": 0, "partial": 1, "material_missing": 2, "cannot_judge": 2,
               "invalid_input": 2, "validation_failed": 3, "runtime_failure": 4}


def worst_status(*statuses):
    statuses = [s for s in statuses if s]
    if not statuses:
        return "complete"
    return max(statuses, key=lambda s: STATUS_RANK.get(s, 3))


def _status(vrep, artifacts, want, dataspec, refs_ok=True, text_report=None):
    """complete / partial / material_missing / validation_failed, from real evidence.

    A core failure always wins. Among core failures, an absent required thing
    (artifact, format, drawn text) is `material_missing`; a produced figure whose
    independent check failed is `validation_failed`.
    """
    counts = vrep["counts"]
    core = core_findings(vrep)
    present = [f for f in want if artifacts.get(f) and os.path.exists(artifacts[f])]
    if not present or len(present) < len(want):
        return "material_missing" if not present else "partial"
    if not refs_ok:
        return "validation_failed"
    hard = [c for c in core if c["status"] == "FAIL"]
    if hard:
        return "validation_failed"
    text_checks = [c for c in vrep.get("checks", [])
                   if c["check_id"].startswith(("TXT-01", "TXT-02", "TXT-03"))]
    if any(c["status"] == "FAIL" for c in text_checks):
        return "material_missing"
    if any(c["status"] in ("NOT_RUN", "UNVERIFIED") for c in text_checks):
        # text integrity could not be established at all: not a complete figure
        return "partial"
    if text_report and (text_report.get("missing_at_render")
                        or text_report.get("uncovered_before_render")):
        return "material_missing"
    if any(a.get("kind") in MATERIAL_ANOMALIES for a in dataspec.get("anomalies", [])):
        return "partial"
    return "complete"


def _payload(cid, status, spec, dataspec, cov, artifacts, vrep, tables, warnings,
             unavailable):
    fig = spec.get("figure") or {}
    return {
        "case_id": cid,
        "status": status,
        "summary": _summary(spec, dataspec, cov, vrep),
        "figure": {
            "width_mm": fig.get("width_mm"), "height_mm": fig.get("height_mm"),
            "dpi": (spec.get("export") or {}).get("dpi", fig.get("dpi")),
            "preset": fig.get("preset") or spec.get("preset"),
            "files": dict(artifacts),
        },
        "artifacts": dict(artifacts),
        "provenance": [t.meta() for t in tables.values()],
        "notes": _summary(spec, dataspec, cov, vrep)["text"],
        "outputs": {
            "editable_svg": artifacts.get("svg"),
            "exports": {k: v for k, v in artifacts.items() if k != "svg"},
            "previews": [artifacts[f] for f in ("png",) if f in artifacts],
            "status": "present" if artifacts else "absent",
        },
        "deliverables": {
            "editable_source": artifacts.get("svg"),
            "status": status,
            "exports": {k: v for k, v in artifacts.items() if k != "svg"},
        },
        "sources": [t.meta() for t in tables.values()],
        "mapping": "element_mapping.json",
        "validation": {"counts": vrep["counts"], "report": "validation_report.json"},
        "uncertainty": _uncertainty(dataspec, warnings),
        "changes": [],
        "limits": _limits(spec, dataspec) + (
            ["the active backend cannot write: %s" % ", ".join(unavailable)]
            if unavailable else []) + _unverified_limits(vrep),
    }


def _unverified_limits(vrep):
    """One line per check whose evidence could not be judged."""
    out = []
    for f in auxiliary_findings(vrep):
        out.append("%s could not be verified (%s): %s"
                   % (f["check_id"], f["status"], f.get("evidence")))
    for f in core_findings(vrep):
        if f["status"] == "NOT_RUN":
            out.append("%s did not run: %s" % (f["check_id"], f.get("evidence")))
    return out


def _summary(spec, dataspec, cov, vrep):
    panels = ["%s(%s)" % (p["panel_id"], p["mark"]) for p in spec["panels"]]
    return {
        "text": "Rendered %d panel(s): %s from %d numeric record(s)."
                % (len(panels), ", ".join(panels), cov["records_numeric"]),
        "panels": panels,
        "n_series": len(dataspec["series"]),
        "n_elements": cov["records_with_element"],
        "mapping_coverage": cov["ratio"],
        "validation_counts": vrep["counts"],
    }


def _uncertainty(dataspec, warnings):
    out = []
    for a in dataspec.get("anomalies", []):
        out.append({"kind": a["kind"], "detail": a.get("detail") or a.get("series_id"),
                    "resolution": a.get("resolution")})
    for w in warnings[:10]:
        out.append({"kind": "render_warning", "detail": w})
    return out


def _limits(spec, dataspec):
    out = ["axis scaling is recovered from the drawn tick marks; a fit through ticks outside the "
           "data range still constrains it to within 0.5% of the axis span",
           "cross-format consistency compares rasterised ink at 240x180; it catches a replaced "
           "or re-rendered file, not a change below that resolution"]
    if any(p["mark"] == "boxplot" for p in spec["panels"]):
        out.append("box statistics use quartile type 7 with 1.5*IQR whiskers; this is a stated "
                   "convention, not an official requirement")
    if dataspec.get("x", {}).get("kind") in ("numeric", "datetime"):
        out.append("the numeric x axis is drawn and inverted in data units; datetime columns are "
                   "converted to days from the first timestamp")
    if dataspec.get("anomalies"):
        out.append("%d data anomaly/anomalies were reported and kept visible in the result"
                   % len(dataspec["anomalies"]))
        for a in dataspec["anomalies"]:
            if a.get("kind") in MATERIAL_ANOMALIES:
                out.append("the source is missing a %s (%s); the affected point or bar is "
                           "drawn without that information and nothing is filled in, so the "
                           "figure is not complete"
                           % (a.get("kind"), a.get("detail") or a.get("column")
                              or a.get("series_id") or a.get("record_id")
                              or "see the anomalies list"))
    return out


# ----------------------------------------------------------------------- run

def _failure(out_dir, cid, status, message, contract_dict=None, locator=None,
             extra_limits=()):
    """Write the two files a failed run still owes the caller."""
    os.makedirs(out_dir, exist_ok=True)
    payload = {"case_id": cid, "status": status,
               "error": message,
               "notes": message,
               "limits": list(extra_limits) + [
                   "the run stopped before a complete figure could be produced"
                   if status == "runtime_failure" else
                   "the input could not be used as given"],
               "outputs": {"editable_svg": None, "status": "absent"}}
    result, audit = contract.build_result(cid, contract_dict, payload, locator)
    if isinstance(result, dict) and "status" not in result:
        result["status"] = status
    contract.write_audit(out_dir, audit)
    contract.write_atomic(os.path.join(out_dir, "result.json"), result)
    return result, audit


def cmd_run(args):
    t0 = time.time()
    out_dir = args.out
    work_dir = args.work or os.path.join(out_dir, "work")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    log_path = os.path.join(work_dir, "run_log.json")
    run_log = {"started_at": now(), "steps": [], "version": VERSION}

    def step(name, **kw):
        entry = {"step": name, "at": now(), "elapsed_s": round(time.time() - t0, 3)}
        entry.update(kw)
        run_log["steps"].append(entry)

    case = None
    case_path = args.case
    spec = None
    cid = args.case_id or "UNKNOWN"
    try:
        if case_path:
            case = load_json(case_path)
            step("read_case", path=case_path.replace(os.sep, "/"))
        spec = load_json(args.spec)
        spec_dir = os.path.dirname(os.path.abspath(args.spec))
        step("read_spec", path=args.spec.replace(os.sep, "/"))
        if case:
            cid = case.get("case_id") or case.get("caseId") or case.get("id") or cid
        cid = args.case_id or cid or spec.get("case_id") or "UNKNOWN"
    except Exception as exc:
        msg = "%s: %s" % (type(exc).__name__, exc)
        _failure(out_dir, cid, "invalid_input",
                 "the case or the chart spec could not be read: " + msg)
        run_log.update({"finished_at": now(), "status": "invalid_input", "error": msg})
        _write(log_path, run_log)
        print(json.dumps({"status": "invalid_input", "error": msg}, ensure_ascii=False))
        return 3

    contract_dict, locator = (None, None)
    if case:
        contract_dict, locator = contract.find_contract(case)
        step("read_contract", found=bool(contract_dict), locator=locator)

    try:
        dataspec, tables, style_name, style, export_cfg = build(spec, spec_dir, work_dir)
        step("build_data", records=len(dataspec["records"]),
             series=len(dataspec["series"]), categories=len(dataspec["categories"]),
             anomalies=len(dataspec.get("anomalies", [])))
        _write(os.path.join(out_dir, "data_spec.json"), dataspec)
        source_manifest = {
            "sources": [t.meta() for t in tables.values()],
            "units": dataspec["units"],
            "transforms": dataspec["transforms"],
            "join_log": dataspec.get("join_log", []),
            "anomalies": dataspec.get("anomalies", []),
        }
        _write(os.path.join(out_dir, "source_manifest.json"), source_manifest)

        chart_model.validate_spec(spec, dataspec)
        _write(os.path.join(out_dir, "chart_spec.json"), spec)

        mapping = binding.build_mapping(spec, dataspec, style)
        cov = binding.coverage(mapping, dataspec)
        _write(os.path.join(out_dir, "element_mapping.json"), {"mapping": mapping, "coverage": cov})
        _write(os.path.join(out_dir, "provenance_trace.json"),
               provenance.build(dataspec, mapping, source_manifest))
        step("bind", elements=mapping["n_entries"], coverage=cov["ratio"])

        rend = get_renderer()
        render_out = rend.render(spec, dataspec, style_name, style, out_dir, export_cfg,
                                 font_family=(spec.get("figure") or {}).get("font_family", "auto"))
        artifacts = render_out["artifacts"]
        text_report = render_out.get("text_report") or {}
        step("render", artifacts=artifacts, mode=render_out.get("mode"),
             warnings=len(render_out["warnings"]), fonts=render_out["font_families"],
             missing_glyphs=len(text_report.get("missing_at_render") or []))
        _write(os.path.join(out_dir, "text_report.json"), text_report)

        unavailable = [f for f in export_cfg["formats"] if f not in artifacts]
        payload = _payload(cid, "partial", spec, dataspec, cov, artifacts,
                           {"counts": {"PASS": 0, "FAIL": 0, "NOT_RUN": 1, "UNVERIFIED": 0}},
                           tables, render_out["warnings"], unavailable)
        result, audit = contract.build_result(cid, contract_dict, payload, locator)
        _write(os.path.join(out_dir, "result.json"), result)

        vrep = validator.validate(artifacts, dataspec, spec, mapping,
                                  report_json=os.path.join(out_dir, "validation_report.json"),
                                  unavailable=unavailable, out_dir=out_dir, result=result,
                                  text_report=text_report)
        refs = contract.check_references(result, out_dir)
        step("validate", counts=vrep["counts"], refs=refs["checked"],
             core=len(core_findings(vrep)), auxiliary=len(auxiliary_findings(vrep)))

        status = _status(vrep, artifacts, export_cfg["formats"], dataspec, refs["ok"],
                         text_report)
        status_from_checks = status
        payload = _payload(cid, status, spec, dataspec, cov, artifacts, vrep, tables,
                           render_out["warnings"], unavailable)
        payload["auxiliary_checks"] = auxiliary_findings(vrep)
        result, audit = contract.build_result(cid, contract_dict, payload, locator)
        final = worst_status(status, audit["effective_status"])
        if final != (result.get("status") or status):
            # the contract field must say what this run actually is, so rebuild with it
            payload["status"] = final
            result, audit = contract.build_result(cid, contract_dict, payload, locator)
            final = worst_status(final, audit["effective_status"])
        status = final
        audit["status_from_checks"] = status_from_checks
        audit["final_status"] = status
        audit["status_consistent"] = (result.get("status") in (None, status))
        audit["references"] = refs
        audit["validation_counts"] = vrep["counts"]
        audit["core_findings"] = core_findings(vrep)
        audit["auxiliary_findings"] = auxiliary_findings(vrep)
        audit["text_report"] = {"stack": text_report.get("stack"),
                                "missing_at_render": text_report.get("missing_at_render"),
                                "coverage_verified": text_report.get("coverage_verified")}
        audit["artifacts"] = artifacts
        contract.write_audit(out_dir, audit)
        contract.write_atomic(os.path.join(out_dir, "result.json"), result)
        _write_failure(out_dir, status, error=None,
                       limits=payload.get("limits"),
                       details={"validation": vrep["counts"],
                                "core_findings": core_findings(vrep)})
        step("result", contract=audit["mode"], refs=refs, status=status)

        run_log.update({"finished_at": now(), "total_s": round(time.time() - t0, 3),
                        "status": status, "case_id": cid})
        _write(log_path, run_log)
        _write(os.path.join(out_dir, "run_log.json"), run_log)
        print(json.dumps({"status": status, "case_id": cid, "out": out_dir,
                          "validation": vrep["counts"],
                          "contract": audit["mode"],
                          "artifacts": sorted(os.listdir(out_dir)),
                          "elapsed_s": round(time.time() - t0, 3)}, ensure_ascii=False))
        return 0 if status in ("complete", "partial") else 3

    except Exception as exc:
        tb = traceback.format_exc()
        status = "material_missing" if type(exc).__name__ == "RendererUnsupported" \
            else "runtime_failure"
        run_log.update({"finished_at": now(), "status": status,
                        "error": "%s: %s" % (type(exc).__name__, exc), "traceback": tb})
        _write(log_path, run_log)
        _write(os.path.join(out_dir, "run_log.json"), run_log)
        payload = {"case_id": cid, "status": status,
                   "error": "%s: %s" % (type(exc).__name__, exc),
                   "limits": ["the run stopped before a complete figure could be produced"
                              if status == "runtime_failure" else
                              "the requested mark cannot be drawn by the active backend"],
                   "outputs": {"editable_svg": None, "status": "absent"}}
        result, audit = contract.build_result(cid, contract_dict, payload, locator)
        result = dict(result)
        result.setdefault("status", status) if "status" not in result else None
        contract.write_audit(out_dir, audit)
        contract.write_atomic(os.path.join(out_dir, "result.json"), result)
        sys.stderr.write(tb)
        print(json.dumps({"status": status, "error": str(exc)}, ensure_ascii=False))
        return 3 if status == "runtime_failure" else 4


# ------------------------------------------------------------------ validate

def cmd_validate(args):
    d = args.dir
    spec = load_json(os.path.join(d, "chart_spec.json"))
    dataspec = load_json(os.path.join(d, "data_spec.json"))
    mapping = load_json(os.path.join(d, "element_mapping.json"))["mapping"]
    artifacts = {}
    base = (spec.get("export") or {}).get("basename", "figure")
    for fmt in (spec.get("export") or {}).get("formats", ["svg", "png", "pdf"]):
        p = os.path.join(d, "%s.%s" % (base, fmt))
        if os.path.exists(p):
            artifacts[fmt] = p
    result = None
    rp = os.path.join(d, "result.json")
    if os.path.exists(rp):
        try:
            result = load_json(rp)
        except ValueError:
            result = None
    rep = validator.validate(artifacts, dataspec, spec, mapping,
                             report_json=os.path.join(d, "validation_report.json"),
                             out_dir=d, result=result)
    print(json.dumps({"counts": rep["counts"],
                      "report": os.path.join(d, "validation_report.json")},
                     ensure_ascii=False))
    return 0 if rep["counts"]["FAIL"] == 0 else 2


# ----------------------------------------------------------------------- edit

SVG_UNSAFE_HANDLERS = re.compile(r"\bon[a-z]+\s*=", re.I)


def svg_guards(path):
    """Refuse a foreign SVG that would execute or reach outside itself."""
    problems = []
    try:
        raw = open(path, "rb").read(8 * 1024 * 1024)
    except OSError as exc:
        return ["unreadable: %s" % exc]
    text = raw.decode("utf-8", "replace")
    low = text.lower()
    if "<script" in low:
        problems.append("contains a <script> element")
    if SVG_UNSAFE_HANDLERS.search(text):
        problems.append("contains an event-handler attribute such as onclick")
    if "javascript:" in low:
        problems.append("contains a javascript: URL")
    if "<!entity" in low:
        problems.append("declares an XML entity")
    for m in re.finditer(r'(?:xlink:)?href\s*=\s*["\']([^"\']*)["\']', text):
        v = m.group(1).strip()
        if v.startswith("#") or v.startswith("data:"):
            continue
        problems.append("external reference %r" % v[:80])
    return problems


def _remap(paths, stage, final_dir):
    """Point every recorded artifact at the committed directory, not the staging one."""
    out = {}
    for fmt, p in (paths or {}).items():
        if not isinstance(p, str):
            continue
        name = os.path.basename(p)
        cand = os.path.join(final_dir, name)
        out[fmt] = (cand if os.path.exists(cand) else p).replace(os.sep, "/")
    return out


def _write_failure(out_dir, status, error=None, limits=None, refused=None,
                   details=None):
    """A contract may declare only a few fields, so the reason gets its own file.

    A caller that receives an incomplete result has to be able to read why without
    guessing from an exit code.
    """
    if status in (None, "complete"):
        return None
    payload = {"status": status, "error": error, "limits": limits or [],
               "refused": refused or [], "details": details or {}}
    path = os.path.join(out_dir, "failure.json")
    contract.write_atomic(path, payload)
    return path


def _edit_failure(out_dir, cid, status, message, contract_dict=None, locator=None,
                  code=3, limits=None):
    os.makedirs(out_dir, exist_ok=True)
    payload = {"case_id": cid, "status": status, "error": message,
               "summary": {"edit": "not applied"},
               "outputs": {"editable_svg": None, "status": "absent"},
               "limits": limits or ["the edit stopped before a trustworthy result existed"],
               "changes": []}
    result, audit = contract.build_result(cid, contract_dict, payload, locator)
    result = dict(result)
    if "status" not in result:
        result["status"] = status
    audit["final_status"] = status
    audit["failure"] = message
    contract.write_audit(out_dir, audit)
    contract.write_atomic(os.path.join(out_dir, "result.json"), result)
    _write_failure(out_dir, status, message, payload["limits"])
    print(json.dumps({"status": status, "error": message}, ensure_ascii=False))
    return code


def cmd_edit(args):
    t0 = time.time()
    out_dir = args.out
    os.makedirs(out_dir, exist_ok=True)
    cid = getattr(args, "case_id", None) or "UNKNOWN"
    case, contract_dict, locator = None, None, None
    try:
        if getattr(args, "case", None):
            case = json.load(open(args.case, encoding="utf-8"))
            contract_dict, locator = contract.find_contract(case)
        spec = json.load(open(args.spec, encoding="utf-8"))
        ops = json.load(open(args.ops, encoding="utf-8"))
        if case:
            cid = case.get("case_id") or case.get("caseId") or case.get("id") or cid
        cid = getattr(args, "case_id", None) or cid or spec.get("case_id") or "UNKNOWN"
        spec_dir = os.path.dirname(os.path.abspath(args.spec))
    except Exception as exc:
        return _edit_failure(out_dir, cid, "invalid_input",
                             "the case, the spec or the ops could not be read: %s: %s"
                             % (type(exc).__name__, exc), contract_dict, locator)

    try:
        dataspec, tables, style_name, style, export_cfg = build(spec, spec_dir, out_dir)
        chart_model.validate_spec(spec, dataspec)
        rend = get_renderer()

        before = editor.Transaction(os.path.join(out_dir, "before"))
        stage = before.begin()
        rend.render(spec, dataspec, style_name, style, stage, export_cfg,
                    font_family=(spec.get("figure") or {}).get("font_family", "auto"))
        mapping0 = binding.build_mapping(spec, dataspec, style)
        _write(os.path.join(stage, "data_spec.json"), dataspec)
        _write(os.path.join(stage, "chart_spec.json"), spec)
        _write(os.path.join(stage, "element_mapping.json"),
               {"mapping": mapping0, "coverage": binding.coverage(mapping0, dataspec)})
        _write(os.path.join(stage, "provenance_trace.json"),
               provenance.build(dataspec, mapping0,
                                {"sources": [t.meta() for t in tables.values()]}))
        before.commit()
        snap0 = data_model.semantic_snapshot(dataspec)

        change_log, refused = [], []
        new_spec, new_data = spec, dataspec
        if ops.get("style"):
            new_spec, lg = editor.apply_style_edits(new_spec, ops["style"])
            change_log += lg
        if ops.get("annotation"):
            new_spec, lg, new_data = editor.apply_annotation_edits(
                new_spec, ops["annotation"], new_data)
            change_log += lg
        if ops.get("data"):
            new_data, lg = editor.update_data(new_data, ops["data"])
            change_log += lg
        chart_model.validate_spec(new_spec, new_data)
        style2_name, style2 = chart_model.resolve_style(
            new_spec, chart_model.load_presets(PRESETS))
    except editor.EditRefused as exc:
        return _edit_failure(out_dir, cid, "partial",
                             "the edit was refused: %s" % exc, contract_dict, locator,
                             code=2,
                             limits=["the requested edit was not authorised by the material; "
                                     "the original figure is untouched",
                                     str(exc)])
    except Exception as exc:
        traceback.print_exc()
        return _edit_failure(out_dir, cid, "runtime_failure",
                             "%s: %s" % (type(exc).__name__, exc), contract_dict, locator)

    try:
        svg_reports = []
        for item in ops.get("svg") or []:
            src = resolve(spec_dir, item["src"])
            dst = editor.safe_join(out_dir, item.get("dst") or
                                   ("edited_" + os.path.basename(src)), "svg destination")
            rep = editor.apply_svg_ops(src, dst, item.get("ops") or [])
            rep["src"] = src.replace(os.sep, "/")
            rep["dst"] = dst.replace(os.sep, "/")
            svg_reports.append(rep)

        after = editor.Transaction(os.path.join(out_dir, "after"))
        stage2 = after.begin()
        after_render = rend.render(new_spec, new_data, style2_name, style2, stage2, export_cfg,
                                   font_family=(new_spec.get("figure") or {})
                                   .get("font_family", "auto"))
        text_report = after_render.get("text_report") or {}
        mapping1 = binding.build_mapping(new_spec, new_data, style2)
        _write(os.path.join(stage2, "data_spec.json"), new_data)
        _write(os.path.join(stage2, "chart_spec.json"), new_spec)
        _write(os.path.join(stage2, "element_mapping.json"),
               {"mapping": mapping1, "coverage": binding.coverage(mapping1, new_data)})
        _write(os.path.join(stage2, "provenance_trace.json"),
               provenance.build(new_data, mapping1,
                                {"sources": [t.meta() for t in tables.values()]}))
        _write(os.path.join(stage2, "edit_ops.json"), {"ops": ops, "changes": change_log})
        _write(os.path.join(stage2, "text_report.json"), text_report)
        vrep = validator.validate(after_render["artifacts"], new_data, new_spec, mapping1,
                                  report_json=os.path.join(stage2, "validation_report.json"),
                                  out_dir=stage2, text_report=text_report)

        snap1 = data_model.semantic_snapshot(new_data)
        cmp = editor.compare_snapshots(snap0, snap1)
        rec_diff = editor.edited_records(dataspec, new_data)
        val_changes = editor.value_changes(dataspec, new_data)
        scope = editor.verify_change_scope(change_log, val_changes, cmp)
        geo_before = editor.geometry_signature(
            os.path.join(out_dir, "before", "%s.svg" % export_cfg["basename"]))
        geo_after = editor.geometry_signature(
            os.path.join(stage2, "%s.svg" % export_cfg["basename"]))
        gdiff = editor.geometry_diff(geo_before, geo_after)

        accepted = vrep["counts"]["FAIL"] == 0 and scope["ok"] and not refused
        if accepted:
            after.commit()
            after_info = {"committed": True}
            final_dir = os.path.join(out_dir, "after")
        else:
            failed_report = os.path.join(out_dir, "after_failed_validation_report.json")
            src_rep = os.path.join(stage2, "validation_report.json")
            if os.path.exists(src_rep):
                with open(src_rep, "r", encoding="utf-8") as fh:
                    _write(failed_report, json.load(fh))
            after_info = after.rollback()
            final_dir = os.path.join(out_dir, "before")

        final_artifacts = _remap(after_render["artifacts"], stage2, final_dir) if accepted else {}
        status = "complete" if accepted else "validation_failed"
    except editor.EditRefused as exc:
        return _edit_failure(out_dir, cid, "partial", "the svg edit was refused: %s" % exc,
                             contract_dict, locator, code=2)
    except Exception as exc:
        traceback.print_exc()
        return _edit_failure(out_dir, cid, "runtime_failure",
                             "%s: %s" % (type(exc).__name__, exc), contract_dict, locator)

    report = {
        "edit_version": VERSION,
        "case_id": cid,
        "contract_locator": locator,
        "changes": change_log,
        "records_changed": rec_diff,
        "value_changes": val_changes,
        "change_scope": scope,
        "semantic_comparison": {"identical": cmp["identical"], "differences": cmp["differences"]},
        "geometry_comparison": gdiff,
        "svg_edits": svg_reports,
        "validation_after": vrep["counts"],
        "text_after": {"stack": text_report.get("stack"),
                       "missing_at_render": text_report.get("missing_at_render")},
        "transaction": after_info,
        "accepted": accepted,
        "elapsed_s": round(time.time() - t0, 3),
        "artifacts_before": sorted(os.listdir(os.path.join(out_dir, "before")))
        if os.path.isdir(os.path.join(out_dir, "before")) else [],
        "artifacts_after": sorted(os.listdir(os.path.join(out_dir, "after")))
        if os.path.isdir(os.path.join(out_dir, "after")) else [],
        "limits": ["style and annotation edits re-render the figure; byte identity is not "
                   "expected, the scientific snapshot is compared instead",
                   "a failed validation rolls the edit back instead of leaving a half-edited "
                   "directory"],
    }
    _write(os.path.join(out_dir, "edit_report.json"), report)
    payload = {
        "case_id": cid,
        "status": status,
        "summary": {"edit": "applied" if accepted else "rejected",
                    "changes": len(change_log), "semantic_identical": cmp["identical"]},
        "outputs": {"after": final_artifacts, "before": "before/",
                    "editable_svg": final_artifacts.get("svg"),
                    "previews": [final_artifacts[f] for f in ("png",) if f in final_artifacts],
                    "status": "present" if final_artifacts else "absent"},
        "artifacts": final_artifacts,
        "sources": [t.meta() for t in tables.values()],
        "changes": change_log,
        "validation": {"counts": vrep["counts"], "report": "after/validation_report.json"
                       if accepted else None},
        "element_mapping": "after/element_mapping.json" if accepted else None,
        "transaction": after_info,
        "refused": refused,
        "uncertainty": [c for c in auxiliary_findings(vrep)][:8],
        "limits": report["limits"] + (
            ["the edit was applied but its own validation failed, so the previous figure is "
             "kept and the requested change is not delivered"] if not accepted else []),
    }
    result, audit = contract.build_result(cid, contract_dict, payload, locator)
    status = worst_status(status, audit["effective_status"])
    if result.get("status") not in (None, status):
        payload["status"] = status
        result, audit = contract.build_result(cid, contract_dict, payload, locator)
    audit["final_status"] = status
    audit["references"] = contract.check_references(result, out_dir)
    audit["validation_counts"] = vrep["counts"]
    if not audit["references"]["ok"]:
        status = worst_status(status, "validation_failed")
        audit["final_status"] = status
    contract.write_audit(out_dir, audit)
    contract.write_atomic(os.path.join(out_dir, "result.json"), result)
    _write_failure(out_dir, status,
                   error=None if accepted else "the edit was not accepted",
                   limits=report["limits"], refused=refused,
                   details={"validation": vrep["counts"],
                            "core": [c["check_id"] for c in core_findings(vrep)]})
    print(json.dumps({"changes": len(change_log), "accepted": accepted, "status": status,
                      "semantic_identical": cmp["identical"],
                      "geometry_moved": len(gdiff["moved"]), "records_changed": rec_diff,
                      "validation": vrep["counts"],
                      "references_ok": audit["references"]["ok"]}, ensure_ascii=False))
    return 0 if status in ("complete", "partial") and accepted else 2


def cmd_edit_svg(args):
    """Edit a foreign SVG with no chart spec and no data table."""
    t0 = time.time()
    out_dir = args.out
    os.makedirs(out_dir, exist_ok=True)
    cid = getattr(args, "case_id", None) or "UNKNOWN"
    case, contract_dict, locator = None, None, None
    try:
        if getattr(args, "case", None):
            case = json.load(open(args.case, encoding="utf-8"))
            contract_dict, locator = contract.find_contract(case)
            cid = getattr(args, "case_id", None) or case.get("case_id") or cid
        ops = json.load(open(args.ops, encoding="utf-8"))
        src = os.path.abspath(args.src)
        if not os.path.isfile(src):
            raise FileNotFoundError("source svg not found: %s" % src)
        if re.match(r"^[a-z]+://", str(args.src), re.I):
            raise ValueError("a URL is not an editable source: %s" % args.src)
    except Exception as exc:
        return _edit_failure(out_dir, cid, "invalid_input",
                             "the case, the ops or the source svg could not be read: %s: %s"
                             % (type(exc).__name__, exc), contract_dict, locator)

    problems = svg_guards(src)
    if problems:
        return _edit_failure(out_dir, cid, "invalid_input",
                             "the source svg was refused: %s" % "; ".join(problems),
                             contract_dict, locator,
                             limits=["an svg that carries a script, an event handler or an "
                                     "external reference is not opened for editing"])

    try:
        dst_name = args.out_name or ("edited_" + os.path.basename(src))
        dst = editor.safe_join(out_dir, dst_name, "svg destination")
        before_texts = [t.strip() for t in export_check.svg_strings(src) if t.strip()]
        rep = editor.apply_svg_ops(src, dst, (ops or {}).get("ops") or ops)
    except editor.EditRefused as exc:
        return _edit_failure(out_dir, cid, "partial", "the svg edit was refused: %s" % exc,
                             contract_dict, locator, code=2)
    except Exception as exc:
        traceback.print_exc()
        return _edit_failure(out_dir, cid, "runtime_failure",
                             "%s: %s" % (type(exc).__name__, exc), contract_dict, locator)

    after_texts = [t.strip() for t in export_check.svg_strings(dst) if t.strip()]
    previews, preview_note = _svg_previews(dst, out_dir)
    cov = text_coverage.check_texts([{"role": "page", "text": t} for t in after_texts],
                                    _svg_families(dst))
    core = []
    if rep["elements_lost"]:
        core.append({"kind": "elements_lost", "detail": rep["elements_lost"][:6]})
    if not rep["op_applied"]:
        core.append({"kind": "ops_not_applied",
                     "detail": "%d of %d applied" % (len(rep["ops"]), len(ops or []))})
    if cov.get("verified") and cov.get("missing"):
        core.append({"kind": "text_not_renderable", "detail": cov.get("missing_chars")})
    if before_texts and not after_texts:
        core.append({"kind": "text_lost", "detail": "the edited svg has no text"})
    status = "complete" if not core else "validation_failed"
    if not previews["png"] and status == "complete":
        status = "partial"
    audit_limits = [
        "a foreign svg carries no source table, so no value can be recomputed from data: this "
        "run verifies structure, text and the requested edits, not scientific correctness",
        "the source svg is not re-drawn; only the named elements are changed",
    ] + ([preview_note] if preview_note else [])
    if not _svg_families(dst):
        audit_limits.append(
            "the svg names no font-family, so the viewer decides which font draws its text; "
            "the preview uses the renderer default and glyph shapes may differ elsewhere")
    report = {
        "edit_version": VERSION,
        "mode": "foreign_svg",
        "case_id": cid,
        "contract_locator": locator,
        "source": src.replace(os.sep, "/"),
        "output": dst.replace(os.sep, "/"),
        "svg_edits": [rep],
        "text_before": before_texts[:12],
        "text_after": after_texts[:12],
        "text_coverage": {"verified": cov.get("verified"), "missing": cov.get("missing"),
                          "families": _svg_families(dst)},
        "previews": previews,
        "core_findings": core,
        "limits": audit_limits,
        "elapsed_s": round(time.time() - t0, 3),
    }
    _write(os.path.join(out_dir, "edit_report.json"), report)
    payload = {
        "case_id": cid,
        "status": status,
        "summary": {"edit": "applied" if not core else "rejected", "scope": "foreign_svg",
                    "ops": len(rep["ops"])},
        "artifacts": {"svg": dst.replace(os.sep, "/"), **previews},
        "outputs": {"editable_svg": dst.replace(os.sep, "/"),
                    "previews": [p for p in previews.values() if p],
                    "status": "present"},
        "changes": rep["ops"],
        "editable_source": dst.replace(os.sep, "/"),
        "fidelity": {"elements_before": rep["elements_before"],
                     "elements_after": rep["elements_after"],
                     "elements_unchanged": rep["elements_unchanged"],
                     "elements_changed": rep["elements_changed"],
                     "elements_lost": rep["elements_lost"]},
        "validation": {"counts": {}, "text_verified": cov.get("verified"),
                       "core_findings": core},
        "uncertainty": [{"kind": "no_source_data",
                         "detail": "scientific values cannot be recomputed without the source "
                                   "table; only structure and text are checked"}],
        "limits": audit_limits,
    }
    result, audit = contract.build_result(cid, contract_dict, payload, locator)
    status = worst_status(status, audit["effective_status"])
    if result.get("status") not in (None, status):
        payload["status"] = status
        result, audit = contract.build_result(cid, contract_dict, payload, locator)
    audit["final_status"] = status
    audit["references"] = contract.check_references(result, out_dir)
    audit["core_findings"] = core
    if not audit["references"]["ok"]:
        status = worst_status(status, "validation_failed")
        audit["final_status"] = status
    contract.write_audit(out_dir, audit)
    contract.write_atomic(os.path.join(out_dir, "result.json"), result)
    _write_failure(out_dir, status, error=None if not core else "the edited svg was not accepted",
                   limits=audit_limits, details={"core_findings": core})
    print(json.dumps({"mode": "foreign_svg", "status": status,
                      "ops": len(rep["ops"]), "elements_lost": rep["elements_lost"],
                      "png": bool(previews["png"]), "missing_glyphs": cov.get("missing"),
                      "references_ok": audit["references"]["ok"]}, ensure_ascii=False))
    return 0 if status in ("complete", "partial") else 2


def _svg_families(path):
    try:
        from xml.etree import ElementTree as ET
        root = ET.parse(path).getroot()
    except Exception:
        return []
    fams = []
    for el in root.iter():
        v = el.get("font-family") or ""
        style = el.get("style") or ""
        m = re.search(r"font-family\s*:\s*([^;\"]+)", style)
        if m:
            v = (v + "," if v else "") + m.group(1)
        for raw in v.split(","):
            fam = raw.strip().strip("'\"").strip()
            if fam and fam.lower() not in ("sans-serif", "serif", "monospace", "auto",
                                           "inherit", "initial", "system-ui"):
                if fam not in fams:
                    fams.append(fam)
    return fams


def _svg_previews(svg_path, out_dir):
    """Render previews of an edited foreign svg; report honestly when impossible."""
    base = os.path.splitext(os.path.basename(svg_path))[0]
    out = {"png": None, "pdf": None}
    try:
        import cairosvg
    except Exception:
        return out, "no svg rasteriser is installed, so no png/pdf preview could be produced"
    try:
        png = os.path.join(out_dir, base + ".png")
        cairosvg.svg2png(url=svg_path, write_to=png, dpi=200)
        out["png"] = png.replace(os.sep, "/")
    except Exception as exc:
        return out, "png preview failed: %s: %s" % (type(exc).__name__, exc)
    try:
        pdf = os.path.join(out_dir, base + ".pdf")
        cairosvg.svg2pdf(url=svg_path, write_to=pdf)
        out["pdf"] = pdf.replace(os.sep, "/")
    except Exception:
        pass
    return out, "previews are rendered from the edited svg by cairosvg"


# ---------------------------------------------------------------------- probe

def cmd_probe(args):
    data = environment_probe.write_probe(os.path.join(args.out, "environment_report.json"))
    print(json.dumps({"environment": data["environment"],
                      "matplotlib": data["modules"]["matplotlib"],
                      "pandas": data["modules"]["pandas"],
                      "cjk_font": data["fonts"]["best_cjk_family"]}, ensure_ascii=False))
    return 0


def cmd_trace(args):
    """Query the bidirectional provenance trace of a finished output directory."""
    path = os.path.join(args.dir, provenance.TRACE_NAME)
    if not os.path.exists(path):
        print(json.dumps({"status": "not_found", "path": path,
                          "error": "no provenance trace in this output directory"},
                         ensure_ascii=False))
        return 4
    trace = load_json(path)
    if args.element or args.record:
        hit = provenance.lookup(trace, element_id=args.element, record_id=args.record)
        print(json.dumps({"status": "ok", "counts": trace.get("counts"), **hit},
                         ensure_ascii=False, indent=2))
        return 0
    print(json.dumps({"status": "ok", "counts": trace.get("counts"),
                      "sources": trace.get("sources"),
                      "orphan_elements": trace.get("orphan_elements"),
                      "unmapped_numeric_records": trace.get("unmapped_numeric_records")},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_selfcheck(args):
    """Smoke test on a synthetic table, written to a temp directory."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix="scichart_selfcheck_")
    csv_path = os.path.join(tmp, "toy.csv")
    with open(csv_path, "w", encoding="utf-8") as fh:
        fh.write("group,value (mg),sd (mg)\nA,2.0,0.2\nB,4.0,0.3\nC,3.0,0.1\n")
    spec = {
        "schema": "scichart/chart-spec/1.1",
        "case_id": "selfcheck",
        "data": {"source": csv_path, "category_column": "group",
                 "series": [{"series_id": "S1", "column": "value (mg)", "label": "Control",
                             "errors": {"kind": "sd", "column": "sd (mg)"}}]},
        "figure": {"width_mm": 60, "height_mm": 45, "dpi": 200, "preset": "scientific-default"},
        "panels": [{"panel_id": "p1", "mark": "bar", "series": ["S1"],
                    "ylabel": "Mass (mg)", "title": "selfcheck"}],
        "export": {"formats": ["svg", "png", "pdf"], "dpi": 200, "basename": "figure"},
    }
    spec_path = os.path.join(tmp, "spec.json")
    _write(spec_path, spec)
    args2 = argparse.Namespace(spec=spec_path, out=os.path.join(tmp, "out"),
                               work=os.path.join(tmp, "work"), case=None, case_id=None)
    rc = cmd_run(args2)
    rep = load_json(os.path.join(tmp, "out", "validation_report.json"))
    print(json.dumps({"selfcheck_rc": rc, "counts": rep["counts"], "dir": tmp},
                     ensure_ascii=False))
    return 0 if rep["counts"]["FAIL"] == 0 else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="scichart", description="SciChart-Trace")
    ap.add_argument("--version", action="version", version="scichart-trace %s" % VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="build, render, validate, report")
    r.add_argument("--spec", required=True)
    r.add_argument("--case")
    r.add_argument("--case-id")
    r.add_argument("--out", default="/app/output")
    r.add_argument("--work", default=None)
    r.set_defaults(func=cmd_run)

    v = sub.add_parser("validate", help="re-run checks on an output directory")
    v.add_argument("--dir", required=True)
    v.set_defaults(func=cmd_validate)

    e = sub.add_parser("edit", help="apply a fidelity-preserving edit")
    e.add_argument("--spec", required=True)
    e.add_argument("--ops", required=True)
    e.add_argument("--case", default=None, help="case.json carrying the output contract")
    e.add_argument("--case-id", default=None)
    e.add_argument("--out", default="/app/output")
    e.set_defaults(func=cmd_edit)

    g = sub.add_parser("edit-svg", help="edit a foreign svg without a chart spec or a table")
    g.add_argument("--src", required=True)
    g.add_argument("--ops", required=True)
    g.add_argument("--case", default=None, help="case.json carrying the output contract")
    g.add_argument("--case-id", default=None)
    g.add_argument("--out-name", default=None)
    g.add_argument("--out", default="/app/output")
    g.set_defaults(func=cmd_edit_svg)

    p = sub.add_parser("probe", help="environment capability report")
    p.add_argument("--out", default="/app/work")
    p.set_defaults(func=cmd_probe)

    t = sub.add_parser("trace", help="query element-to-source and record-to-element links")
    t.add_argument("--dir", required=True)
    t.add_argument("--element", default=None)
    t.add_argument("--record", default=None)
    t.set_defaults(func=cmd_trace)

    s = sub.add_parser("selfcheck", help="smoke test")
    s.set_defaults(func=cmd_selfcheck)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
