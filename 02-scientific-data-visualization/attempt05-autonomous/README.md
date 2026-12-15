# SciChart-Trace

Source-bound scientific chart generation and editing for unfamiliar case inputs.

Given a data file and a description of the wanted figure, the skill produces a
vector figure in which every drawn bar, point, error arm, heat cell, pie sector,
box statistic and flier is addressable, traceable to the cell it came from, and
checked against an independent re-measurement of the rendered geometry. The text
is checked the same way: every character is measured against the installed font
files before anything is drawn.

## What it is for

- Turn an unfamiliar CSV/TSV/JSON/XLSX plus a chart request into a figure without
  manual data handling.
- Prove that the figure encodes the numbers in the file, rather than asserting it.
- Prove that every character in the figure can actually be drawn by the fonts on
  the machine, including Chinese labels that appear only in the data.
- Revise an existing figure (style, text, one data point, or a foreign SVG with no
  source table) without silently changing anything else.
- Report honestly: what was checked, what failed, what could not be checked, and
  what the method cannot see.

## Quick start

```bash
python scripts/scichart.py probe --out ./work          # what this host can do
python scripts/scichart.py selfcheck                   # smoke test on a toy table
python scripts/scichart.py run --spec examples/minimal_example.json --out ./out --work ./work
python scripts/scichart.py validate --dir ./out        # re-run the checks
python scripts/scichart.py edit --spec spec.json --ops ops.json --case case.json --out ./out
python scripts/scichart.py edit-svg --src figure.svg --ops ops.json --out ./out
```

## Layout

```
SKILL.md                     entry point and runtime contract
METHOD.md                    data model, id scheme, validation, edit taxonomy
LIMITATIONS.md               what is not established, and the stated conventions
scripts/input_reader.py      csv/tsv/json/xlsx reading with sha256 and cell status
scripts/data_model.py        records, series, matrix, key joins, transforms, anomalies, box stats
scripts/chart_model.py       marks, presets, style whitelist, spec validation, ids
scripts/text_coverage.py     font indexing, per-glyph coverage, stack resolution, glyph warnings
scripts/renderer.py          matplotlib rendering with per-element gid, vector colour scale
scripts/svg_fallback.py      degraded SVG backend; png and pdf derived from the same svg
scripts/svg_backend.py       SVG parsing, tick calibration, geometry inversion, editing
scripts/binding.py           element <-> record mapping, legend, fliers, coverage
scripts/validator.py         independent re-check and validation_report.json
scripts/editor.py            style / annotation / data / foreign-svg edits, transactions
scripts/contract_adapter.py  output_contract discovery, recursive fill, reference check
scripts/export_check.py      png / svg / pdf inspection, cross-format content comparison
scripts/environment_probe.py capability and font-coverage report
scripts/scichart.py          CLI: run, validate, edit, edit-svg, probe, selfcheck
schemas/                     internal ChartSpec schema (not the official result schema)
presets/                     style presets, explicitly labelled as engineering defaults
examples/                    a two-file example with its expected outputs
```

## Requirements

Python 3.9+, numpy, matplotlib, Pillow. Poppler (`pdftoppm`, `pdftotext`) is used
for PDF verification and degrades to `NOT_RUN` when absent. `cairosvg` is
optional: when present, the degraded backend writes its PNG and PDF from the same
SVG and `edit-svg` can render previews; when absent, those are reported
`NOT_RUN`. `pandas`, `scipy`, `seaborn` and `openpyxl` are not required; the
readers are self-contained. No JSON Schema library is required either; the
contract interpreter is written against the standard library and reports the
keywords it does not decide.

## Version 1.4.0

Version 1.4.0 keeps 1.3.0 and adds a bidirectional provenance trace. Every run
and both sides of a transactional edit now write `provenance_trace.json`, an
index that resolves an element entry to its exact source cell (file, sha256,
sheet, row, column, raw text, value, unit) and a source record back to every
element entry that encodes it. Element entries retain `entry_index` because one
`element_id` can repeat (a legend is emitted once per series). The new
`scichart.py trace --dir ... [--element ID | --record ID]` command queries either
direction without re-rendering. An independent core check, `TRA-01`, rebuilds the
trace from `data_spec.json` and `element_mapping.json` and fails when any
locator, entry or index differs; a tampered trace is refused instead of being
trusted.

