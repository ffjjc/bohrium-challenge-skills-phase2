"""M3 - audience and goal model.

The profile is an engineering policy, not an official weighting. Every profile changes
concrete planning parameters (background share, method depth, jargon handling, evidence
preference, ordering, limitation emphasis, QA focus) so that a different audience
produces a materially different deck rather than a renamed one.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

PROFILES: dict[str, dict] = {
    "group_meeting": {
        "label": "课题组组会",
        "prior_knowledge": "high",
        "interest": {"method": 0.30, "progress": 0.25, "result": 0.25, "limitation": 0.15, "background": 0.05},
        "background_ratio": 0.08,
        "method_depth": 4,
        "jargon_policy": "assume",
        "evidence_preference": "mechanism",
        "ordering": ["problem", "aim", "method", "result", "boundary", "conclusion"],
        "limitation_emphasis": "medium",
        "qa_focus": ["method_choice", "controls", "next_steps", "failure_modes"],
    },
    "thesis_defense": {
        "label": "学位答辩",
        "prior_knowledge": "medium",
        "interest": {"novelty": 0.30, "result": 0.25, "boundary": 0.25, "method": 0.15, "background": 0.05},
        "background_ratio": 0.18,
        "method_depth": 3,
        "jargon_policy": "define_key",
        "evidence_preference": "effect_size",
        "ordering": ["problem", "gap", "aim", "method", "result", "boundary", "conclusion"],
        "limitation_emphasis": "high",
        "qa_focus": ["novelty", "statistics", "limitations", "generalisability"],
    },
    "grant_review": {
        "label": "项目或同行评审",
        "prior_knowledge": "high",
        "interest": {"result": 0.30, "rigour": 0.25, "boundary": 0.20, "method": 0.15, "background": 0.10},
        "background_ratio": 0.12,
        "method_depth": 4,
        "jargon_policy": "define_key",
        "evidence_preference": "statistics",
        "ordering": ["problem", "aim", "result", "method", "boundary", "conclusion"],
        "limitation_emphasis": "high",
        "qa_focus": ["effect_size", "statistics", "confounders", "reproducibility"],
    },
    "interdisciplinary": {
        "label": "跨学科科研交流",
        "prior_knowledge": "low",
        "interest": {"background": 0.30, "result": 0.25, "significance": 0.20, "method": 0.10, "boundary": 0.15},
        "background_ratio": 0.30,
        "method_depth": 2,
        "jargon_policy": "define_all",
        "evidence_preference": "effect_size",
        "ordering": ["problem", "background", "aim", "method", "result", "boundary", "conclusion"],
        "limitation_emphasis": "medium",
        "qa_focus": ["plain_language", "significance", "generalisability"],
    },
}

GOAL_SIGNALS = {
    "novelty": ("novel", "new", "first", "innovation", "original", "创新", "新颖"),
    "rigour": ("rigor", "rigour", "reproduc", "evidence", "validate", "严谨", "证据"),
    "feasibility": ("feasib", "risk", "progress", "plan", "timeline", "进度", "可行"),
    "impact": ("impact", "application", "clinician", "industry", "translat", "应用", "影响"),
}

AUDIENCE_HINTS = {
    "group_meeting": ("group meeting", "lab meeting", "组会", "课题组", "weekly"),
    "thesis_defense": ("defen", "thesis", "dissertation", "答辩", "学位"),
    "grant_review": ("review", "panel", "grant", "fund", "评审", "项目", "结题"),
    "interdisciplinary": ("interdisciplin", "broad audience", "non-expert", "跨学科", "交叉", "非专业"),
}


def infer_profile(audience_value) -> tuple[str, str]:
    blob = " ".join(audience_value) if isinstance(audience_value, list) else str(audience_value or "")
    blob = blob.lower()
    for key, hints in AUDIENCE_HINTS.items():
        if any(h in blob for h in hints):
            return key, "inferred_from_text"
    return "thesis_defense", "default_fallback"


def infer_goals(goal_text: str) -> dict[str, float]:
    text = (goal_text or "").lower()
    scores = {}
    for name, words in GOAL_SIGNALS.items():
        scores[name] = sum(1 for w in words if w in text)
    total = sum(scores.values())
    if total == 0:
        return {"novelty": 0.25, "rigour": 0.25, "feasibility": 0.25, "impact": 0.25}
    return {k: round(v / total, 3) for k, v in scores.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--profile", default=None, help="force a profile key")
    args = ap.parse_args()

    work = Path(args.work).resolve()
    log = C.RunLog(work / "run.log")
    log.section("M3 audience and goal model")

    norm = C.load_json(work / "input-normalized.json")
    if norm is None:
        log.error("input-normalized.json missing")
        return 2

    audience = norm["fields"]["audience"]["value"]
    goal = norm["fields"]["goal"]["value"]
    declared = audience is not None

    if args.profile and args.profile in PROFILES:
        key, source = args.profile, "forced_by_operator"
    elif declared:
        key, source = infer_profile(audience)
    else:
        key, source = infer_profile(None)
        source = "default_fallback_no_audience"

    profile = PROFILES[key]
    goals = infer_goals(str(goal or ""))
    log.kv("audience_raw", audience)
    log.kv("profile", key)
    log.kv("profile_source", source)
    log.kv("goal_raw", goal)
    log.kv("goal_weights", goals)

    model = {
        "_schema": "scholar-narrative/audience-model/v1",
        "_note": "Engineering policy. These weights are not official scoring weights.",
        "audience_declared": declared,
        "audience_raw": audience,
        "profile_key": key,
        "profile_label": profile["label"],
        "profile_source": source,
        "prior_knowledge": profile["prior_knowledge"],
        "policy": {
            "background_ratio": profile["background_ratio"],
            "method_depth": profile["method_depth"],
            "jargon_policy": profile["jargon_policy"],
            "evidence_preference": profile["evidence_preference"],
            "ordering": profile["ordering"],
            "limitation_emphasis": profile["limitation_emphasis"],
            "qa_focus": profile["qa_focus"],
            "interest_weights": profile["interest"],
        },
        "goal": {"text": goal, "weights": goals},
        "constraints_from_task": {
            "duration_min": norm["fields"]["duration_min"]["value"],
            "slide_count": norm["fields"]["slide_count"]["value"],
            "language": norm["fields"]["language"]["value"],
            "template": norm["fields"]["template"]["value"],
            "starting_deck": norm["fields"]["starting_deck"]["value"],
        },
    }
    C.save_json(work / "audience-model.json", model)
    log.info(f"M3 done: profile={key} background={profile['background_ratio']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
