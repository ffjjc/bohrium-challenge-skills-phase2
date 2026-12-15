---
name: scichart-trace
description: Build a publication-quality scientific figure from an unfamiliar case input, keep every drawn element traceable to a source cell, verify that every character of the figure can actually be drawn, validate the rendered geometry independently, and support fidelity-preserving edits of a generated figure or of a figure that arrives as an SVG alone. Use when a case supplies data plus a description of the wanted chart, or when an existing figure must be revised without changing its scientific content.
version: "1.4.0"
---

# SciChart-Trace

Source-bound scientific chart generation and editing. The skill produces a figure,
a provenance graph, an independent validation report and a machine-readable
result — and it refuses the steps it cannot take honestly.

## When to use

- A case gives a data file (CSV/TSV/JSON/XLSX) plus a description of the wanted
  figure or a set of edits.
- An existing SVG figure has to be revised (labels, colours, one data point)
  without silently changing anything else, including when no source table exists.
- A figure already exists and you need to know whether the drawn marks actually
  encode the numbers in the file, and whether its text can be read at all.

## Inputs

| input | where | required |
| --- | --- | --- |
| case description | `/input/case.json`, `/input/task.md` | one of them |
| data | path named by the case, or `/input/*.csv` | yes, except for `edit-svg` |
| chart request | a ChartSpec (see `schemas/chart_spec.schema.json`) | yes, except for `edit-svg` |
| existing figure | an `.svg` path, for edits | only for editing |

`schemas/chart_spec.schema.json` is an **internal interface**. The official
per-case result schema was never published; the skill reads whatever
`output_contract` the case carries and mirrors its field names into
`result.json`.

## Official runtime contract

These points are quoted from the challenge statement and its runtime contract;
they are fixed by the platform, not by this skill.

- One run receives `/input/case.json` and `/input/task.md`. The case names the
  material and carries an `output_contract`; **no official per-case result schema
  or validator has been published** (the platform reports `contract_status:
  "unknown"`), so the contract a case carries is the only field list to mirror.
- Work under `/app/work`; final artifacts and `result.json` belong under
  `/app/output`. `result.json` must contain every field of the original
  `output_contract` and the real `case_id`.
- Editable outputs should be accompanied by real rendered PDF/PNG previews; a
  partial result must state its limits; missing software state or data must not
  be invented.
- Budget per response: 64 model requests, 900 s, 16,384 tokens including
  reasoning. Three fixed cases, three repetitions per condition.
- Skill resources: at most 50 UTF-8 text files, 500 KB each, 2 MB total, no
  symlinks. Runtime artifacts (SVG/PNG/PDF) are produced under `/app/output`, not
  shipped in the skill directory.

## Workflow

1. **Read the case.** Locate the data, the requested figure and the output
   contract. The contract is looked for at any depth under a key whose name
   mentions contract, schema, output, response or expectation, and is accepted in
   four shapes: a list of field names, a map of field → type, an object schema with
   `properties`, or a root schema with `type`. Never invent a `case_id`, a path or
   a field name.
2. **Parse the data with provenance.** Every numeric cell becomes a record with
   `source_id`, file, sha256, sheet, row, column, raw text, parsed value, unit
   and status (`parsed` / `missing` / `nonnumeric` / `scientific` / `edited`).
   Nothing is filled, sorted or averaged silently.
3. **Join files by key.** Rows from a second file are matched on a key column
   (`join.key_column`, defaulting to the category column), never on row order.
   A key present in one file only, a duplicated key, or a missing key column
   stops the run with the offending values listed. A source named by
   `data.sources[]` must have a unique `source_id` and an existing file; a
   series `source_id` (or `errors.source_id`) that is not one of the loaded
   sources stops the run — an explicitly named source is never replaced by
   another table, whatever its column names. A declared `sha256` is verified
   against the file before reading.