## Version 1.3.0

Version 1.3.0 keeps 1.2.1 and closes four source-semantics defects that an
independent probe reproduced in 1.2.1:

- (a) a series `source_id` that is not one of the loaded sources stops the run;
  1.2.1 silently fell back to the primary table when the two files shared column
  names. Source ids must now be unique, every declared path must exist, and an
  optional declared `sha256` is verified.
- (b) the unit of an error column is honoured: a centre in mg with an SD column
  in g is refused unless `errors.unit_conversion {authorized, reason, from, to,
  factor}` is declared, and an authorised conversion scales only the error
  quantity (100/200/300 mg for SD 0.1/0.2/0.3 g). A negative error magnitude is
  refused; negative absolute bounds (`kind: "ci"`) are legal positions and are
  drawn, no longer skipped.
- (c) error quantities are read from the joined row of the matched key, not from
  the position in the error table's file; a shuffled, reversed or three-table
  join now gives the SD that belongs to each category. `errors.source_id` may
  name a separate error table joined on the same key. A duplicate or missing key
  is refused, extra keys are reported as `join_extra_keys`.
- (d) `series.unit` may only differ from the header unit with an authorised
  `unit_conversion` whose factor equals the tabulated unit ratio; `unit: "g"` on
  a column in mg is refused instead of relabelling the numbers.

Validation gains an independent source-semantic gate (`SSG-00` to `SSG-04`),
`BIND-04` (an error element's claimed centre and bounds must equal its series)
and `ERR-LOG` (an error bar whose end reaches zero on a log axis forbids
`complete`). All of them are core checks.

## Version 1.2.1

Version 1.2.1 keeps 1.2.0 and adds: (a) the error-bar note is drawn on its own
line above the axes and the title is lifted by the note's height, so the two no
longer overlap; (b) a unit in an axis label may carry a comma-separated
qualifier (`Dose (ug/mL, log scale)`), and the unit before the comma is what is
compared with the column unit; (c) a logarithmic axis now uses decade ticks
(0.1, 1, 10, 100) instead of linear ticks bunched at the right end, and the
degraded SVG fallback refuses `log_x` rather than drawing it linearly; (d) a
title wider than the canvas is reported, and because its clipped tail is lost
in the PDF text layer the run ends as `validation_failed` instead of `complete`.
A continuous x axis is requested with `x_column` + `x_type: "numeric"`; do not
declare a numeric dose or time column as `category_column`.

## Version 1.2.0

Version 1.2.0 keeps the 1.1.1 code base and its behaviour; it adds the official
runtime contract to `SKILL.md` (input and output locations, the 64-request /
900 s / 16,384-token budget, the skill-resource limits) and records in
`LIMITATIONS.md` that the challenge's declared `interface-example` data resource
and an official per-case result schema were never obtainable from the platform,
so the contract a case carries stays the only field list to mirror. The whole
regression suite, the patch suite, the injections and the end-to-end tasks were
re-run on this version with the same results as 1.1.1.

## Output

`result.json` carries exactly the fields the case's `output_contract` declares.
When the case states no contract, a documented fallback structure is written.
The audit of that mapping — where the contract was found, which fields were
filled, which required field could not be, which keywords were not decided, and
the status that followed — lives in `contract_audit.json`, outside the result.
When the status is not `complete`, `failure.json` carries the reason and the
limits, because a contract is free to declare very few fields. Alongside them:
`chart_spec.json`, `data_spec.json`, `source_manifest.json`,
`element_mapping.json`, `provenance_trace.json`, `validation_report.json`,
`text_report.json`, `run_log.json`, and the figure itself in SVG, PNG and PDF.

## Status values

`complete` · `partial` · `material_missing` · `invalid_input` · `cannot_judge` ·
`validation_failed` · `runtime_failure`

A validation check is `PASS`, `FAIL`, `NOT_RUN` or `UNVERIFIED`; the last two
never count as a pass. Checks are split into core and auxiliary: a core failure
prevents `complete`, while auxiliary evidence that could not be gathered becomes a
stated limit.
