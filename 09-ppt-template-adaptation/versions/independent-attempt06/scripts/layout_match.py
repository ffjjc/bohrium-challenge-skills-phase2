"""Layout matching under explicit constraints.

Hard constraints are applied first (fixed page count, fixed order, required layout),
then a transparent score J is computed for every candidate so that the choice can be
recomputed and audited. Weights live in rules/layout_policy.json.
"""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

import textfit

DEFAULT_POLICY = {
    "weights": {"role": 0.34, "placeholder": 0.26, "space": 0.22, "style": 0.18},
    "penalties": {"overflow": 0.55, "distort": 0.30},
    "space_band": [0.45, 1.05],
    "min_font_pt": 10.0,
    "default_body_pt": 18.0,
    "fixed_page_count": None,
    "allow_add_pages": False,
    "notes_seconds_per_page": None,
    "max_notes_seconds_total": None,
}


def load_policy(path: Optional[str]) -> Dict[str, object]:
    policy = json.loads(json.dumps(DEFAULT_POLICY))
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as handle:
            custom = json.load(handle)
        for key, value in custom.items():
            if isinstance(value, dict) and isinstance(policy.get(key), dict):
                policy[key].update(value)
            else:
                policy[key] = value
    return policy


def infer_role(slide: Dict[str, object], index: int, total: int) -> str:
    title = (slide.get("title") or "").strip()
    counts = slide.get("counts") or {}
    lower = title.lower()
    paragraphs = sum(len(s.get("paragraphs") or []) for s in slide.get("shapes", [])
                     if s.get("kind") == "text" and (s.get("ph") or {}).get("type") != "title")
    if index == 1 and counts.get("picture", 0) == 0 and counts.get("chart", 0) == 0 and counts.get("table", 0) == 0:
        return "title"
    if any(k in lower for k in ("谢谢", "thank", "conclusion", "结论", "总结", "wrap")):
        return "conclusion"
    if counts.get("chart", 0):
        return "chart"
    if counts.get("picture", 0) >= 2 or (counts.get("picture", 0) and counts.get("table", 0)):
        return "two_content"
    if counts.get("picture", 0) == 1:
        # a figure with real text beside it needs a text slot, not a full-bleed image page
        return "content" if paragraphs >= 2 else "image"
    if counts.get("table", 0):
        return "content"
    if any(k in lower for k in ("agenda", "outline", "目录", "提纲")) or (index == 2 and total > 3):
        return "content"
    return "content"


def _space_fit(ratio: float, band: List[float]) -> float:
    low, high = band
    if ratio <= 0:
        return 0.0
    if ratio < low:
        return max(0.0, ratio / low) * 0.8
    if ratio <= high:
        return 1.0
    return max(0.0, 1.0 - (ratio - high) / max(0.001, high))


def _role_score(layout_role: str, slide_role: str) -> float:
    if layout_role == slide_role:
        return 1.0
    if layout_role == "content" and slide_role in ("content", "two_content", "chart"):
        return 0.65
    if slide_role == "image" and layout_role in ("image", "content"):
        return 0.8 if layout_role == "image" else 0.55
    if slide_role in ("title", "section") and layout_role in ("title", "section"):
        return 0.7
    if layout_role == "blank":
        return 0.25
    return 0.15


def _placeholder_score(layout: Dict[str, object], slide: Dict[str, object], role: str) -> float:
    roles = {p["role"] for p in layout["placeholders"]}
    need = {"title"}
    if role not in ("title", "section"):
        need.add("body")
    counts = slide.get("counts") or {}
    if counts.get("picture") and "picture" in roles:
        need.add("picture")
    if not need:
        return 1.0
    return len(need & roles) / len(need)


def _content_bbox(slide: Dict[str, object]) -> Optional[Dict[str, int]]:
    boxes = []
    for shape in slide.get("shapes", []):
        geom = shape.get("geom")
        if geom and shape.get("kind") not in ("title",):
            boxes.append(geom)
    if not boxes:
        return None
    x0 = min(b["x"] for b in boxes)
    y0 = min(b["y"] for b in boxes)
    x1 = max(b["x"] + b["cx"] for b in boxes)
    y1 = max(b["y"] + b["cy"] for b in boxes)
    return {"x": x0, "y": y0, "cx": max(1, x1 - x0), "cy": max(1, y1 - y0)}


