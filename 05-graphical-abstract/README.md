# SciGraphAbstract

Turn a paper, lab note or data table into a single-page graphical abstract
(question → method → key result → conclusion) and deliver an **editable layered
SVG** with PNG/PDF exports, an element-level provenance map and a run log.

- **Evidence-first canvas** — a statement is drawn only when its quote is located
  in the material and its numbers, units, object, polarity and direction match the
  cited text; table measurements are checked at the declared row, column and
  header unit, not "somewhere in the file".
- **Editable by construction** — one element per id, real `<text>`, provenance in
  `data-*`; a quantitative edit recomputes the bar geometry from the data scale
  (`data-baseline`, `data-px-per-unit`) instead of moving a label on its own.
- **Honest status** — `completed` / `partial` / `failed`, always with the reason;
  a missing renderer, a missing PDF tool or an exhausted time budget is reported,
  never rounded up to success.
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
# poppler's pdftotext / pdftoppm are used when present (PDF ingestion and verification)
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
panels). Everything after that is deterministic and takes a few seconds.

See `SKILL.md` for the nine modules (M1 preflight → M9 finalize), the scientific
rules, the degradation matrix and the self-check list; `examples/minimal/` is a
synthetic end-to-end example.

## Limits

- Bar charts only: line/scatter charts are not implemented yet.
- PDFs without a text layer are flagged `ocr_required`, not guessed.
- Raster materials are registered by metadata, not interpreted pixel-wise.
- The official fixed cases and `interface-example` were not published to
  participants, so all local runs use clearly labelled synthetic materials.

License: MIT (see `LICENSE`).
