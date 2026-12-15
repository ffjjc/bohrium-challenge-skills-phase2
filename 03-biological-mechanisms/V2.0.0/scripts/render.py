"""Vector rendering: one verified scene model -> SVG + PNG + PDF.

New figures are drawn with Matplotlib from the scene produced by layout.py, so
all three formats come from the same geometry.  Semantic object ids are attached
with Artist.set_gid so that the SVG stays object-editable.
"""
from __future__ import annotations

import os
import re
import textwrap
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from matplotlib.lines import Line2D
from matplotlib.patches import (Ellipse, FancyArrowPatch, FancyBboxPatch, Polygon,
                                Rectangle, Circle)

from bioir import BioIR

TYPE_FILL = {
    "gene": "#dbeafe", "protein": "#dcfce7", "complex": "#fef3c7",
    "family": "#ede9fe", "small_molecule": "#fee2e2", "cell_type": "#e0f2fe",
    "process": "#f3f4f6", "phenotype": "#fce7f3", "compartment": "#f1f5f9",
    "unknown": "#f8fafc",
}
REL_LABEL = {
    "activation": "activation", "inhibition": "inhibition", "binding": "binding",
    "dissociation": "dissociation", "phosphorylation": "phosphorylation",
    "dephosphorylation": "dephosphorylation", "ubiquitination": "ubiquitination",
    "recruitment": "recruitment", "transport": "transport",
    "expression_regulation": "expression regulation", "modification": "modification",
    "association": "association", "stabilization": "complex stabilization",
    "requirement": "requirement", "unknown": "unspecified",
}
EDGE_ORDER = ["activation", "inhibition", "binding", "dissociation", "phosphorylation",
              "dephosphorylation", "ubiquitination", "recruitment", "transport",
              "stabilization", "expression_regulation", "requirement", "modification",
              "association", "unknown"]

CJK_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]", text or ""))


def _ascii_label(text: str, fallback: str) -> str:
    """Readable ASCII stand-in used only when no CJK-capable font is installed."""
    if not _has_cjk(text):
        return text
    return fallback.replace("_", " ")


def find_render_font() -> Tuple[Optional[str], str]:
    if os.environ.get("BIOPATH_FORCE_FALLBACK_FONT") == "1":
        return None, "fallback-dejavu"
    for path in CJK_CANDIDATES:
        if os.path.exists(path):
            try:
                fm.FontProperties(fname=path).get_name()
                return path, "cjk"
            except Exception:
                continue
    return None, "fallback-dejavu"


def _fp(size: float = 9.5):
    path, mode = find_render_font()
    if path:
        return fm.FontProperties(fname=path, size=size)
    return fm.FontProperties(size=size)


def _shape(etype: str, x: float, y: float, w: float, h: float, fill: str,
           edge: str = "#334155", lw: float = 1.0) -> matplotlib.patches.Patch:
    if etype == "complex":
        return FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.18",
                              facecolor=fill, edgecolor=edge, linewidth=lw)
    if etype == "process":
        return Polygon([[x, y + h / 2], [x + w / 2, y + h], [x + w, y + h / 2],
                        [x + w / 2, y], [x, y + h / 2]],
                       closed=True, facecolor=fill, edgecolor=edge, linewidth=lw)
    if etype == "phenotype":
        return Ellipse((x + w / 2, y + h / 2), w, h, facecolor=fill,
                       edgecolor=edge, linewidth=lw)
    if etype == "small_molecule":
        return Polygon([[x + w * 0.25, y], [x + w * 0.75, y], [x + w, y + h / 2],
                        [x + w * 0.75, y + h], [x + w * 0.25, y + h], [x, y + h / 2]],
                       closed=True, facecolor=fill, edgecolor=edge, linewidth=lw)
    if etype == "cell_type":
        return FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.35",
                              facecolor=fill, edgecolor=edge, linewidth=lw)
    return Rectangle((x, y), w, h, facecolor=fill, edgecolor=edge, linewidth=lw)


def _seg_point(p: List[float], q: List[float], t: float) -> Tuple[float, float]:
    return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)