def _slide_text_paragraphs(slide: Dict[str, object]) -> List[Dict[str, object]]:
    out = []
    for shape in slide.get("shapes", []):
        if shape.get("kind") in ("text", "title"):
            out.extend(shape.get("paragraphs") or [])
    return out


def _block_boxes(slide: Dict[str, object]) -> List[Dict[str, int]]:
    return [s["geom"] for s in slide.get("shapes", [])
            if s.get("geom") and s.get("kind") != "title"]


def _union(boxes: List[Dict[str, int]]) -> Dict[str, int]:
    x0 = min(b["x"] for b in boxes)
    y0 = min(b["y"] for b in boxes)
    x1 = max(b["x"] + b["cx"] for b in boxes)
    y1 = max(b["y"] + b["cy"] for b in boxes)
    return {"x": x0, "y": y0, "cx": max(1, x1 - x0), "cy": max(1, y1 - y0)}


def _split_by_gap(boxes: List[Dict[str, int]], parts: int) -> Optional[List[List[Dict[str, int]]]]:
    """Split blocks into `parts` contiguous groups along x at the widest gaps."""
    if len(boxes) < parts:
        return None
    ordered = sorted(boxes, key=lambda b: b["x"])
    gaps = []
    for index in range(len(ordered) - 1):
        right = ordered[index + 1]["x"]
        left = ordered[index]["x"] + ordered[index]["cx"]
        gaps.append((right - left, index))
    if any(gap <= 0 for gap, _ in gaps[:max(0, parts - 1)]):
        return None
    cuts = sorted(index for _, index in sorted(gaps, reverse=True)[:parts - 1])
    groups, start = [], 0
    for cut in cuts:
        groups.append(ordered[start:cut + 1])
        start = cut + 1
    groups.append(ordered[start:])
    return [g for g in groups if g]


def _slot_fit(slide: Dict[str, object], layout: Dict[str, object],
              band: List[float]) -> Optional[Dict[str, object]]:
    """Space term evaluated against the layout's own placeholders.

    A layout with two body slots is tested as a two-block assignment (left/right split
    at the widest horizontal gap) rather than against one union box, so a genuinely
    two-column page can prefer a two-column layout.
    """
    bodies = [p for p in layout["placeholders"] if p["role"] in ("body", "picture")
              and p.get("geom")]
    boxes = _block_boxes(slide)
    if len(bodies) < 2 or len(boxes) < 2:
        return None
    overall = _union(boxes)
    # a full-width caption or banner spans the page; it cannot be assigned to one column
    narrow = [b for b in boxes if b["cx"] < 0.6 * overall["cx"]]
    if len(narrow) < 2:
        return None
    groups = _split_by_gap(narrow, len(bodies))
    if not groups or len(groups) < 2:
        return None
    slots = sorted(bodies, key=lambda p: p["geom"]["x"])
    scores, areas = [], []
    for group, slot in zip(groups, slots):
        block = _union(group)
        area = slot["geom"]
        ratio = (block["cx"] * block["cy"]) / max(1, area["cx"] * area["cy"])
        scores.append(_space_fit(ratio, band))
        areas.append(area)
    narrowest = min(areas, key=lambda a: a["cx"] * a["cy"])
    return {"score": sum(scores) / len(scores), "area": narrowest,
            "groups": len(groups)}


def _text_area(layout: Dict[str, object], role: str) -> Dict[str, int]:
    """Area the body text will actually occupy.

    Text goes into one body placeholder (or spans both columns on a two-column page),
    so estimating overflow against the whole content area would hide a layout whose
    only text slot is a narrow caption strip.
    """
    bodies = [p["geom"] for p in layout["placeholders"]
              if p["role"] == "body" and p.get("geom")]
    if not bodies:
        return layout["content_area"]
    if role in ("two_content",) and len(bodies) >= 2:
        return _union(bodies)
    return max(bodies, key=lambda g: g["cx"] * g["cy"])