4. **Build the ChartSpec.** Category order follows first appearance in the file.
   Duplicate labels stay separate rows. A numeric `x_column` is drawn in data
   units and a categorical mark on such an axis is refused. A unit conversion
   needs an explicit factor, an authorisation flag and a reason, and it scales
   the centre **and every error quantity** by the same factor.

   Units are read from the header (`value (mg)`). `series.unit` may only differ
   from the header unit when an authorised `unit_conversion` is declared whose
   factor agrees with the tabulated ratio of the two units; assigning `unit: "g"`
   to a column in mg is refused as a relabelling. The unit of an error column
   must equal the centre unit or be converted by its own
   `errors.unit_conversion {authorized, reason, from, to, factor}`; an error
   column without a unit is recorded as the anomaly `error_unit_missing`. A
   negative error magnitude is refused; negative absolute bounds (`kind: "ci"`
   with `lower_column`/`upper_column`) are positions on the axis and are drawn
   as given. When the centre and its uncertainty live in different files,
   `errors.source_id` names the error table and is joined on the same key.
5. **Choose the fonts by measurement, not by assumption.** Every string the figure
   will draw is collected first (titles, axis labels, categories, series and
   legend names, panel ids, colour-scale labels, annotations, custom text). Font
   families are indexed from the font files actually installed — through
   matplotlib's font manager when it imports, otherwise through the font
   directories of the platform read with Pillow — and the code points of those
   strings are measured against each family's character map. A stack is built that
   covers them, a Latin face is kept late in the list for `µ`, `−`, `²`, `Å`, and
   the result is written to `text_report.json`. No Windows font path is
   hard-coded and the family value `auto` never reaches the SVG.
6. **Render** to SVG with real `<text>` (no outline conversion), `pdf.fonttype 42`
   and a per-element `gid`, so that every bar, point, error arm, heat cell, box
   statistic and pie sector is addressable as `p1-bar-S1-C01`. Warnings raised
   while drawing (`tight_layout`, `canvas.draw`, every `savefig`) are captured, so
   a glyph that matplotlib had to replace is recorded instead of printed and lost.
7. **Bind** each element to the record(s) it encodes, in both directions,
   including legend handles, fliers and the colour scale, and report coverage as
   a ratio with its numerator and denominator.
8. **Validate independently.** Re-read the original files, recompute the expected
   value of every element from the raw cells and the declared transformation,
   recover the axis mapping from the drawn tick marks, invert the geometry and
   compare — signed bars, every polyline vertex, every pie sector angle, cell
   colours, box statistics and fliers. The source-semantic gate (`SSG-00` to
   `SSG-04`) rebuilds the categories, join rows, source table, unit factor and
   error rows from the original spec and the files on disk only — never from the
   generator's own data model — and compares centre, error magnitude/bounds,
   record position and final unit with what was delivered; `BIND-04` holds each
   error element's claimed centre and bounds to its series, and `ERR-LOG` refuses
   an error bar whose end reaches zero or below on a log axis. `TRA-01` rebuilds
   `provenance_trace.json` from `data_spec.json` and `element_mapping.json` and
   fails if any source-cell locator, duplicate element entry, or forward/reverse
   index differs. Check the text
   separately: every required
   string is on the page, every character drawn is covered by a family the file
   itself names, the renderer reported no replaced glyph, and the strings reach the
   PDF. Compare the SVG, the PNG and the PDF with each other so a replaced file
   cannot pass. A check that cannot run is `NOT_RUN`; a check whose evidence is too
   weak is `UNVERIFIED`. Neither counts as `PASS`.
9. **Report** `result.json` with exactly the contract fields, and keep the audit
   trail in `contract_audit.json`: where the contract was found, which fields
   were filled, which required field could not be, which keywords the interpreter
   does not support, what the status became, and whether every path named in the
   result exists on disk.

## The output contract

- If the case states a contract, the result contains exactly the declared fields
  — no `_contract` or `_reference_check` keys smuggled in.
- A required field that cannot be filled downgrades the status to
  `material_missing`; the result never claims success while a requirement is
  unmet. A required string field may not be satisfied by an empty string.
- An enum is honoured. The status the skill computed is matched against it by its
  own name first, then by a semantically equivalent alias (`ok`, `done`,
  `success`…) which is recorded as an alias. When no member describes the outcome
  truthfully, the field is left out and the audit records why.
