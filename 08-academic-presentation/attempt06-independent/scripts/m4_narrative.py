"""M4 - narrative dependency and content selection.

Selects what goes on stage, what becomes backup material and what is dropped, with a
recorded reason for every claim. Scoring weights are engineering strategy; they are
declared in config/selection_weights.json and never presented as official weights.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

STAGES = ("problem", "background", "gap", "aim", "method", "result", "boundary", "conclusion")

STAGE_HINTS = {
    "problem": ("problem", "challenge", "need", "burden", "issue", "问题", "挑战"),
    "background": ("background", "prior", "previous", "state of the art", "背景"),
    "gap": ("gap", "unclear", "unknown", "remains", "lack", "空白", "尚未"),
    "aim": ("aim", "objective", "here we", "we set out", "goal", "目标"),
    "method": ("method", "we used", "assay", "measured", "synthes", "model", "方法"),
    "result": ("result", "we found", "increased", "decreased", "showed", "结果"),
    "boundary": ("limitation", "only", "cannot", "caveat", "局限", "边界"),
    "conclusion": ("conclusion", "in summary", "together", "conclude", "结论"),
}

EVIDENCE_STRENGTH = {
    "supported": 1.0,
    "supported_with_caveat": 0.8,
    "weak_support": 0.5,
    "insufficient": 0.1,
    "unsupported": 0.0,
}

DEFAULT_WEIGHTS = {
    "evidence": 0.35,
    "audience": 0.25,
    "goal": 0.15,
    "necessity": 0.20,
    "cost": 0.05,
    "redundancy": 0.15,
}

# Editorial priority is optional. It breaks near-ties between supported claims of the
# same stage so a concise secondary result cannot displace the claim the author names
# as the talk's main result. It never overrides the evidence gate.
PRIORITY_BONUS = {
    "primary": 0.06,
    "key": 0.06,
    "secondary": 0.0,
    "optional": -0.04,
}


def priority_bonus(claim: dict) -> float:
    return PRIORITY_BONUS.get(str(claim.get("priority") or "").strip().lower(), 0.0)

GOAL_TAG_MAP = {
    "novelty": {"gap", "aim", "result"},
    "rigour": {"method", "boundary", "result"},
    "feasibility": {"method", "aim"},
    "impact": {"result", "conclusion"},
}


def infer_stage(claim: dict) -> str:
    stage = (claim.get("stage") or "").lower().strip()
    if stage in STAGES:
        return stage
    blob = (C.claim_text(claim) or "").lower()
    for st in STAGES:
        if any(h in blob for h in STAGE_HINTS[st]):
            return st
    return "result"


def infer_tags(claim: dict, stage: str) -> list[str]:
    tags = claim.get("tags")
    if isinstance(tags, list) and tags:
        return [str(t) for t in tags]
    out = {stage}
    if re.search(r"\bmechanis|pathway|binding|kinetic", C.claim_text(claim), re.I):
        out.add("mechanism")
    if re.search(r"\bp\s*[<=]|confidence|significan|n\s*=\s*\d+", C.claim_text(claim), re.I):
        out.add("statistics")
    return sorted(out)


def score_claim(claim: dict, verdict: str, stage: str, tags: list[str], aud: dict,
                selected: list[dict], weights: dict) -> tuple[float, dict]:
    strength = EVIDENCE_STRENGTH.get(verdict, 0.0)
    interest = aud["policy"]["interest_weights"]
    aud_rel = 0.0
    for t in tags:
        aud_rel += interest.get(t, 0.0)
    for k in ("novelty", "rigour", "significance", "progress"):
        if k in interest and k in tags:
            aud_rel += interest[k]
    # The audience profile must change the ranking, not only the wording: an
    # interdisciplinary audience buys more background, a specialist audience more method.
    bg = float(aud["policy"].get("background_ratio") or 0.0)
    depth = float(aud["policy"].get("method_depth") or 3.0)
    if "background" in tags:
        aud_rel += 1.4 * bg - 0.14
    if stage == "method":
        aud_rel += 0.35 * (depth - 2.5) / 1.5
    aud_rel = max(0.0, min(1.0, aud_rel))

    goal_rel = 0.0
    for g, w in aud["goal"]["weights"].items():
        if stage in GOAL_TAG_MAP.get(g, set()):
            goal_rel += w
    goal_rel = min(1.0, goal_rel)

    necessity = 1.0 if stage in ("problem", "aim", "result", "boundary", "conclusion") else 0.6
    if any(claim.get("claim_id") in (s.get("depends_on") or []) for s in selected):
        necessity = min(1.0, necessity + 0.3)

    cost = min(1.0, len(C.claim_text(claim)) / 260.0)

    redundancy = 0.0
    words = set(re.findall(r"[a-z]{4,}", C.claim_text(claim).lower()))
    for s in selected:
        sw = set(re.findall(r"[a-z]{4,}", s.get("text", "").lower()))
        if words and sw:
            redundancy = max(redundancy, len(words & sw) / len(words | sw))

    bonus = priority_bonus(claim)
    score = (weights["evidence"] * strength
             + weights["audience"] * aud_rel
             + weights["goal"] * goal_rel
             + weights["necessity"] * necessity
             - weights["cost"] * cost
             - weights["redundancy"] * redundancy
             + bonus)
    parts = {"evidence": round(strength, 3), "audience_relevance": round(aud_rel, 3),
             "goal_relevance": round(goal_rel, 3), "necessity": round(necessity, 3),
             "cost": round(cost, 3), "redundancy": round(redundancy, 3),
             "priority_bonus": round(bonus, 3)}
    return round(score, 4), parts


def order_by_stage(items: list[dict], ordering: list[str]) -> list[dict]:
    idx = {s: i for i, s in enumerate(ordering)}
    return sorted(items, key=lambda x: (idx.get(x["stage"], len(ordering)), -x["score"]))


def enforce_dependencies(ordered: list[dict]) -> tuple[list[dict], list[str]]:
    """Move a dependency before its dependent when both are main-stage."""
    notes: list[str] = []
    by_id = {x["claim_id"]: i for i, x in enumerate(ordered)}
    for _ in range(len(ordered)):
        changed = False
        for i, item in enumerate(ordered):
            for dep in item.get("depends_on") or []:
                j = by_id.get(dep)
                if j is not None and j > i:
                    ordered.insert(i, ordered.pop(j))
                    notes.append(f"moved {dep} before {item['claim_id']}")
                    by_id = {x["claim_id"]: k for k, x in enumerate(ordered)}
                    changed = True
                    break
            if changed:
                break
        if not changed:
            break
    return ordered, notes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--claims", required=True)
    ap.add_argument("--weights", default=None)
    args = ap.parse_args()

    work = Path(args.work).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M4 narrative selection")

    claims_doc = C.load_json(args.claims)
    cmap = C.load_json(work / "claim-evidence-map.json")
    aud = C.load_json(work / "audience-model.json")
    norm = C.load_json(work / "input-normalized.json")
    if not (claims_doc and cmap and aud and norm):
        log.error("missing upstream artifacts")
        return 2

    weights = dict(DEFAULT_WEIGHTS)
    if args.weights:
        weights.update(C.load_json(args.weights, default={}))

    verdicts = {c["claim_id"]: c["verdict"] for c in cmap["claims"]}
    allowed = {c["claim_id"]: c["allowed_on_main_slide"] for c in cmap["claims"]}
    claims = claims_doc.get("claims", [])

    slide_count = aud["constraints_from_task"]["slide_count"]
    # fixed slides come from the same flags M5 uses, so capacity and the time ledger
    # cannot disagree: default is cover + closing = 2, an agenda counts only when asked.
    norm = C.load_json(work / "input-normalized.json") or {}
    tflags = norm.get("task_flags", {})

    def _flag(name: str, default: bool) -> bool:
        v = (tflags.get(name) or {}).get("value")
        return v if isinstance(v, bool) else default

    fixed_roles = sum(1 for on in (_flag("cover_counted", True), _flag("agenda_counted", False),
                                   _flag("closing_counted", True)) if on)
    main_capacity = max(1, (slide_count or 10) - fixed_roles)
    backup_capacity = int(claims_doc.get("backup_capacity", 3))
    log.kv("slide_count", slide_count)
    log.kv("main_capacity", main_capacity)
    log.kv("backup_capacity", backup_capacity)

    enriched = []
    for c in claims:
        stage = infer_stage(c)
        enriched.append({**c, "stage": stage, "tags": infer_tags(c, stage)})

    scored = []
    selected_ctx: list[dict] = []
    for c in enriched:
        s, parts = score_claim(c, verdicts.get(c["claim_id"], "insufficient"), c["stage"],
                               c["tags"], aud, selected_ctx, weights)
        scored.append({**c, "score": s, "score_parts": parts,
                       "verdict": verdicts.get(c["claim_id"]), "main_allowed": allowed.get(c["claim_id"], False)})

    # A claim authored as "backup": true is never a main-stage candidate, whatever it scores.
    author_backup = [c for c in scored if c.get("backup")]
    candidates = [c for c in scored if not c.get("backup")]

    mandatory = [c for c in candidates
                 if c.get("mandatory") or c.get("stage") in ("problem", "aim", "conclusion")]
    rest = [c for c in candidates if c not in mandatory]

    main, backup, dropped = [], [], []
    for c in author_backup:
        if not c["main_allowed"]:
            # Even a backup slide is a slide: an unsupported claim is not rendered anywhere.
            dropped.append({**c, "decision": "dropped",
                            "reason": f"author-marked backup but not admissible ({c['verdict']})",
                            "admissible": False})
            continue
        backup.append({**c, "decision": "backup", "reason": "author-marked backup slide"})
    for c in mandatory:
        # `mandatory` raises priority only. It never lifts the evidence screen: a mandatory
        # claim that failed the check is reported as a gap, not rendered.
        if c["main_allowed"]:
            main.append(c)
        else:
            dropped.append({**c, "decision": "dropped",
                            "reason": f"mandatory claim not admissible ({c['verdict']}); "
                                      f"reported as a gap rather than shown",
                            "admissible": False, "was_mandatory": True})
    for c in sorted(rest, key=lambda x: -x["score"]):
        if not c["main_allowed"]:
            # An unsupported claim is not rendered at all: a backup slide is still a slide,
            # and showing a number the source does not contain is a liability even if asked.
            dropped.append({**c, "decision": "dropped",
                            "reason": f"not admissible anywhere in the deck ({c['verdict']})"})
            continue
        if len(main) < main_capacity:
            main.append(c)
        elif len(backup) < backup_capacity:
            backup.append({**c, "decision": "backup",
                           "reason": f"below main capacity ({len(main)}/{main_capacity}); kept for Q&A"})
        else:
            dropped.append({**c, "decision": "dropped",
                            "reason": "over capacity and redundant with higher-scoring content"})

    ordered = order_by_stage(main, aud["policy"]["ordering"])
    ordered, dep_notes = enforce_dependencies(ordered)
    for n in dep_notes:
        log.info(f"dependency: {n}")

    log_doc = {
        "_schema": "scholar-narrative/content-selection-log/v1",
        "_note": "Weights are engineering strategy declared in config/selection_weights.json.",
        "weights": weights,
        "audience_profile": aud["profile_key"],
        "capacity": {"slides": slide_count, "fixed": fixed_roles, "main": main_capacity,
                     "backup": backup_capacity, "used_main": len(ordered),
                     "used_backup": len(backup), "dropped": len(dropped)},
        "main_sequence": [{"claim_id": c["claim_id"], "stage": c["stage"], "score": c["score"],
                           "priority": str(c.get("priority") or "unspecified").lower(),
                           "score_parts": c["score_parts"], "verdict": c["verdict"],
                           "depends_on": c.get("depends_on") or [], "text": C.claim_text(c)}
                          for c in ordered],
        "backup": [{"claim_id": c["claim_id"], "stage": c["stage"], "score": c["score"],
                    "reason": c.get("reason"), "text": C.claim_text(c)} for c in backup],
        "dropped": [{"claim_id": c["claim_id"], "stage": c["stage"], "score": c["score"],
                     "reason": c.get("reason"), "text": C.claim_text(c)} for c in dropped],
        "dependency_notes": dep_notes,
        "mandatory_dropped": [c["claim_id"] for c in dropped if c.get("was_mandatory")],
        "not_admissible": [c["claim_id"] for c in dropped if c.get("admissible") is False],
        "comparison_signature": {
            "order": [c["stage"] for c in ordered],
            "ids": [c["claim_id"] for c in ordered],
        },
    }
    C.save_json(work / "content-selection-log.json", log_doc)
    log.kv("main", len(ordered))
    log.kv("backup", len(backup))
    log.kv("dropped", len(dropped))
    log.kv("stage_order", "->".join(log_doc["comparison_signature"]["order"]))
    log.info(f"M4 done in {log.elapsed()}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

