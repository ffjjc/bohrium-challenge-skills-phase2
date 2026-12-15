---
name: scientific-illustration
description: >
  Turn supplied research material (PDF, CSV, Markdown, plain text, SVG) into an
  editable, evidence-linked scientific figure - mechanism schematics, workflow
  diagrams and data charts - and edit an existing figure while keeping every
  untouched element in place. Use when a task asks for a publication-style
  schematic, a pathway/mechanism drawing, a methods workflow, or a figure revised
  from source data, especially when the figure must cite where each claim comes
  from and must be delivered as editable SVG plus PNG and PDF.
version: 1.5.0
license: MIT
entrypoint: scripts/pipeline.py
runtime: python3 >= 3.9
---

# SciDiagram — evidence-grounded scientific illustration

This skill builds figures from the material it is given, records where every
element came from, checks the drawing before shipping it, and writes real SVG,
PNG and PDF. It never invents a source, a number or a completed render.

## When to use it

- A mechanism, pathway or signalling schematic derived from a paper, review or notes.
- A methods/workflow figure (sample prep → measurement → analysis, including parallel branches).
- A chart drawn from a supplied table, where axis, legend and values must agree with the file.
- An edit request on an existing figure ("rename this node", "move that box", "update the data").

## When not to use it

- Photographic or microscopic images, blots, gels, or anything requiring pixel-level retouching.
- Figures that must reproduce a copyrighted panel exactly; this tool redraws from claims, it does not trace.
- Deciding whether a claim is scientifically true. Validation is structural; the scientific reading stays with you.

## Quick start

```bash
# 0. check the environment (fonts, PDF tools, rasteriser, browser)
python scripts/pipeline.py doctor

# 1. read the case material, index every sentence/cell as EVD-####, and write a
#    candidate task brief + spec skeleton you then verify (recommended first step)
python scripts/pipeline.py prepare --input /input --work /app/work
#    -> /app/work/brief.md, task_brief.json, spec.skeleton.json, digest.json

# 2. check the candidates against the quoted evidence, save your spec, then build
python scripts/pipeline.py build --input /input --work /app/work --out /app/output --spec /app/work/spec.json

# 3. edit an existing figure (SVG in /app/output or /input)
python scripts/pipeline.py edit --input /input --work /app/work --out /app/output --ops ops.json --ir /app/output/ir.json
```

`build` and `edit` accept `--json` for a machine-readable summary; with `--json` the
log echo is silenced so stdout is one JSON object. Exit code 0 means "ran and
produced an honest status"; read `result.json.status` for the outcome. `intake`
alone (without `prepare`) is still supported and does the same evidence indexing.

## What goes in, what comes out

Input directory (defaults to `/input`, falls back to `./input`):

| File | Required | Purpose |
|---|---|---|
| `case.json` | yes (or `task.md`) | `case_id`, `task`, optional `output_contract` |
| `task.md` | fallback | the work order when `case.json` is absent or thin |
| `*.pdf`, `*.csv`, `*.md`, `*.txt`, `*.svg`, `*.png` | at least one | the evidence base |
| `spec.json` | optional | a pre-authored spec; otherwise author one from the digest |

Output directory:

| File | Contents |
|---|---|
| `figure.svg` | the deliverable: layered, one `<g>` per element, `data-*` provenance, real `<text>` |
| `figure.png` | raster preview at the export DPI, with a pHYs DPI stamp |
| `figure.pdf` | vector PDF, fonts subset and embedded, text extractable |
| `result.json` | `case_id`, `status`, `status_reason`, artefacts with SHA-256, sources, uncertainties, changes, validation |
| `result.md` | the same story for a human reader |
| `ir.json` / `scene.json` | the semantic model and the resolved geometry (input for later edits) |
| `digest.json` | the material index behind every `EVD-####` |
| `validation.json` / `validation.md` | findings by severity plus measured metrics |
| `coverage.json` | source_claim → spec → IR → SVG element id → validation codes for every entity and relation |

## What changed in 1.5.0

- **CJK text is rendered with a CJK-first font stack.** `<text>` nodes containing CJK
  characters now declare a CJK family before Arial and carry `xml:lang="zh"`, so the
  SVG source itself specifies the correct font priority.
- **CJK-aware raster/PDF backend selection.** When CJK text is present and a browser
  is available, the real SVG is rasterised and printed by the browser instead of
  CairoSVG or the internal TTC subsetter. This fixes two measured defects: tofu
  boxes in PNG previews and wrong visible glyphs in PDF (for example 细胞膜 shown as
  磷脂膜 while extracted text was correct). Without a browser, PNG falls back to
  Pillow with the resolved CJK font file.
