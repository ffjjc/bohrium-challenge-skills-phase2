# SciGraphAbstract

Turn a paper, lab note or data table into a single-page graphical abstract
(question → method → key result → conclusion) and deliver an **editable layered
SVG** with PNG/PDF exports, an element-level provenance map and a run log.

Version 3.0.0 deepens visual hierarchy and scientific glyph grammar: content-aware
panel widths (charts and multi-entity mechanism panels receive more space), numbered
reading-order badges, membrane/nucleus cell pictograms and lumen/cargo vesicle
pictograms separated from material platelets. It retains the V2.1 shape-coded
relation legend and protected-scope edit verification.

## Core capabilities

- **Evidence-first canvas** — a statement is drawn only when its quote is located
  in the material and its numbers, units, object, polarity and direction match the
  cited text; table measurements are checked at the declared row, column and
  header unit.
- **Deterministic scientific graphics** — zero-baseline bar and grouped line charts
  share one data-to-pixel transform with editing; mixed dimensions on one axis are
  rejected instead of guessed.
- **Editable by construction** — one element per id, real `<text>`, provenance in
  `data-*`; a quantitative edit recomputes bar geometry from the stored data scale
  and then verifies every bar in the figure plus an untouched-object SHA-256.
- **Honest status** — `completed` / `partial` / `failed`, always with the reason;
  missing renderers, PDF verification tools or exhausted budgets are reported, not
  rounded up to success.
- **Contract-aware** — reads `case.json` at run time, rebuilds the result in the
  contract's nested shape (`outputs`), refuses illegal sub-paths, and never copies
  a field description back as a value.

## Install

Nothing to install for the core: Python 3.10+ and the standard library. Optional:

```bash
pip install pillow            # measured text metrics (otherwise estimated)
pip install cairosvg          # best SVG → PNG/PDF backend
# or: rsvg-convert / inkscape / a headless Chrome or Edge
pip install pypdf             # real PDF parse verification
# poppler's pdftotext / pdftoppm are used when present
```

`lxml` is optional: the generation path falls back to the standard-library XML
parser; the object-level edit path reports `lxml_missing` instead of crashing.

## Run

```bash
python scripts/run_pipeline.py \
  --case input/case.json --task-md input/task.md \
  --work work --out out --spec input/narrative_spec.json
```

The only step that needs reading the material is writing `narrative_spec.json`
(entities, sources with verbatim excerpts, claims, relations, measurements,
panels). Everything after that is deterministic.

See `SKILL.md` for the workflow, scientific rules and degradation matrix;
`examples/minimal/` is a synthetic end-to-end example.

## Limits

- Charts cover bar and grouped line plots; scatter/faceted plots are not implemented.
- PDFs without a text layer are flagged `ocr_required`, not guessed.
- Raster materials are registered by metadata, not interpreted pixel-wise.
- Official fixed cases were not published to participants; all local examples are
  clearly labelled synthetic materials.

License: MIT (see `LICENSE`).