def _draw_relation(ax, edge: Dict[str, Any], H: float, color: str = "#1f2937") -> None:
    pts = [(x, H - y) for x, y in edge["points"]]
    rel = edge["type"]
    uncertain = edge.get("uncertain")
    negated = edge.get("negated")
    not_required = edge.get("effect") == "not_required"
    style = "-"
    lw = 1.25
    if uncertain:
        style = (0, (2, 1.6))
    if negated:
        style = (0, (3, 2))
        color = "#9ca3af"
    if not_required:
        style = (0, (1, 1.8))
        color = "#64748b"
    if rel == "association":
        style = (0, (5, 2))
    if rel == "transport":
        style = (0, (6, 1.6))
    if rel == "stabilization":
        lw = 1.6
    for k in range(len(pts) - 1):
        line = Line2D([pts[k][0], pts[k + 1][0]], [pts[k][1], pts[k + 1][1]],
                      color=color, lw=lw, ls=style, solid_capstyle="butt", zorder=3)
        line.set_gid(f"rel:{edge['id']}" if k == 0 else f"rel:{edge['id']}:seg{k}")
        ax.add_line(line)
        if rel == "transport" and k == 0:
            ax.add_line(Line2D([pts[k][0], pts[k + 1][0]], [pts[k][1] + 0.07, pts[k + 1][1] + 0.07],
                               color=color, lw=0.7, ls=style, zorder=3))
    end, prev = pts[-1], pts[-2]
    dx, dy = end[0] - prev[0], end[1] - prev[1]
    norm = max(1e-6, (dx * dx + dy * dy) ** 0.5)
    ux, uy = dx / norm, dy / norm
    if not_required:
        ax.add_patch(Circle((end[0], end[1]), 0.10, facecolor="white", edgecolor=color,
                            lw=1.3, zorder=5))
        if not str(edge.get("id", "")).startswith("legend_"):
            mx, my = _seg_point(prev, end, 0.5)
            t = ax.text(mx + 0.10, my + 0.14, "not required", ha="left", va="bottom",
                        fontproperties=_fp(6.8), color="#475569", zorder=6)
            t.set_gid(f"rel:{edge['id']}:not_required")
    elif negated:
        mx, my = _seg_point(prev, end, 0.55)
        cross = Line2D([mx - 0.12, mx + 0.12], [my - 0.12, my + 0.12],
                       color="#b91c1c", lw=1.8, zorder=6)
        cross.set_gid(f"rel:{edge['id']}:negated")
        ax.add_line(cross)
        ax.add_line(Line2D([mx - 0.12, mx + 0.12], [my + 0.12, my - 0.12],
                           color="#b91c1c", lw=1.8, zorder=6))
    elif rel in ("binding", "association"):
        for pt in (pts[0], pts[-1]):
            c = Circle((pt[0], pt[1]), 0.07, facecolor=color, edgecolor=color, zorder=4)
            ax.add_patch(c)
    elif rel == "inhibition":
        bar = 0.34
        ax.add_line(Line2D([end[0] - uy * bar, end[0] + uy * bar],
                           [end[1] + ux * bar, end[1] - ux * bar],
                           color=color, lw=2.1, zorder=4))
    elif edge.get("directed", True) or rel in ("activation", "phosphorylation",
                                               "dephosphorylation", "ubiquitination",
                                               "recruitment", "transport",
                                               "stabilization", "requirement",
                                               "expression_regulation", "modification"):
        head = FancyArrowPatch((end[0] - ux * 0.05, end[1] - uy * 0.05), end,
                               arrowstyle="-|>", mutation_scale=13, color=color,
                               lw=0, shrinkA=0, shrinkB=0, zorder=4)
        head.set_gid(f"rel:{edge['id']}:head")
        ax.add_patch(head)
    # modification badges sit just before the head
    badge = {"phosphorylation": "P", "dephosphorylation": "P\u0338",
             "ubiquitination": "Ub", "recruitment": "R",
             "stabilization": "S"}.get(rel)
    if badge and not not_required:
        bx, by = _seg_point(prev, end, 0.62)
        ax.add_patch(Circle((bx, by), 0.19, facecolor="white", edgecolor=color,
                            lw=0.9, zorder=5))
        t = ax.text(bx, by - 0.005, badge, ha="center", va="center",
                    fontproperties=_fp(6.4), color=color, zorder=6)
        t.set_gid(f"rel:{edge['id']}:badge")
    if uncertain and not not_required:
        mx, my = _seg_point(prev, end, 0.5)
        t = ax.text(mx + 0.12, my + 0.16, "?", ha="left", va="bottom",
                    fontproperties=_fp(8), color="#b91c1c", zorder=6)
        t.set_gid(f"rel:{edge['id']}:uncertain")