- **Bilingual cross-format verification.** Tests compare PDF text extraction and a
  PDF-to-PNG visual roundtrip against the browser PNG; Latin-only figures keep the
  faster deterministic CairoSVG/internal-PDF path.

## What changed in 1.4.0

- **Data marks are traceable one by one.** Every bar, point, value label and error
  bar carries stable `data-dataset-id`, `data-category`, `data-series`, `data-value`,
  `data-row` and `data-column` attributes. `coverage.json` now adds one `dataset`
  claim and one `data_point` claim per plotted value; each point is joined to the
  exact CSV cell evidence (`EVD-####`) and records the value observed back from the
  SVG and whether the two agree.
- **Coverage follows edits.** After an `ir` edit or a DOM edit of a Skill-generated
  figure, `coverage.json` is refreshed from the edited SVG, so updated values and
  their new cell evidence are reflected instead of leaving a stale matrix.
- **Chart coverage is no longer empty.** For a pure data chart the summary reports
  `datasets`, `data_points`, `data_points_bound` and `data_points_matching`.
- **Edit results respect strict contracts.** When an `output_contract` declares
  `changes` as an array, the edit record is wrapped into an array (and an object
  contract receives one object) before projection, so a valid `set_data` edit no
  longer degrades to `partial` on a type mismatch.
- All 1.3.0 guarantees remain: honest status, recursive strict contracts, path safety,
  `prepare`, separator-aware wrapping and source-preserving edits.

## What changed in 1.3.0

- **Status equals reality.** `status_from` checks the declared export set and the files on disk
  (missing, empty or corrupt PNG/PDF/SVG → `partial`); the CLI summary, `result.json`,
  `run_report.json` and the exit code are reconciled after re-reading the written result. A
  run that explicitly asks for SVG only (or passes `--skip-render` / `--formats svg`) is
  allowed to succeed without previews.
- **Recursive strict contracts.** Nested object schemas and object arrays are projected onto
  their declared properties (so `artifacts` items can be `path` + `format` only under
  `additionalProperties: false`); `$ref` to `#/$defs/...` and `allOf` are resolved for
  projection; `jsonschema` validates when installed; unfillable required fields are reported,
  never fabricated.
- **Path safety.** Materials, CSV datasets and referenced outputs must resolve inside the
  authorised input/output directory; `../`, absolute escapes, symlinks and junctions are
  rejected and recorded in `digest.json.warnings`.
- **`prepare`.** Reads the real case, materials and task, and writes a candidate brief and spec
  skeleton (entities, relations with cue words, table columns/units, required artifacts,
  uncertainties). Candidates are labelled as candidates and must be checked against quotes.
- **Separator-aware label wrapping.** Over-long scientific names break at `-`, `/`, en-dash or
  punctuation before a character break, so identifiers such as `ATG12-ATG5-ATG16L1` no longer
  split mid-name.

## Workflow the agent should follow

1. **Intake.** Run `intake` (or `build`). Read `digest.json`: it lists each evidence id, its
   locator (file, page, line or sentence; CSV row and column) and the verbatim quote.
2. **Read the material.** Decide the claim structure yourself: what the entities are, which
   relation each sentence asserts (activation, inhibition, binding, sequence, transport,
   modification, regulation, feedback, co-expression, membership, association), and which
   compartment or stage each entity belongs to.
3. **Author the spec.** Cite evidence by id only from the digest. If a claim has no support,
   say so: leave `evidence` empty and set `confidence: "unsupported"`, or record it in
   `uncertainties`.
4. **Build.** The layout engine ranks the graph, wraps wide graphs into rows, routes edges
   around obstacles, draws the legend and exports all three formats.
5. **Validate.** Read `validation.json`. P0 findings block "success"; fix the spec, not the report.
   Re-run until P0 is zero or the remaining P0 is a real limitation you must report.
6. **Edit on request.** Use the IR path when geometry may change (move, add, remove, data
   update), the DOM path for label/style/attribute tweaks on any SVG.
7. **Deliver.** Report `status`, the artefact list, and every uncertainty that survived.

## Authoring spec

```json
{
  "title": "EGFR-MAPK signalling with negative feedback",
  "subtitle": "optional second line",
  "task_type": "generate",
  "layout": {"mode": "layered", "direction": "LR", "columns": 3},
  "groups":    [{"id": "nucleus", "label": "Nucleus", "type": "compartment"}],
  "panels":    [{"id": "A", "title": "Receptor activation"}],
  "entities":  [{"id": "erk", "label": "ERK", "category": "enzyme", "group": "cytoplasm",
                 "panel": "A", "evidence": ["EVD-0004"], "confidence": "supported"}],
  "relations": [{"source": "mek", "target": "erk", "type": "activation",
                 "label": "phosphorylation", "evidence": ["EVD-0004"]}],
  "data":      [{"id": "D1", "path": "measurements.csv", "chart": "bar",
                 "category_column": "Treatment", "value_columns": ["Viability (%)"],
                 "y_label": "Percentage of cells (%)"}],
  "legend": {"relations": true, "categories": true, "position": "bottom"},
  "uncertainties": [{"statement": "Two sources disagree on the direction.",
                     "kind": "conflict", "evidence": ["EVD-0002", "EVD-0004"]}],
  "export": {"preset": "double_column", "dpi": 300, "formats": ["svg", "png", "pdf"]}
}
```

