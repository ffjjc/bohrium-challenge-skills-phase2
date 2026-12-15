"""Paper2Deck pipeline entry point.

Stages are separate so a partial run can stop safely and keep real artefacts:
  prepare  -> case contract, capabilities, evidence, template analysis
  build    -> deck.pptx from slide plan
  render   -> PDF/PNG previews
  validate -> science + layout checks
  finalize -> result.json against the real contract

`run` executes them in order and stops on a fatal error, leaving whatever was
really produced on disk.
"""

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    sys.stdout.reconfigure(errors="backslashreplace")
except Exception:
    pass
PY = sys.executable
_END = None


def call(script, *args, timeout=None):
    cmd = [PY, os.path.join(HERE, script)] + [str(a) for a in args]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    t0 = time.time()
    if _END is not None:
        left = _END - time.time()
        if left <= 0:
            return {"cmd": cmd, "exit": 124, "seconds": 0.0, "stdout": "",
                    "stderr": "deadline exceeded before stage"}
        timeout = left if timeout is None else min(timeout, left)
    if timeout is None or timeout <= 0:
        timeout = 300
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=max(1, timeout) if timeout else None, env=env)
    except subprocess.TimeoutExpired as e:
        return {"cmd": cmd, "exit": 124, "seconds": round(time.time() - t0, 2),
                "stdout": (e.stdout or b"").decode("utf-8", "replace").strip()[-800:],
                "stderr": ("timeout after %ss: " % timeout + (e.stderr or b"").decode("utf-8", "replace")).strip()[-800:]}
    return {"cmd": cmd, "exit": p.returncode, "seconds": round(time.time() - t0, 2),
            "stdout": p.stdout.decode("utf-8", "replace").strip()[-800:],
            "stderr": p.stderr.decode("utf-8", "replace").strip()[-800:]}