- Arrays are validated element by element against `items`. An element that
  violates its own schema is not written back as if it satisfied it; it is dropped
  and listed under `dropped_items`.
- `additionalProperties: false` is enforced. `{"type": "object"}` with no declared
  properties constrains nothing, so its value is passed through and the pass is
  noted instead of emptying the container.

### Support boundary

The interpreter is written against the standard library, because no JSON Schema
implementation is available in the target container. It decides `type`,
`properties`, `required`, `items`, `enum` and `additionalProperties`, and reports
`strict: false` together with the list of keywords it found but could not decide
(`$ref`, `oneOf`, `anyOf`, `allOf`, `not`, `patternProperties`, `pattern`,
`format`, numeric and length bounds, `$defs`, `definitions`, `if`/`then`/`else`,
`dependencies`). Those keywords are never silently treated as satisfied. The
contract a case carries is interpreted here; it is not an official validator, and
the audit says so in `official_validation_note`.

## Commands

```bash
python scripts/scichart.py run      --spec spec.json --case /input/case.json --out /app/output
python scripts/scichart.py validate --dir /app/output
python scripts/scichart.py edit     --spec spec.json --ops ops.json --case /input/case.json --out /app/output
python scripts/scichart.py edit-svg --src figure.svg --ops ops.json --case /input/case.json --out /app/output
python scripts/scichart.py probe    --out /app/work
python scripts/scichart.py trace    --dir /app/output --element p1-bar-S1-C01
python scripts/scichart.py trace    --dir /app/output --record src1:r2:c2
python scripts/scichart.py selfcheck
```

`--case` and `--case-id` are optional on `run`, `edit` and `edit-svg`; without a
case the contract falls back to the skill's own field set and the audit records
`fallback_minimal`.

Exit codes: `0` complete or partial, `2` validation found a failure or an edit
was refused, `3` the run could not produce a trustworthy figure, `4` the active
backend cannot draw a requested mark. A `result.json` is written in every case,
including failures and unreadable input; when the status is not `complete`, a
`failure.json` next to it carries the reason, the limits and what was refused,
because a contract may declare only a few fields.

## Editing

`edit` re-renders the figure in a staging directory, applies the requested style,
annotation and data edits, validates the result and only then commits it.

- The original is kept in `before/`, the accepted edit in `after/`. Every path
  written into `result.json` points at the committed file, never at a staging
  directory.