Field rules that matter:

- `entities[].id` is a slug; it becomes `id="ent-<slug>"` and `data-entity-id` in the SVG.
- `category` selects shape and colour from `resources/styles.json` (22 categories; unknown
  categories fall back to a neutral style and raise IR011).
- `confidence`: `supported` (default), `inferred`, `conflict`, `unsupported`. Inferred and
  conflicting relations are drawn dashed, and `conflict` also gets a `?` marker.
- `relations[].type` must be one of the vocabulary in `resources/styles.json`; each type has a
  fixed marker so the figure never relies on colour or line style alone.
- `data[].value_columns` must exist in the CSV header. A missing column is a hard error (IR030),
  never a silent fallback to whatever columns happen to be numeric.
- `evidence` entries are `EVD-####` ids from `digest.json`. Do not type a quote where an id belongs.

## Chart mode

`layout.mode: "chart"` (or the presence of `data`) draws one or more datasets inside the figure.
Supported charts: `bar` (grouped), `line`, `scatter`. Values come straight from the CSV; missing
cells stay gaps and are reported, never imputed. Series colours come from the palette and are
repeated in the legend, so the legend is generated from the data rather than typed by hand.

## Editing

Two paths, one command:

| Mode | Use for | Behaviour |
|---|---|---|
| `dom` | any SVG (including hand-made or third-party) | in-place attribute and text edits; untouched markup stays byte-identical |
| `ir` | figures this tool produced | changes the semantic model, re-routes affected edges, keeps pinned positions, re-renders all formats |

IR operations: `set_label`, `set_style`, `move`, `add_entity`, `remove_entity`, `add_relation`,
`remove_relation`, `set_value`, `set_data`, `set_legend`.
DOM operations: `set_label`, `set_style`, `set_font_size`, `set_text_attribute`, `move`, `delete_element`.

```json
{"operations": [
  {"op": "set_label", "target": "erk", "text": "ERK1/2"},
  {"op": "move", "target": "raf", "dx": 14, "dy": 18},
  {"op": "set_data", "dataset": "D1", "path": "measurements_v2.csv"}
]}
```

Every edit run writes an element-level diff: added, removed, changed, unchanged ratio and a list
of changes outside the declared scope. A change outside scope is reported, not hidden.

## Validation reference

| Code | Severity | Meaning |
|---|---|---|
| IR001-IR003 | P0 | duplicate ids, dangling endpoints, self-loop or malformed relation |
| IR004 | P1 | entity or relation without any evidence |
| IR005/IR006 | P0 | evidence id unknown, or its quote no longer matches the material |
| IR007 | P0 | a stated number or unit is not supported by the cited evidence |
| IR008 | P1 | confidence label contradicts the evidence |
| IR011 | P1 | unknown category or relation type fell back to a default |
| IR030 | P0 | dataset failed to load, or a requested column is missing |
| IR031-IR033 | P1/P2 | unit mismatch, duplicate categories, missing values |
| IR034 | P1 | relations cross panel boundaries; panels merged to keep the connections |
| SV002 | P0 | duplicate SVG ids |
| SV003/SV004 | P1 | missing `data-*` provenance, text not real `<text>` |
| SV006 | P0 | a relation in the model never reached the SVG |
| SV007/SV008 | P1 | element outside the canvas, label overflowing its shape |
| SV009/SV010 | P1 | node overlap, edge crossing an unrelated node |
| SV011 | P1 | a relation lost its semantic marker |
| SV012 | P1 | legend and drawing disagree |
| SV013 | P1 | a compartment box encloses a node that is not its member |
| SV014 | P1 | CJK text without a resolved CJK font |
| SV015 | P1 | legend symbol detached from its label row |
| SV016 | P2 | an SVG length unit or viewport could not be resolved as declared (percentage width, no viewBox) |
| SV017 | P0/P1 | active content or external references: the file was not opened in a browser (P0 for script/event handler/DTD, P1 for remote or local references) |
| SV018 | P1 | an edge label plate overlaps a node or another label |
| SV019 | P1 | a chart label overlaps another category label or an error bar |
| CH001 | P1 | a plotted bar or point does not sit at its data value |
| SE001/SE002 | P0 | the wording states the opposite of the drawn relation (activation vs inhibition), or negates it |
| SE003 | P0 | the drawing asserts a different relation type from the one the sentence states (binding drawn as activation) |
| SE004 | P0 | the drawn direction is reversed relative to an explicit passive construction |
| SE005 | P0/P2 | no predicate supports the relation; two entities are only mentioned together (P2 when the relation type is not causal) |
| SE006 | P1 | the cited sentences disagree with each other about this relation |
| SE007 | P2 | the evidence is conditional or hedged while the drawing states it plainly |
| SE008 | P0/P1 | the predicate belongs to a different entity pair (P1 when the relation is already drawn as uncertain) |
| EX001-EX003 | P0/P1 | an export is missing, corrupt or fails re-reading |
| EX004 | P1 | the edited SVG uses features the fallback rebuild cannot reproduce |