def _encoding_scale(ir: BioIR) -> Dict[str, Any]:
    """Colour/size scales from real data mappings, with an explicit legend per metric."""
    info: Dict[str, Any] = {"fill": {}, "size": {}, "legend": [], "notes": [],
                            "missing": [], "signif": []}
    for channel, cmap_name in (("fill", "Blues"), ("size", None)):
        rows = [d for d in ir.data_mappings if d.channel == channel]
        usable = [d for d in rows if not d.missing and d.value is not None]
        metrics = sorted({d.metric for d in usable})
        if len(metrics) > 1:
            info["notes"].append(
                f"channel {channel} carries {len(metrics)} metrics ({', '.join(metrics)}); "
                f"all are listed in the legend, nodes use the first")
        for metric in metrics:
            subset = [d for d in usable if d.metric == metric]
            vals = [d.value for d in subset]
            lo, hi = min(vals), max(vals)
            for d in subset:
                if channel == "fill":
                    cmap = plt.get_cmap(cmap_name)
                    t = 0.15 if hi == lo else 0.12 + 0.78 * (d.value - lo) / (hi - lo)
                    info["fill"][d.entity] = matplotlib.colors.to_hex(cmap(t))
                else:
                    info["size"][d.entity] = (0.72 if hi == lo
                                             else 0.68 + 0.75 * (d.value - lo) / (hi - lo))
            info["legend"].append({
                "channel": channel, "metric": metric, "unit": subset[0].unit,
                "min": lo, "max": hi, "n": len(subset),
                "transform": subset[0].transform,
                "missing": sum(1 for d in rows if d.missing),
                "signif": sorted({d.signif for d in subset if d.signif}),
                "ids": [d.id for d in subset]})
    info["missing"] = sorted({f"{d.entity}:{d.metric}" for d in ir.data_mappings if d.missing})
    info["signif"] = sorted({d.signif for d in ir.data_mappings if d.signif})
    return info


