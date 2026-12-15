"""run_case - end-to-end pipeline for one case.

Calls each module as a separate process, the way an executing agent would, and stops
at the first hard failure - but always writes a result.json that states what happened and
keeps every artifact produced before the stop. Ablations are real pipeline variants: they
mutate the intermediate artifacts between stages and record that they did so.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402

ARTIFACTS = [
    "presentation.pptx", "presentation.pdf", "speaker-notes.md", "speaker-notes.json",
    "qa-preparation.md", "qa-preparation.json", "backup-material.md", "slide-plan.json",
    "evidence-ledger.json", "claim-evidence-map.json", "content-selection-log.json",
    "template-usage.json", "render-report.json", "quality-report.json", "change-log.json",
    "audience-model.json", "input-normalized.json", "output-contract-schema.json",
    "result.json",
]

NEUTRAL_POLICY = {
    "background_ratio": 0.15, "method_depth": 3, "jargon_policy": "define_key",
    "evidence_preference": "effect_size",
    "ordering": ["problem", "aim", "method", "result", "boundary", "conclusion"],
    "limitation_emphasis": "medium", "qa_focus": ["limitations"],
    "interest_weights": {"background": 0.2, "method": 0.2, "result": 0.2, "limitation": 0.2, "novelty": 0.2},
}

# Intermediate files a previous run may have left behind. They are removed before a new
# run so an old artifact can never be mistaken for a fresh one.
STALE_PRODUCTS = ["input-normalized.json", "output-contract-schema.json", "capabilities.json",
                  "m1-status.json", "m2-status.json", "evidence-ledger.json", "claim-evidence-map.json",
                  "audience-model.json", "content-selection-log.json", "slide-plan.json",
                  "speaker-notes.json", "speaker-notes.md", "qa-preparation.json", "qa-preparation.md",
                  "backup-material.md", "template-usage.json", "quality-report.json", "render-report.json",
                  "change-log.json", "m9-status.json", "pipeline-status.json", "result.json",
                  "presentation.pptx", "presentation.pdf"]


def step(name: str, cmd: list[str], log: C.RunLog, timeout: float | None = None) -> tuple[int, float]:
    t0 = time.time()
    log.info(f"STEP {name}: {' '.join(Path(c).name if i == 0 else c for i, c in enumerate(cmd))}")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
        rc, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", f"timeout after {timeout}s"
    except FileNotFoundError as exc:
        rc, out, err = 127, "", f"not found: {exc}"
    dt = time.time() - t0
    for line in out.strip().splitlines()[-3:]:
        log.info(f"  out| {line}")
    if rc != 0:
        for line in err.strip().splitlines()[-5:]:
            log.error(f"  err| {line}")
    log.kv(f"{name}_exit", rc)
    log.kv(f"{name}_seconds", round(dt, 2))
    return rc, dt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case-dir", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--claims", default=None,
                    help="claims JSON; defaults to <work>/claims.json (written by the agent, never in /input)")
    ap.add_argument("--template", default=None)
    ap.add_argument("--starting-deck", default=None)
    ap.add_argument("--font", default=None)
    ap.add_argument("--deadline-seconds", type=float, default=0.0)
    ap.add_argument("--ablate", default="")
    ap.add_argument("--skip-render", action="store_true")
    args = ap.parse_args()

    case_dir = Path(args.case_dir).resolve()
    work = Path(args.work).resolve()
    out = Path(args.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    claims = Path(args.claims).resolve() if args.claims else (work / "claims.json")

    log = C.RunLog(work / "run.log")
    log.section(f"RUN START {case_dir.name}")
    log.kv("case_dir", str(case_dir))
    log.kv("work", str(work))
    log.kv("out", str(out))
    log.kv("claims", str(claims))
    log.kv("ablations", args.ablate or "none")
    t_start = time.time()

    removed = []
    for name in STALE_PRODUCTS:
        for base in (work, out):
            p = base / name
            if p.is_file():
                p.unlink()
                removed.append(str(p.relative_to(base)))
    if removed:
        log.warn(f"removed {len(removed)} product(s) from an earlier run before starting: {sorted(set(removed))}")

    py = sys.executable
    abl = {a.strip().lower() for a in args.ablate.split(",") if a.strip()}
    deadline = args.deadline_seconds

    def remaining() -> float | None:
        if deadline <= 0:
            return None
        return max(1.0, deadline - (time.time() - t_start))

    def out_of_time() -> bool:
        if deadline <= 0:
            return False
        spent = time.time() - t_start
        if spent >= deadline:
            log.warn(f"deadline {deadline:.1f}s reached after {spent:.1f}s; stopping before the next stage")
            return True
        return False

    deck_cmd = [py, str(HERE / "m7_deck.py"), "--work", str(work),
                "--out", str(out / "presentation.pptx"), "--claims", str(claims)]
    if args.template:
        deck_cmd += ["--template", str(Path(args.template).resolve())]
    kept_slides = 0
    if args.starting_deck:
        deck_cmd += ["--starting-deck", str(Path(args.starting_deck).resolve())]
        # slides kept from the starting deck count toward the declared page count and the
        # speaking budget, so the plan has to know how many there are
        try:
            from pptx import Presentation
            kept_slides = len(Presentation(str(Path(args.starting_deck).resolve())).slides)
        except Exception as exc:  # pragma: no cover - unreadable deck is reported by M7
            log.warn(f"could not count starting-deck slides: {exc}")
    if args.font:
        deck_cmd += ["--font", args.font]

    def apply_ablation(key: str) -> None:
        if key == "a1":
            m = C.load_json(work / "claim-evidence-map.json")
            for c in m["claims"]:
                c["verdict"] = "supported"
                c["required_caveat"] = None
                c["allowed_on_main_slide"] = True
            m["ablation"] = "A1 semantic verification disabled"
            C.save_json(work / "claim-evidence-map.json", m)
            log.warn("ABLATION A1: all claim verdicts forced to supported (semantic screen removed)")
        elif key == "a2":
            aud = C.load_json(work / "audience-model.json")
            aud["policy"].update(NEUTRAL_POLICY)
            aud["profile_key"] = "ablated_neutral"
            aud["ablation"] = "A2 audience adaptation disabled"
            C.save_json(work / "audience-model.json", aud)
            log.warn("ABLATION A2: audience policy replaced with a neutral profile")
        elif key == "a3":
            plan = C.load_json(work / "slide-plan.json")
            plan["budget"]["speaking_s"] = 100000.0
            plan["budget"]["content_s"] = 100000.0
            plan["conflicts"] = [c for c in plan.get("conflicts", [])
                                 if c.get("type") not in ("time_compression", "budget_overrun")]
            plan["ablation"] = "A3 time constraint disabled"
            C.save_json(work / "slide-plan.json", plan)
            log.warn("ABLATION A3: speaking budget lifted; time conflicts removed")

    stages: list[tuple[str, list[str], str | None, float]] = [
        ("M1", [py, str(HERE / "m1_contract.py"), "--case-dir", str(case_dir),
                "--work", str(work), "--out", str(out)], None, 120),
        ("M2", [py, str(HERE / "m2_evidence.py"), "--work", str(work)], None, 240),
        ("M2b", [py, str(HERE / "m2b_claim_check.py"), "--work", str(work),
                 "--claims", str(claims)], None, 120),
        ("M3", [py, str(HERE / "m3_audience.py"), "--work", str(work)], "a1", 60),
        ("M4", [py, str(HERE / "m4_narrative.py"), "--work", str(work), "--claims", str(claims)], "a2", 60),
        ("M5", [py, str(HERE / "m5_plan.py"), "--work", str(work), "--claims", str(claims),
                "--kept-slides", str(kept_slides)], None, 60),
        ("M6", [py, str(HERE / "m6_notes.py"), "--work", str(work), "--claims", str(claims)], "a3", 90),
        ("M2b-QA", [py, str(HERE / "m2b_claim_check.py"), "--work", str(work),
                    "--claims", str(claims), "--qa", str(work / "qa-preparation.json")], None, 120),
        ("M7", deck_cmd, None, 180),
    ]

    timed_out = False
    failure: tuple[str, int] | None = None
    for name, cmd, hook, tmo in stages:
        if out_of_time():
            timed_out = True
            break
        if hook and hook in abl:
            apply_ablation(hook)
        lim = remaining()
        rc, _ = step(name, cmd, log, timeout=min(tmo, lim) if lim else tmo)
        if rc != 0:
            failure = (name, rc)
            log.error(f"{name} failed (exit {rc}); stopping and recording a partial result")
            break

    if failure is None and not timed_out:
        if "a4" not in abl:
            for name, cmd, tmo in (
                ("M8a", [py, str(HERE / "m8_verify.py"), "--work", str(work),
                         "--pptx", str(out / "presentation.pptx"), "--claims", str(claims)], 120),
                ("M8b", [py, str(HERE / "m8b_render.py"), "--work", str(work),
                         "--pptx", str(out / "presentation.pptx"), "--out-dir", str(out)], 420),
            ):
                if name == "M8b" and args.skip_render:
                    log.warn("render skipped on request; result will be marked partial")
                    continue
                if out_of_time():
                    timed_out = True
                    break
                lim = remaining()
                rc, _ = step(name, cmd, log, timeout=min(tmo, lim) if lim else tmo)
                if name == "M8b" and rc not in (0, 1):
                    log.warn(f"render stage exited {rc}; continuing to serialise an honest partial result")
        else:
            log.warn("ABLATION A4: verification and repair stage skipped")

    # copy the artifact set next to the result, then serialise
    for name in ARTIFACTS:
        src = work / name
        if src.is_file() and not (out / name).exists():
            shutil.copy2(src, out / name)

    repairs = (C.load_json(work / "template-usage.json") or {}).get("repairs", [])
    C.save_json(work / "change-log.json", {
        "_schema": "scholar-narrative/change-log/v1",
        "items": [{"stage": "M7", **r} for r in repairs],
        "ablations": sorted(abl),
        "note": "Only changes actually applied to the deck are listed.",
    })
    shutil.copy2(work / "change-log.json", out / "change-log.json")

    # status vocabulary: success | partial | material_missing | insufficient_evidence | failed
    m2stat = C.load_json(work / "m2-status.json") or {}
    if failure is not None:
        fname, frc = failure
        if fname == "M2":
            run_status = "material_missing"
        elif fname in ("M2b", "M2b-QA", "M4", "M5"):
            run_status = "insufficient_evidence"
        else:
            run_status = "failed"
        fail_reason = f"{fname} exited {frc}"
    elif timed_out:
        run_status = "partial"
        fail_reason = None
    elif m2stat.get("status") == "degraded":
        run_status = "partial"
        fail_reason = None
    else:
        run_status = "success"
        fail_reason = None

    m9_cmd = [py, str(HERE / "m9_emit.py"), "--work", str(work), "--out", str(out),
              "--run-status", run_status]
    if fail_reason:
        m9_cmd += ["--failure-reason", fail_reason]
    if timed_out:
        m9_cmd += ["--partial-reason", f"DEADLINE_REACHED after {round(time.time() - t_start, 1)}s"]
    rc, _ = step("M9", m9_cmd, log, timeout=90)

    total = round(time.time() - t_start, 1)
    C.save_json(work / "pipeline-status.json", {
        "status": "failed" if failure else ("partial" if timed_out or run_status == "partial" else "ok"),
        "run_status": run_status,
        "failed_stage": failure[0] if failure else None,
        "failed_exit": failure[1] if failure else None,
        "ablations": sorted(abl), "seconds": total,
        "case": case_dir.name, "timed_out": timed_out,
        "result_json": (out / "result.json").is_file(),
    })
    log.section(f"RUN END {case_dir.name} in {total}s status={run_status}"
                f"{' (FAILED at ' + failure[0] + ')' if failure else ''}{' (deadline)' if timed_out else ''}")
    if failure is not None:
        return 1
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
