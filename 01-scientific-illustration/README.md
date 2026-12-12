# SciDiagram

Evidence-grounded scientific illustration: read the supplied material, model the
claims, draw a real vector figure, check it, and edit it without disturbing what was
not asked to change.

- **Editable by construction** — one `<g>` per element, real `<text>`, provenance in
  `data-*`, no flattened outlines.
- **Traceable** — every entity and relation cites `EVD-####` ids that point at a page,
  line, sentence or CSV cell; the validator re-checks each quote against the material.
- **Three formats, one geometry** — SVG, PNG and vector PDF are rendered from the same
  resolved scene, so they cannot disagree.
- **Honest status** — `success`, `partial`, `failed`, always with a reason. A failed
  render is never reported as a success.

## Install

Nothing to install for the core: Python 3.9+ and the standard library. Optional, for
better output:

```bash
pip install pillow fonttools      # measured text, font subsetting, Pillow rasteriser
pip install cairosvg              # highest-fidelity SVG → PNG
# a headless Chrome/Edge is used automatically when cairosvg is absent
```

`pdftotext`/`pdftoppm` (poppler) are used when present for PDF ingestion and PDF text
verification; PyMuPDF and pypdf are the fallbacks.

## Run

```bash
python scripts/pipeline.py doctor
python scripts/pipeline.py intake --input ./case --work ./work
python scripts/pipeline.py build  --input ./case --work ./work --out ./out --spec spec.json
python scripts/pipeline.py edit   --input ./case --work ./work --out ./out --ops ops.json --ir ./out/ir.json
python scripts/pipeline.py demo   --out ./demo-out     # bundled synthetic example
```

In the official runtime the same commands run against `/input`, `/app/work` and
`/app/output`; `result.json` is written to the output directory.

## Repository layout

```
SKILL.md                 agent-facing contract and workflow
scripts/pipeline.py      CLI: doctor | intake | build | edit | validate | demo
scripts/scidiagram/      materials, ir, layout, svgout, pdfout, render,
                         validate, semantics, edit, svgimport, contract,
                         textmetrics, util
resources/               schema.json, styles.json, export_profiles.json
references/              visual rules, runtime contract, authoring, evidence, troubleshooting
examples/demo_case/      synthetic example (explicitly not an official case)
```

## How it works

```
materials ──► digest (EVD-####)
                │
spec ───────────┼──► IR (entities, relations, groups, data, uncertainties)
                │        │
                │        ├──► layout (ranks, rows, routing, legend) ──► scene
                │        │                                            │
                │        │                    ┌───────────────────────┤
                │        │                    ▼                       ▼
                │        │                 SVG writer             PDF writer
                │        │                    │                       │
                │        │                    └─────► rasteriser ◄─────┘
                │        ▼
                └──► validation (IR/SV/SE/EX) ──► result.json + validation.json
```

Edits re-enter at the IR (geometry changes) or at the SVG text (attribute changes) and
are diffed element by element against the previous drawing.

## Tests

The local suite (`04-Local-Testing/tools/run_tests.py` in the development workspace)
runs 19 real scenarios: text/CSV/PDF/SVG ingestion, mechanism and workflow figures,
a declared output contract, three edit paths, six failure modes, determinism, two
ablations and a runtime-directory simulation. Results are recorded verbatim, including
any test that fails.

## Limits

See `SKILL.md` §"Honest limitations": row wrapping instead of free placement, label
chips instead of false containment, no OCR for bitmaps, no judgement of scientific
truth, and dependence on an external font for CJK glyphs.

## License

MIT — see `LICENSE`.