- A refused edit (an unauthorised unit change, an unauthorised data update, a
  style path that would change the figure's meaning) leaves `before/` untouched
  and reports `partial` with the reason in `failure.json`.
- An edit that is applied but fails its own validation is rolled back, reports
  `validation_failed`, and keeps the report at
  `after_failed_validation_report.json`.
- `edit_report.json` records the changes, the records that changed value, the
  semantic snapshot comparison, the element geometry that moved, and the scope
  check that says no unrequested change was made.

`edit-svg` edits a figure that arrives as an SVG with no ChartSpec and no data
table. It changes only the named elements and verifies that every other element
is byte-for-byte unchanged. A source that carries a `<script>`, an event-handler
attribute, a `javascript:` URL, an XML entity or a reference to an external file
is refused, and the destination may not escape the output directory. A PNG and a
PDF preview are rendered from the edited SVG when a rasteriser is installed. With
no source data the values cannot be recomputed, and the result says so instead of
implying that the figure was checked scientifically.

## Status semantics

| status | meaning |
| --- | --- |
| `complete` | every requested artifact exists and no check failed |
| `partial` | artifacts exist, but a format is missing, a value was unusable, or a scientific check could not be verified |
| `material_missing` | a required input, a drawable mark or a required result field is absent |
| `invalid_input` | the case, the spec or the ops could not be read as given |
| `cannot_judge` | the input is too ambiguous to chart without guessing |
| `validation_failed` | the figure was produced and an independent check failed |
| `runtime_failure` | the run stopped; the reason is in `failure.json` |

Check statuses are `PASS` / `FAIL` / `NOT_RUN` / `UNVERIFIED`, each with the
evidence, the expected value, the measured value and the rule applied.

Checks are split into two kinds. A **core** check covers whether the deliverable
would be wrong if it shipped: source reading, binding, geometry, text integrity,
the presence and DPI of each export, and the existence of every referenced file. A
failure of a core check, and a failure of any check at all, prevents `complete`.
An **auxiliary** check covers evidence that may legitimately be unavailable in a
container (the cross-format ink comparison, the SVG re-render comparison, text
checks that need font metrics); when it cannot run it becomes a stated limit, and
`complete` is refused only if the missing evidence would hide something the reader
needs. `validation_report.json` lists every check; `contract_audit.json` lists the
core and the auxiliary findings separately.

## Guarantees

- A figure element can be resolved to the exact source file, sha256, sheet, row,
  column, raw cell text, parsed value and unit; a source record can be resolved
  back to every element it encodes. `provenance_trace.json` is that index and
  `scichart.py trace` queries it without re-rendering. The index is not an extra
  authority: `TRA-01` rebuilds it independently and refuses `complete` on a
  mismatch, so an edited trace cannot pass while disagreeing with the figure.
- No fabricated numbers: every value in the figure is read from a cell whose
  sha256 was recorded before rendering.
- No hidden unit change, no zero-filling, no reordering of categories, no
  position-based join.
- No silent text loss: the characters are measured against real font files before
  drawing, the warnings raised while drawing are captured, and a figure whose
  scientific text cannot be shown is never reported `complete`. An undrawable
  character is named by code point in `text_report.json`.
- No silent success: the validation report distinguishes pass, fail, not-run and
  unverified, and the status is derived from the report.
- Edits are classified and transactional. A style or annotation edit must leave
  the semantic snapshot identical; a data edit must change exactly the named
  record and nothing else; a failed validation rolls the edit back instead of
  leaving a half-edited directory.
- The candidate carries no experiment switches: ablation conditions are produced
  by mutating a copy, not by environment variables read by the shipping code.

## Degraded operation

If matplotlib cannot be imported, the built-in SVG backend draws `bar`,
`grouped_bar`, `stacked_bar`, `line`, `scatter` and `errorbar` inside the axes
frame, with unique ids and tick marks the validator can calibrate against. It
resolves its fonts through the same measurement path, using the platform font
directories when matplotlib's index is unavailable. The PNG and the PDF are
derived from that same SVG when a converter is available, so the three files
cannot disagree; without a converter the PDF is reported `NOT_RUN` rather than
replaced by a raster file pretending to be vector. A mark the degraded backend
cannot draw is reported as `material_missing` instead of being drawn as something
else. If no font metrics engine can run at all, coverage is reported as
unmeasured, the text checks are `UNVERIFIED`, and the run cannot claim `complete`.

## Files a run leaves behind

| file | content |
| --- | --- |
| `result.json` | exactly the contract fields |
| `failure.json` | reason, limits and refusals, written when the status is not `complete` |
| `contract_audit.json` | contract locator, kind, filled fields, unsupported keywords, status, reference check |
| `validation_report.json` | every check with its evidence and rule |
| `text_report.json` | required strings, code points, resolved stack, coverage, replaced glyphs |
| `data_spec.json` | records with source coordinates, values, units, status |
| `chart_spec.json` | the effective spec |
| `element_mapping.json` | element → record binding with coverage |
| `provenance_trace.json` | bidirectional index: element entry → source cell, record → element entries; duplicate element ids are preserved by `entry_index` |
| `source_manifest.json` | input files with sha256 |
| `run_log.json` | the steps of the run |
| `figure.svg` / `.png` / `.pdf` | the exports |

## Limits

See `LIMITATIONS.md`. The short version: axis calibration is only as good as the
drawn ticks (0.5 % of the axis span); box statistics use a stated convention
(type 7 quartiles, 1.5·IQR whiskers); the cross-format checks compare ink at a
fixed raster and cannot tell two figures that draw the same shapes apart;
character coverage is measured from the font files' own maps, so a font that
maps a character to an empty glyph cannot be detected that way; the contract
interpreter does not implement the keywords listed above; the official platform
score is not predicted by any local test.