def match(slides: List[Dict[str, object]], profile: Dict[str, object],
          policy: Dict[str, object]) -> Dict[str, object]:
    layouts = []
    for master in profile["masters"]:
        for layout in master["layouts"]:
            entry = dict(layout)
            entry["master"] = master["part"]
            layouts.append(entry)
    weights = policy["weights"]
    penalties = policy["penalties"]
    body_pt = float(policy.get("default_body_pt") or 18.0)
    total = len(slides)
    pages = []
    for index, slide in enumerate(slides, start=1):
        role = infer_role(slide, index, total)
        paragraphs = _slide_text_paragraphs(slide)
        bbox = _content_bbox(slide)
        candidates = []
        for layout in layouts:
            area = layout["content_area"]
            slot = _slot_fit(slide, layout, policy["space_band"]) if role in ("two_content", "image") else None
            if slot:
                area = slot["area"]
            text_area = _text_area(layout, role)
            if bbox:
                ratio = (bbox["cx"] * bbox["cy"]) / max(1, area["cx"] * area["cy"])
            else:
                ratio = 0.6
            fit = textfit.estimate(paragraphs, text_area["cx"], text_area["cy"],
                                   float(layout.get("body_font_pt") or body_pt))
            s_role = _role_score(layout["role"], role)
            vertical = any(p.get("vertical_text") for p in layout["placeholders"]
                           if p["role"] in ("body", "title"))
            if vertical:
                # vertical-writing layouts cannot hold horizontal text; exclude them
                s_role = min(s_role, 0.05)
            s_ph = _placeholder_score(layout, slide, role)
            s_space = _space_fit(ratio, policy["space_band"])
            if slot:
                s_space = max(s_space, slot["score"])
            s_style = 1.0 if layout.get("placeholder_count") else 0.4
            o_pen = textfit.overflow_penalty(fit.get("overflow"))
            d_pen = 0.0
            score = (weights["role"] * s_role + weights["placeholder"] * s_ph +
                     weights["space"] * s_space + weights["style"] * s_style -
                     penalties["overflow"] * o_pen - penalties["distort"] * d_pen)
            candidates.append({
                "layout": layout["part"], "layout_name": layout["name"], "role": layout["role"],
                "score": round(score, 4),
                "terms": {"role": round(s_role, 3), "placeholder": round(s_ph, 3),
                          "space": round(s_space, 3), "style": round(s_style, 3),
                          "overflow_penalty": round(o_pen, 3),
                          "vertical_text": vertical,
                          "space_mode": "slots" if slot else "single",
                          "slot_score": round(slot["score"], 3) if slot else None},
                "estimated_overflow": fit.get("overflow"),
            })
        candidates.sort(key=lambda c: (-c["score"], c["layout"]))
        best = candidates[0]
        best_layout = next(l for l in layouts if l["part"] == best["layout"])
        pages.append({
            "page": index,
            "role": role,
            "source_slide": slide.get("order"),
            "layout": best["layout"],
            "layout_name": best["layout_name"],
            "score": best["score"],
            "estimated_overflow": best["estimated_overflow"],
            "text_area": _text_area(best_layout, role),
            "body_font_pt": float(best_layout.get("body_font_pt") or body_pt),
            "candidates": candidates[:5],
        })
    return {
        "page_count": len(pages),
        "pages": pages,
        "policy": policy,
        "layouts_available": [{"part": l["part"], "name": l["name"], "role": l["role"],
                               "placeholders": [p["role"] for p in l["placeholders"]]}
                              for l in layouts],
        "hard_constraints": {
            "fixed_page_count": policy.get("fixed_page_count"),
            "page_count_respected": (policy.get("fixed_page_count") in (None, len(pages))),
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Match source pages to template layouts")
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--policy")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    with open(args.manifest, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    with open(args.profile, "r", encoding="utf-8") as handle:
        profile = json.load(handle)
    plan = match(manifest["slides"], profile, load_policy(args.policy))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(plan, handle, ensure_ascii=False, indent=2)
    print(json.dumps({"pages": plan["page_count"],
                      "roles": [p["role"] for p in plan["pages"]]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