`SE001`-`SE005` are downgraded from P0 to P1 when the relation is already drawn with
`confidence` `conflict`, `uncertain` or `unsupported`: the figure does not assert it as settled, so
the finding stays visible without claiming a false statement. `IR039`-`IR041` report entities whose
labels cannot be matched to their evidence (different script, missing quote, unsupported endpoint).

P0 → `status: partial` (or `failed` when no SVG exists). P1 does not change `status` unless it is
listed as degrading. A run that refused to open an SVG in a browser never reports `success`, because
the preview is not what a reader will see. A clean report means the drawing is consistent with its
sources; it does not mean the biology is right.

## Runtime contract behaviour

- With `/input/case.json` present, `case_id` is copied into `result.json`; without it the id is
  derived and labelled.
- If `output_contract` is present, its fields are filled by semantic similarity and
  `schema_source` records where the schema came from. When no contract is published, the block
  falls back to `fallback_semantic_v1` with the six slots the task asks for, and says so.
- When the contract sets `additionalProperties: false`, `result.json` contains only the declared
  fields and the full run report goes to `run_report.json` beside it. A field that cannot be filled
  honestly (a string slot that would need a whole object, an enum without the true status) is left
  out and reported under `output_contract.unfilled`; the status drops to `partial` instead of being
  renamed to fit the enum. `result_file_check` re-reads the written file and validates it again.
- Artefact paths are relative to the output directory; nothing points at `/app/work` or an
  absolute path.
- Text files stay under 500 KB each and under 2 MB in total; a run of eleven nodes plus three
  formats takes a few seconds and does not approach the request or token budget.

## Honest limitations

- Wide graphs wrap into rows. A row that flows right-to-left is never produced, so the return
  connector from one row to the next is long; two dense mechanisms may be better as two figures.
- A group whose members are scattered across rows is drawn as a dashed label chip instead of a
  box, because a box would assert a containment that is false.
- Panels are drawn only when every relation stays inside its panel; otherwise the panels are
  merged and IR034 records why.
- Bitmap input is recorded as material (size, hash) but no OCR is performed, so it yields no
  evidence ids.
- Final text can break mid-token on very long chemical names; check the PNG.
- PDF text extraction depends on `pdftotext`; without it the reader falls back to PyMuPDF or
  pypdf, then to a clearly reported failure.
- For CJK text, PDF/PNG prefer a browser so the real SVG fonts are used. Without a browser,
  the internal PDF writer's TTC subsetting can select visually wrong CJK glyphs even when
  extracted text is correct; inspect the rendered PDF.
- An incoming SVG is parsed without entity expansion and is opened in a browser only when it
  carries no script, event handler, DTD or external reference. When it does, the edited vector file
  is still written and the previews come from a sanitised rebuild, with SV017 saying so.
- SVG length units (`px`, `mm`, `cm`, `in`, `pt`, bare numbers) are resolved to CSS pixels;
  `100%` cannot be resolved for a standalone file, so the viewBox is used and SV016 records it.
- Semantic checks work on the sentences the material contains. A relation stated in a table, a
  figure legend or a language without a detectable verb frame is reported as unverifiable rather
  than silently supported.

## Files

- `scripts/pipeline.py` — CLI (`doctor|intake|build|edit|validate|demo`).
- `scripts/scidiagram/` — modules: `materials`, `ir`, `layout`, `svgout`, `pdfout`, `render`,
  `validate`, `semantics`, `edit`, `svgimport`, `contract`, `safety`, `textmetrics`, `util`.
- `resources/` — `schema.json` (spec schema), `styles.json` (categories, relations, palette),
  `export_profiles.json` (journal presets).
- `references/` — visual rules, runtime contract guide, authoring guide, evidence and validation,
  troubleshooting.
- `examples/demo_case/` — a small synthetic example that is explicitly not an official case.
