"""Inspect a real template: masters, layouts, placeholders, theme, locked shapes."""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from deckio import Template  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pptx", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    t = Template(args.pptx)
    analysis = {
        "schema": "paper2deck/template-analysis/v1",
        "file": os.path.basename(args.pptx),
        "size_emu": [t.cx, t.cy],
        "size_inch": [round(t.cx / 914400, 3), round(t.cy / 914400, 3)],
        "aspect": round(t.cx / t.cy, 4),
        "master": {"part": t.master_part, "shapes": t.master_shapes,
                   "placeholders": t.master_placeholders},
        "theme": t.theme,
        "layouts": [{"index": i, "name": l["name"], "type": l["type"],
                     "placeholders": l["placeholders"], "shapes": l["shapes"],
                     "body_count": len([p for p in l["placeholders"] if p["type"] in ("body", "obj")])}
                    for i, l in enumerate(t.layouts)],
        "existing_slides": [{"index": i, "part": s["part"], "text_count": len(s["texts"]),
                             "texts_preview": s["texts"][:6]}
                            for i, s in enumerate(t.existing_slides)],
        "locked_candidates": [s for s in t.master_shapes if s and s.upper() == s and len(s) > 4],
        "has_notes_master": any(n.startswith("ppt/notesMasters/") for n in t.parts),
    }
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "template_analysis.json"), "w", encoding="utf-8") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=2)
    print(json.dumps({"size": analysis["size_inch"], "layouts": len(t.layouts),
                      "slides": len(t.existing_slides), "notes_master": analysis["has_notes_master"]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