def prepare(args):
    work = args.work
    os.makedirs(work, exist_ok=True)
    log = []
    log.append(("discover_case", call("discover_case.py", "--case", args.case, "--out", work)))
    log.append(("discover_runtime", call("discover_runtime.py", "--out", work,
                                         *(["--resources", args.resources] if args.resources else []))))
    cc = json.load(open(os.path.join(work, "case_contract.json"), encoding="utf-8"))
    pdfs = [f["path"] for f in cc["files"] if f.get("ext") == ".pdf" and f.get("exists")]
    evidence_paths = []
    for i, pdf in enumerate(pdfs):
        out = os.path.join(work, "source-%d" % (i + 1)) if i else os.path.join(work, "source-1")
        prefix = "S%d-" % (i + 1) if len(pdfs) > 1 else ""
        r = call("extract_paper.py", "--pdf", pdf, "--out", out, "--prefix", prefix)
        log.append(("extract_paper[%d]" % (i + 1), r))
        evidence_paths.append(os.path.join(out, "evidence_index.json"))
    tpl = [f["path"] for f in cc["files"] if f.get("ext") in (".pptx", ".potx") and f.get("exists")]
    if tpl:
        log.append(("inspect_template", call("inspect_template.py", "--pptx", tpl[0], "--out", work)))
    summary = {"stage": "prepare", "evidence": evidence_paths, "template": tpl[:1],
               "steps": log}
    json.dump(summary, open(os.path.join(work, "prepare_log.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    return summary


def defaults(args):
    work = args.work
    plan = args.plan or os.path.join(work, "plan.json")
    claims = args.claims or os.path.join(work, "claims.json")
    template = args.template
    if not template:
        cc_path = os.path.join(work, "case_contract.json")
        if os.path.isfile(cc_path):
            cc = json.load(open(cc_path, encoding="utf-8"))
            files = cc.get("files", [])
            tpl = [f["path"] for f in files if f.get("ext") in (".pptx", ".potx") and f.get("exists")]
            # when editing an existing deck, the real starting deck wins over
            # any separate template file declared in the same case.
            mode = "new"
            if os.path.isfile(plan):
                try:
                    mode = json.load(open(plan, encoding="utf-8")).get("mode", "new")
                except Exception:
                    mode = "new"
            start = [f["path"] for f in files if f.get("concept") == "starting_deck" and f.get("exists")]
            if mode == "edit" and start:
                template = start[0]
            else:
                template = tpl[0] if tpl else None
    return plan, claims, template


def contract_slide_count(work):
    """Expected page count from the real task requirement, never from the deck."""
    p = os.path.join(work, "case_contract.json")
    if os.path.isfile(p):
        cc = json.load(open(p, encoding="utf-8"))
        for c in cc.get("concepts", {}).get("slide_count", []):
            v = c.get("preview")
            try:
                return int(v)
            except (TypeError, ValueError):
                continue
    return None


def run_stage(name, args):
    work = args.work
    plan, claims, template = defaults(args)
    expected = args.expected_slides
    if expected is None:
        expected = contract_slide_count(work)
    if expected is None and os.path.isfile(plan):
        expected = len(json.load(open(plan, encoding="utf-8")).get("slides", [])) or None
    if name == "build":
        r = call("build_deck.py", "--plan", plan, "--out", os.path.join(work, args.deck_name or "deck.pptx"),
                 "--manifest", os.path.join(work, "build_manifest.json"))
    elif name == "render":
        r = call("render_deck.py", "--pptx", os.path.join(work, args.deck_name or "deck.pptx"),
                 "--out", os.path.join(work, "render"), "--timeout", args.timeout,
                 timeout=args.timeout + 15)
        pdf = os.path.join(work, "render", "deck.pdf")
        if os.path.isfile(pdf):
            import shutil
            shutil.copy2(pdf, os.path.join(work, "deck.pdf"))
    elif name == "validate":
        r1 = call("validate_deck.py", "--pptx", os.path.join(work, "deck.pptx"),
                  "--template", template or "", "--expected-slides", expected or "",
                  "--out", os.path.join(work, "layout_validation.json"))
        evs = sorted([os.path.join(work, d, "evidence_index.json") for d in os.listdir(work)
                      if d.startswith("source-") and os.path.isfile(os.path.join(work, d, "evidence_index.json"))])
        ev_args = []
        for e in evs:
            ev_args += ["--evidence", e]
        r2 = call("validate_evidence.py", *ev_args, "--claims", claims,
                  "--out", os.path.join(work, "science_validation.json"))
        r3 = call("validate_pptx_content.py", "--pptx", os.path.join(work, "deck.pptx"),
                  "--claims", claims, *ev_args,
                  "--out", os.path.join(work, "content_validation.json"))
        r4 = call("validate_integrity.py", "--pptx", os.path.join(work, "deck.pptx"),
                  "--claims", claims, *ev_args,
                  "--out", os.path.join(work, "integrity_validation.json"))
        r5 = call("validate_figure_integrity.py", "--pptx", os.path.join(work, "deck.pptx"),
                  "--claims", claims, *ev_args,
                  "--out", os.path.join(work, "figure_integrity_validation.json"))
        r = {"deck": r1, "evidence": r2, "content": r3, "integrity": r4, "figures": r5}
    elif name == "compose":
        integrity = os.path.join(work, "integrity_validation.json")
        figures = os.path.join(work, "figure_integrity_validation.json")
        r = call("compose_result_data.py",
                 "--plan", plan, "--claims", claims,
                 *sum([["--evidence", os.path.join(work, d, "evidence_index.json")] for d in sorted(os.listdir(work))
                       if d.startswith("source-") and os.path.isfile(os.path.join(work, d, "evidence_index.json"))], []),
                 "--build", os.path.join(work, "build_manifest.json"),
                 "--layout", os.path.join(work, "layout_validation.json"),
                 "--science", os.path.join(work, "science_validation.json"),
                 "--content", os.path.join(work, "content_validation.json"),
                 "--integrity", integrity,
                 "--figures", figures,
                 "--render", os.path.join(work, "render", "render_manifest.json"),
                 "--out", os.path.join(work, "result_data.json"),
                 "--evidence-map", os.path.join(work, "evidence_map.json"))
    elif name == "finalize":
        data = args.data or os.path.join(work, "result_data.json")
        artifacts = work
        out_dir = getattr(args, "output_dir", None)
        if out_dir and os.path.abspath(out_dir) != os.path.abspath(work):
            import shutil
            os.makedirs(out_dir, exist_ok=True)
            artifacts = out_dir
            for name, src in (("deck.pptx", os.path.join(work, args.deck_name or "deck.pptx")),
                              ("deck.pdf", os.path.join(work, "deck.pdf")),
                              ("evidence_map.json", os.path.join(work, "evidence_map.json"))):
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(out_dir, name))
        r = call("finalize_result.py", "--case-contract", os.path.join(work, "case_contract.json"),
                 "--artifacts", artifacts, "--data", data,
                 "--out", os.path.join(artifacts, "result.json"))
    else:
        raise SystemExit("unknown stage: %s" % name)
    return r


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prepare")
    p.add_argument("--case", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--resources", default=None)

    for name in ("build", "render", "validate", "compose", "finalize", "run"):
        q = sub.add_parser(name)
        q.add_argument("--work", required=True)
        q.add_argument("--plan", default=None)
        q.add_argument("--claims", default=None)
        q.add_argument("--data", default=None)
        q.add_argument("--template", default=None)
        q.add_argument("--expected-slides", type=int, default=None)
        q.add_argument("--deck-name", default=None)
        q.add_argument("--deadline", type=int, default=900)
        q.add_argument("--timeout", type=int, default=300)
        q.add_argument("--output-dir", default=None)
        if name == "run":
            q.add_argument("--case", default=None)
            q.add_argument("--resources", default=None)

    args = ap.parse_args()
    started = time.time()
    if args.cmd == "prepare":
        s = prepare(args)
        print(json.dumps({"evidence": s["evidence"], "template": s["template"],
                          "steps": [x[0] for x in s["steps"]]}, ensure_ascii=False))
        return
    if args.cmd == "run":
        global _END
        _END = started + args.deadline
        os.makedirs(args.work, exist_ok=True)
        log = {"schema": "paper2deck/run-log/v1", "stages": {}, "stopped_at": None, "reason": None}
        if args.case:
            try:
                prepare(argparse.Namespace(work=args.work, case=args.case, resources=args.resources))
            except Exception as e:
                log["stopped_at"] = "prepare"
                log["reason"] = "%s: %s" % (type(e).__name__, e)
                json.dump(log, open(os.path.join(args.work, "run_log.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                print(json.dumps(log, ensure_ascii=False))
                sys.exit(1)
        failed = []
        for stage in ("build", "render", "validate", "compose", "finalize"):
            left = args.deadline - (time.time() - started)
            if left <= 0:
                log["stopped_at"] = stage
                log["reason"] = "deadline"
                failed.append(stage)
                break
            args.timeout = max(5, int(left))
            try:
                r = run_stage(stage, args)
            except Exception as e:
                r = {"exit": 1, "error": "%s: %s" % (type(e).__name__, e)}
            log["stages"][stage] = r
            if isinstance(r, dict) and r.get("exit"):
                failed.append(stage)
            print(json.dumps({stage: r}, ensure_ascii=False)[:1500])
            if stage == "build" and isinstance(r, dict) and r.get("exit"):
                log["stopped_at"] = "build"
                log["reason"] = "build failed; no deck to validate"
                break
        log["failed_stages"] = failed
        log["exit"] = 1 if failed else 0
        json.dump(log, open(os.path.join(args.work, "run_log.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(json.dumps({"run_exit": log["exit"], "failed_stages": failed}, ensure_ascii=False))
        sys.exit(log["exit"])
    r = run_stage(args.cmd, args)
    print(json.dumps(r, ensure_ascii=False)[:1500])
    sys.exit(r.get("exit") if isinstance(r, dict) else 1)


if __name__ == "__main__":
    main()
