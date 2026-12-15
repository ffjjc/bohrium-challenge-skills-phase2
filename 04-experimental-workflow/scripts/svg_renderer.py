#!/usr/bin/env python3
"""svg_renderer.py — emit an editable SVG from a layout.

Guarantees kept by construction:
  * every entity, port, relation and legend row is a separate object with a
    stable id (`ent-*`, `port-*`, `rel-*`, `legend-*`);
  * text stays real <text>, never converted to paths or images;
  * no external font, image or stylesheet reference is emitted;
  * semantic attributes (data-etype / data-from / data-to) travel with the
    objects so a later edit can be checked against the model.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layout_engine as le  # noqa: E402

FONT_STACK = "Microsoft YaHei, Noto Sans CJK SC, Source Han Sans SC, PingFang SC, DejaVu Sans, sans-serif"
INK = "#1b1b1b"
MUTED = "#5b5b5b"
BOX_FILL = "#f7f9fc"
BOX_STROKE = "#33507a"
STEP_FILL = "#eef4ee"
STEP_STROKE = "#3c6b4a"


def esc(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _wrap(label: str, width: float, font: float, max_lines: int = 4) -> list[str]:
    return le.wrap_lines(label, font, width, max_lines)


def _marker_defs(legend: list) -> str:
    parts = []
    for item in legend:
        color = item["stroke"]
        mid = f"mk-{item['type']}"
        if item.get("marker") == "arrow":
            parts.append(
                f'<marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
                f'markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" '
                f'fill="{color}"/></marker>')
    return "\n".join(parts)


def _symbol(node: dict, style: dict) -> str:
    sym = node.get("symbol", "generic")
    x, y, w, h = node["x"], node["y"], node["w"], node["h"]
    cx, cy = x + w / 2, y + h / 2
    fill, stroke = BOX_FILL, BOX_STROKE
    if node["kind"] == "step":
        fill, stroke = STEP_FILL, STEP_STROKE
    body = []
    if sym in ("tank", "vessel"):
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" ry="10" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        body.append(f'<path d="M {x} {y + 14} Q {cx} {y - 2} {x + w} {y + 14}" fill="none" stroke="{stroke}" stroke-width="1.1"/>')
    elif sym == "pump":
        r = min(w, h) / 2 - 6
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        body.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{stroke}" stroke-width="1.4"/>')
        body.append(f'<path d="M {cx - r * 0.55} {cy - r * 0.5} L {cx + r * 0.6} {cy} L {cx - r * 0.55} {cy + r * 0.5} z" fill="{stroke}"/>')
    elif sym == "valve":
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        body.append(f'<path d="M {x + 10} {cy - 10} L {cx} {cy} L {x + 10} {cy + 10} z M {x + w - 10} {cy - 10} L {cx} {cy} L {x + w - 10} {cy + 10} z" fill="none" stroke="{stroke}" stroke-width="1.4"/>')
    elif sym == "reactor":
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>')
        body.append(f'<rect x="{x + 8}" y="{y + 8}" width="{w - 16}" height="{h - 16}" rx="6" fill="none" stroke="{stroke}" stroke-width="1" stroke-dasharray="4 3"/>')
    elif sym == "sensor":
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        body.append(f'<circle cx="{x + 22}" cy="{cy}" r="9" fill="none" stroke="{stroke}" stroke-width="1.4"/>')
    elif sym == "heat":
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        body.append(f'<path d="M {x + 16} {y + h - 14} q 8 -10 16 0 q 8 10 16 0 q 8 -10 16 0" fill="none" stroke="{stroke}" stroke-width="1.3"/>')
    elif sym == "milestone":
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#fdf6e8" stroke="#9a7430" stroke-width="1.6"/>')
        body.append(f'<path d="M {x + 12} {cy} l 10 -10 l 10 10 l -10 10 z" fill="none" stroke="#9a7430" stroke-width="1.3"/>')
    elif sym == "step":
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
    else:
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="1.5" stroke-dasharray="{0 if node.get("category") != "generic" else "5 3"}"/>')
    return "\n      ".join(body)


def _text_block(node: dict, text_x: float, anchor: str = "middle", fill: str = INK) -> str:
    lines = _wrap(node.get("label", ""), node["w"], node.get("font", 12))
    size = node.get("font", 12)
    plines = node.get("param_lines") or []
    psize = node.get("param_font", 10)
    total_h = len(lines) * (size + 3) + (len(plines) * (psize + 3) if plines else 0)
    start_y = node["y"] + node["h"] / 2 - total_h / 2 + size
    out = []
    for i, line in enumerate(lines):
        out.append(f'<text x="{text_x}" y="{round(start_y + i * (size + 3), 1)}" '
                   f'font-family="{FONT_STACK}" font-size="{size}" fill="{fill}" '
                   f'text-anchor="{anchor}" xml:space="preserve">{esc(line)}</text>')
    if plines:
        py = start_y + len(lines) * (size + 3)
        for j, pl in enumerate(plines):
            out.append(f'<text class="param" data-role="param" x="{text_x}" '
                       f'y="{round(py + j * (psize + 3), 1)}" '
                       f'font-family="{FONT_STACK}" font-size="{psize}" fill="{MUTED}" '
                       f'text-anchor="{anchor}" xml:space="preserve">{esc(pl)}</text>')
    return "\n      ".join(out)


def render(layout: dict) -> str:
    w, h = layout["canvas"]["width"], layout["canvas"]["height"]
    legend = layout.get("legend", [])
    out = [f'<?xml version="1.0" encoding="UTF-8"?>',
           f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
           f'font-family="{FONT_STACK}">',
           f'  <title id="fig-title">{esc(layout.get("title", ""))}</title>',
           '  <defs>', _marker_defs(legend), '  </defs>',
           f'  <g id="layer-background"><rect id="canvas-bg" x="0" y="0" width="{w}" height="{h}" fill="#ffffff"/></g>']

    # title
    title = layout.get("title", "")
    if title:
        out.append('  <g id="layer-title">')
        out.append(f'    <text id="fig-title-text" x="{le.MARGIN}" y="30" font-size="{le.TITLE_FONT}" '
                   f'font-weight="600" fill="{INK}">{esc(title)}</text>')
        out.append('  </g>')

    # groups
    if layout.get("groups"):
        out.append('  <g id="layer-groups">')
        for g in layout["groups"]:
            out.append(f'    <g id="grp-{esc(g["id"])}" data-gkind="{esc(g.get("kind", "stage"))}">')
            out.append(f'      <rect x="{g["x"]}" y="{g["y"]}" width="{g["w"]}" height="{g["h"]}" rx="10" '
                       f'fill="#fbfbfd" stroke="#c9cfe0" stroke-width="1" stroke-dasharray="6 4"/>')
            out.append(f'      <text x="{g["x"] + 10}" y="{g["y"] + 16}" font-size="11" fill="{MUTED}">{esc(g.get("name", g["id"]))}</text>')
            out.append('    </g>')
        out.append('  </g>')

    # edges
    out.append('  <g id="layer-relations">')
    style_by_type = {i["type"]: i for i in legend}
    for e in layout["edges"]:
        st = style_by_type.get(e["type"], le.LEGEND_STYLE.get(e["type"], le.LEGEND_STYLE["unknown"]))
        dash = f' stroke-dasharray="{st["dash"]}"' if st.get("dash") else ""
        marker = f' marker-end="url(#mk-{e["type"]})"' if st.get("marker") == "arrow" else ""
        pts = " ".join(f"{p[0]},{p[1]}" for p in e["points"])
        out.append(f'    <g id="rel-{esc(e["id"])}" data-rtype="{esc(e["type"])}" data-from="{esc(e.get("from_node", ""))}" data-to="{esc(e.get("to_node", ""))}">')
        out.append(f'      <polyline points="{pts}" fill="none" stroke="{st["stroke"]}" stroke-width="1.6"{dash}{marker} stroke-linejoin="round"/>')
        if e.get("label") and e.get("label_pos"):
            lx, ly = e["label_pos"]
            out.append(f'      <rect x="{round(lx - e["label_w"] / 2 - 3, 1)}" y="{round(ly - 11, 1)}" '
                       f'width="{round(e["label_w"] + 6, 1)}" height="15" fill="#ffffff" fill-opacity="0.92"/>')
            out.append(f'      <text x="{lx}" y="{round(ly, 1)}" font-size="11" fill="{MUTED}" text-anchor="middle">{esc(e["label"])}</text>')
        out.append('    </g>')
    out.append('  </g>')

    # entities
    out.append('  <g id="layer-entities">')
    for n in layout["nodes"]:
        out.append(f'    <g id="ent-{esc(n["id"])}" data-etype="{esc(n.get("category", ""))}" data-kind="{esc(n["kind"])}">')
        out.append("      " + _symbol(n, {}))
        if n["kind"] == "step":
            out.append(f'      <circle cx="{n["x"] + 16}" cy="{n["y"] + 16}" r="11" fill="#ffffff" stroke="{STEP_STROKE}" stroke-width="1.2"/>')
        if n.get("symbol") == "sensor":
            out.append("      " + _text_block({**n, "label": n.get("label", "")}, n["x"] + n["w"] / 2 + 10))
        else:
            out.append("      " + _text_block(n, n["x"] + n["w"] / 2))
        out.append('    </g>')
    out.append('  </g>')

    # ports
    out.append('  <g id="layer-ports">')
    for p in layout["ports"]:
        out.append(f'    <circle id="port-{esc(p["id"])}" data-entity="{esc(p["entity"])}" '
                   f'cx="{p["x"]}" cy="{p["y"]}" r="3.2" fill="#ffffff" stroke="{BOX_STROKE}" stroke-width="1.2"/>')
    out.append('  </g>')

    # legend
    if legend:
        top = h - le.LEGEND_ROW * len(legend) - 18
        out.append('  <g id="layer-legend">')
        out.append(f'    <text id="legend-title" x="{le.MARGIN}" y="{top - 6}" font-size="12" font-weight="600" fill="{INK}">图例</text>')
        for i, item in enumerate(legend):
            y = top + i * le.LEGEND_ROW
            dash = f' stroke-dasharray="{item["dash"]}"' if item.get("dash") else ""
            marker = f' marker-end="url(#mk-{item["type"]})"' if item.get("marker") == "arrow" else ""
            out.append(f'    <g id="legend-{esc(item["type"])}">')
            out.append(f'      <line x1="{le.MARGIN}" y1="{y}" x2="{le.MARGIN + 42}" y2="{y}" stroke="{item["stroke"]}" stroke-width="1.6"{dash}{marker}/>')
            out.append(f'      <text x="{le.MARGIN + 52}" y="{y + 4}" font-size="11" fill="{MUTED}">{esc(item["label"])}</text>')
            out.append('    </g>')
        out.append('  </g>')

    out.append('</svg>')
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Render a layout to SVG.")
    ap.add_argument("--layout", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    with open(args.layout, "r", encoding="utf-8") as fh:
        lay = json.load(fh)
    svg = render(lay)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print(json.dumps({"out": args.out, "bytes": len(svg.encode("utf-8")),
                      "objects": len(lay["nodes"]) + len(lay["edges"]) + len(lay["ports"])},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