def render_figure(ir: BioIR, scene: Dict[str, Any], out_dir: str,
                  options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    options = options or {}
    scale = float(options.get("inch_per_unit", 0.46))
    dpi = int(options.get("png_dpi", 200))
    os.makedirs(out_dir, exist_ok=True)
    W, H = scene["canvas"]["w"], scene["canvas"]["h"]
    fig_w, fig_h = max(4.0, W * scale), max(3.0, H * scale)
    plt.rcParams["svg.fonttype"] = "none"
    plt.rcParams["pdf.fonttype"] = 42
    fig = plt.figure(figsize=(fig_w, fig_h), dpi=120)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.axis("off")
    enc = _encoding_scale(ir)
    font_path, font_mode = find_render_font()
    degraded = font_mode != "cjk"
    substitutions: List[Dict[str, str]] = []

    # ---- bands
    for band in scene["bands"]:
        y0, y1 = band["y0"], band["y1"]
        rect = Rectangle((0, H - y1), W, y1 - y0, facecolor="#fcfcfd" if not band["membrane"] else "#eef2f7",
                         edgecolor="#e2e8f0", lw=0.8, zorder=0)
        rect.set_gid(f"band:{band['id']}")
        ax.add_patch(rect)
        if band["membrane"]:
            for off in (0.06, 0.16):
                ax.add_line(Line2D([0, W], [H - y0 - off, H - y0 - off], color="#94a3b8",
                                   lw=1.4, zorder=1))
                ax.add_line(Line2D([0, W], [H - y1 + off, H - y1 + off], color="#94a3b8",
                                   lw=1.4, zorder=1))
        band_label = band["name"]
        if degraded and _has_cjk(band_label):
            band_label = band["id"].replace("_", " ")
            substitutions.append({"object": f"band:{band['id']}", "original": band["name"],
                                  "rendered": band_label})
        t = ax.text(0.18, H - y0 - 0.21, band_label, ha="left", va="center",
                    fontproperties=_fp(8.2), color="#64748b", zorder=2)
        t.set_gid(f"band:{band['id']}:label")

    # ---- title
    if ir.title:
        title_text = ir.title
        if degraded and _has_cjk(title_text):
            title_text = options.get("title_ascii") or "Pathway diagram (labels rendered from identifiers)"
            substitutions.append({"object": "title", "original": ir.title, "rendered": title_text})
        tt = ax.text(W / 2, H - 0.62, title_text, ha="center", va="center",
                     fontproperties=_fp(13), color="#0f172a", zorder=5)
        tt.set_gid("title")

    # ---- nodes
    for node in scene["nodes"]:
        fill = enc["fill"].get(node["id"], TYPE_FILL.get(node["type"], "#f8fafc"))
        h = node["h"] * enc["size"].get(node["id"], 1.0)
        y = H - node["y"] - h / 2
        patch = _shape(node["type"], node["x"], y, node["w"], h, fill)
        assoc = node.get("membrane_association") or ""
        if assoc in ("peripheral", "associated", "recruited"):
            patch.set_linestyle((0, (3, 1.6)))
            patch.set_linewidth(1.1)
        patch.set_gid(f"entity:{node['id']}")
        ax.add_patch(patch)
        label = node["label"]
        if node.get("state"):
            label = f"{label} ({node['state']})"
        members = node.get("members") or []
        if members and not all(m.lower() in label.lower() for m in members):
            label = f"{label}\n[{', '.join(members)}]"
        if degraded and _has_cjk(label):
            label = node["id"].replace("_", " ")
            substitutions.append({"object": f"label:{node['id']}", "original": node["label"],
                                  "rendered": label})
        fontsize = 8.0 if members else 8.8
        t = ax.text(node["x"] + node["w"] / 2, y + h / 2, label, ha="center", va="center",
                    fontproperties=_fp(fontsize), color="#111827", zorder=6)
        t.set_gid(f"label:{node['id']}")
        if node.get("uncertain"):
            ax.add_patch(Circle((node["x"] + node["w"] - 0.08, y + h - 0.08), 0.10,
                                facecolor="#fef3c7", edgecolor="#b45309", lw=0.8, zorder=7))

    # ---- edges
    for edge in scene["edges"]:
        if edge.get("duplicate"):
            continue
        _draw_relation(ax, edge, H)
        edge_label = edge.get("label") or ""
        if degraded and _has_cjk(edge_label):
            edge_label = ""
        if edge_label:
            pts = edge["points"]
            mid = pts[len(pts) // 2]
            t = ax.text(mid[0] + 0.1, H - mid[1] + 0.18, edge_label, ha="left",
                        va="bottom", fontproperties=_fp(7), color="#475569", zorder=6)
            t.set_gid(f"rel:{edge['id']}:label")

    # ---- legend (generated from what was actually drawn)
    if not options.get("no_legend"):
        _draw_legend(ax, scene, enc, H, W)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    inv = ax.transData.inverted()
    metrics: Dict[str, Any] = {"text_overflow": [], "canvas": {"w": W, "h": H}, "legend": []}
    # band label strip must be clear of nodes; distinct edges must not share a segment
    header_hits = []
    for band in scene["bands"]:
        hy1 = band["y0"] + band.get("header", 0.42)
        for node in scene["nodes"]:
            if node.get("compartment") != band["id"]:
                continue
            if node["y"] - node["h"] / 2 < hy1 - 1e-6:
                header_hits.append({"band": band["id"], "node": node["id"]})
    metrics["band_header_clear"] = not header_hits
    metrics["band_header_hits"] = header_hits
    seg_map: Dict[tuple, List[str]] = {}
    for edge in scene["edges"]:
        if edge.get("duplicate"):
            continue
        pts = edge["points"]
        for k in range(len(pts) - 1):
            a = (round(pts[k][0], 2), round(pts[k][1], 2))
            b = (round(pts[k + 1][0], 2), round(pts[k + 1][1], 2))
            key = tuple(sorted((a, b)))
            seg_map.setdefault(key, []).append(edge["id"])
    shared = [{"segment": list(k), "edges": sorted(set(v))}
              for k, v in seg_map.items() if len(set(v)) > 1]
    metrics["shared_segments"] = shared
    metrics["conditions_captioned"] = sum(1 for e in scene["edges"]
                                          if not e.get("duplicate") and e.get("conditions"))
    for txt in ax.texts:
        gid = txt.get_gid() or ""
        if gid.startswith("legend:"):
            metrics["legend"].append({"id": gid, "label": txt.get_text()})
    for txt in ax.texts:
        if not txt.get_gid() or not txt.get_gid().startswith("label:"):
            continue
        eid = txt.get_gid().split(":", 1)[1]
        node = next((n for n in scene["nodes"] if n["id"] == eid), None)
        if not node:
            continue
        bb = txt.get_window_extent(renderer)
        (x0, y0), (x1, y1) = inv.transform([[bb.x0, bb.y0], [bb.x1, bb.y1]])
        tw = abs(x1 - x0)
        if tw > node["w"] - 0.08:
            metrics["text_overflow"].append({"entity": eid, "text_w": round(tw, 3),
                                             "box_w": round(node["w"], 3)})

    base = os.path.join(out_dir, "figure")
    artifacts: Dict[str, Any] = {}
    # deterministic output: fixed svg id salt and no timestamps in the files
    import matplotlib as _mpl
    _mpl.rcParams["svg.hashsalt"] = "biopath-skill"
    fig.savefig(base + ".svg", format="svg", metadata={"Date": None})
    fig.savefig(base + ".pdf", format="pdf",
                metadata={"CreationDate": None, "ModDate": None,
                          "Producer": "BioPath-Skill", "Creator": "BioPath-Skill"})
    fig.savefig(base + ".png", format="png", dpi=dpi, metadata={"Software": "BioPath-Skill"})
    plt.close(fig)
    for ext in ("svg", "png", "pdf"):
        path = base + "." + ext
        artifacts[ext] = {"path": path, "bytes": os.path.getsize(path)}
    svg_text = open(base + ".svg", "r", encoding="utf-8").read()
    artifacts["svg"]["editable_text_elements"] = len(re.findall(r"<text", svg_text))
    artifacts["svg"]["semantic_ids"] = len(re.findall(r'id="(?:entity|rel|band|legend|label|title)', svg_text))
    artifacts["svg"]["images"] = len(re.findall(r"<image", svg_text))
    artifacts["png"]["dpi"] = dpi
    artifacts["png"]["size_px"] = _png_size(base + ".png")
    return {"artifacts": artifacts, "metrics": metrics, "encoding": enc["legend"],
            "encoding_notes": enc["notes"], "size_scale": enc["size"],
            "missing_values": enc["missing"], "significance": enc["signif"],
            "renderer": {"backend": matplotlib.get_backend(),
                         "svg_fonttype": plt.rcParams.get("svg.fonttype"),
                         "pdf_fonttype": plt.rcParams.get("pdf.fonttype"),
                         "generator": "matplotlib"},
            "font": font_mode, "font_path": font_path,
            "label_substitutions": substitutions,
            "figure_inches": [round(fig_w, 2), round(fig_h, 2)]}


def _png_size(path: str) -> List[int]:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return [im.width, im.height]
    except Exception:
        return [0, 0]


def _draw_legend(ax, scene: Dict[str, Any], enc: Dict[str, Any], H: float, W: float) -> None:
    """Legend entries are derived from the relations/types actually drawn."""
    used_rel = [r for r in EDGE_ORDER
                if any(e["type"] == r and not e.get("negated")
                       and e.get("effect") != "not_required" for e in scene["edges"])]
    used_types = sorted({n["type"] for n in scene["nodes"]})
    has_negated = any(e.get("negated") for e in scene["edges"])
    has_not_required = any(e.get("effect") == "not_required" for e in scene["edges"])
    assocs = {n.get("membrane_association") for n in scene["nodes"]}
    has_peripheral = bool(assocs & {"peripheral", "associated", "recruited"})
    has_transmembrane = "transmembrane" in assocs
    ly = scene["legend"]["y0"]
    ax.add_line(Line2D([0.3, W - 0.3], [H - ly, H - ly], color="#cbd5e1", lw=0.8))
    t0 = ax.text(0.3, H - ly - 0.12, "Legend (auto-generated from drawn glyphs)",
                 ha="left", va="top", fontproperties=_fp(8.4), color="#334155")
    t0.set_gid("legend:title")
    col_x = [0.4, W * 0.36, W * 0.68]
    col, row = 0, 0
    has_uncertain = any(e.get("uncertain") and e.get("effect") != "not_required"
                        for e in scene["edges"])
    total = len(used_rel) + len(used_types) + int(has_uncertain) + int(has_negated) + \
        int(has_not_required) + int(has_peripheral) + int(has_transmembrane)
    max_rows = scene["legend"].get("grid_rows") or max(3, -(-total // 3))

    def next_slot() -> Tuple[float, float]:
        nonlocal col, row
        x = col_x[min(col, 2)]
        y = H - ly - 0.62 - row * 0.42
        row += 1
        if row >= max_rows:
            row, col = 0, col + 1
        return x, y

    for rel in used_rel:
        x, y = next_slot()
        sample = {"id": f"legend_{rel}", "type": rel,
                  "points": [[x, H - y], [x + 0.7, H - y]], "directed": True,
                  "effect": "unknown", "uncertain": False, "label": ""}
        _draw_relation(ax, sample, H)
        label = ax.text(x + 0.85, y, REL_LABEL.get(rel, rel), ha="left", va="center",
                        fontproperties=_fp(7.8), color="#334155")
        label.set_gid(f"legend:rel:{rel}")
    for etype in used_types:
        x, y = next_slot()
        ax.add_patch(Rectangle((x, y - 0.11), 0.5, 0.22,
                               facecolor=TYPE_FILL.get(etype, "#f8fafc"),
                               edgecolor="#334155", lw=0.7))
        label = ax.text(x + 0.62, y, etype, ha="left", va="center",
                        fontproperties=_fp(7.8), color="#334155")
        label.set_gid(f"legend:type:{etype}")
    if has_uncertain:
        x, y = next_slot()
        ax.add_line(Line2D([x, x + 0.7], [y, y], color="#1f2937", lw=1.2, ls=(0, (2, 1.6))))
        ax.text(x + 0.85, y, "hedged or unknown in source (dotted + ?)", ha="left", va="center",
                fontproperties=_fp(7.6), color="#334155")
    if has_negated:
        x, y = next_slot()
        ax.add_line(Line2D([x, x + 0.7], [y, y], color="#9ca3af", lw=1.2, ls=(0, (3, 2))))
        ax.text(x + 0.3, y + 0.12, "\u00d7", ha="center", va="bottom",
                fontproperties=_fp(8), color="#b91c1c")
        label = ax.text(x + 0.85, y, "stated not to occur (negated event)", ha="left", va="center",
                        fontproperties=_fp(7.6), color="#334155")
        label.set_gid("legend:negated")
    if has_not_required:
        x, y = next_slot()
        sample = {"id": "legend_not_required", "type": "requirement", "effect": "not_required",
                  "points": [[x, H - y], [x + 0.7, H - y]], "directed": True,
                  "uncertain": False, "label": ""}
        _draw_relation(ax, sample, H)
        label = ax.text(x + 0.85, y, "not required (dispensable; no causal claim)",
                        ha="left", va="center", fontproperties=_fp(7.6), color="#334155")
        label.set_gid("legend:not_required")
    if has_peripheral:
        x, y = next_slot()
        ax.add_patch(Rectangle((x, y - 0.11), 0.5, 0.22, facecolor="#f8fafc",
                               edgecolor="#334155", lw=1.0, linestyle=(0, (3, 1.6))))
        label = ax.text(x + 0.62, y, "membrane-associated (dashed outline)", ha="left",
                        va="center", fontproperties=_fp(7.6), color="#334155")
        label.set_gid("legend:membrane_associated")
    if has_transmembrane:
        x, y = next_slot()
        ax.add_patch(Rectangle((x, y - 0.11), 0.5, 0.22, facecolor="#f8fafc",
                               edgecolor="#334155", lw=1.0))
        label = ax.text(x + 0.62, y, "transmembrane (solid outline)", ha="left",
                        va="center", fontproperties=_fp(7.6), color="#334155")
        label.set_gid("legend:membrane_transmembrane")
    y_enc = H - ly - 0.62 - max_rows * 0.42 - 0.08
    for item in enc["legend"]:
        x, y = 0.4, y_enc
        y_enc -= 0.36
        scale_note = "" if item.get("transform", "none") in ("", "none") else \
            f", transform {item['transform']}"
        unit = f" {item['unit']}" if item.get("unit") else ""
        signif = ""
        if item.get("signif"):
            signif = f"; significance {', '.join(item['signif'])}"
        text = (f"{item['channel']} = {item['metric']}{unit} "
                f"{item['min']}\u2013{item['max']} over {item['n']} values{scale_note}"
                f"; missing {item['missing']}{signif}")
        if item["channel"] == "fill":
            ax.add_patch(Rectangle((x, y - 0.09), 0.4, 0.18,
                                   facecolor="#2c7fb8" if item["min"] != item["max"] else "#9ecae1",
                                   edgecolor="#334155", lw=0.5))
        else:
            for k, r in enumerate((0.10, 0.20)):
                ax.add_patch(Circle((x + 0.14 + k * 0.34, y), r,
                                    facecolor="white", edgecolor="#334155", lw=0.7))
        per_line = max(40, int((W - 1.5) / 0.096))
        for k, line in enumerate(textwrap.wrap(text, per_line) or [text]):
            label = ax.text(x + 0.92, y - k * 0.17, line, ha="left", va="center",
                            fontproperties=_fp(6.9), color="#334155")
            label.set_gid(f"legend:{item['channel']}:{item['metric']}" + (f":{k}" if k else ""))
        y_enc -= 0.17 * max(1, len(textwrap.wrap(text, per_line)))
    if enc.get("missing"):
        label = ax.text(0.4, y_enc, "missing value, drawn but not encoded: "
                                    + ", ".join(enc["missing"][:4]), ha="left", va="center",
                       fontproperties=_fp(7.2), color="#334155")
        label.set_gid("legend:missing")
        y_enc -= 0.36
    if enc.get("signif") and not any(i.get("signif") for i in enc["legend"]):
        label = ax.text(0.4, y_enc, "significance: " + ", ".join(enc["signif"]), ha="left",
                        va="center", fontproperties=_fp(7.2), color="#334155")
        label.set_gid("legend:significance")
        y_enc -= 0.30

    # ---- conditions stated in the source, printed under the legend
    cond_rows = []
    for e in scene["edges"]:
        if e.get("duplicate") or not e.get("conditions"):
            continue
        cond_rows.append(f"{e['id']} ({e['type']}): " + "; ".join(e["conditions"]))
    if cond_rows:
        y_cond = y_enc - 0.10
        t = ax.text(0.4, y_cond, "Conditions stated in the source:",
                    ha="left", va="center", fontproperties=_fp(7.4), color="#334155")
        t.set_gid("legend:conditions:title")
        y_cond -= 0.22
        per_line = max(40, int((W - 1.5) / 0.085))
        for k, row in enumerate(cond_rows):
            for j, line in enumerate(textwrap.wrap(row, per_line) or [row]):
                lab = ax.text(0.4, y_cond, line, ha="left", va="center",
                              fontproperties=_fp(6.9), color="#475569")
                lab.set_gid(f"legend:conditions:{k}" + (f":{j}" if j else ""))
                y_cond -= 0.19

