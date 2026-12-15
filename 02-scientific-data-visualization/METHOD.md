# Method

## 1. Provenance model

A figure is only as trustworthy as its weakest number, so the data model records
the origin of every value before anything is drawn.

```
record = {record_id, source_id, file, sha256, sheet, row, column,
          raw, value, value_original?, unit, status, uncertainty?, series_id,
          edit?}
record_id = "<source_id>:r<excel_row>:c<column_index>"
```

`status` is one of `parsed`, `scientific`, `missing`, `nonnumeric`, `edited`. A
non-numeric cell is never coerced to zero; it is kept with its status and reported
as an anomaly. Duplicate category labels are kept as separate rows: the primary
table is resolved by row index, so two rows labelled `A` stay two data points.
A unit conversion requires `{factor, authorized: true, reason}` and produces a
transform record with its formula; without authorisation the run stops.

`status`, `n` and `n_records` are three different numbers and are reported
separately: `n` counts real measurements, `n_records` counts rows read from the
file, and the validator compares both with the number of elements drawn.

## 2. Joining several files

```
data.sources = [{path, source_id, sheet}]
data.join    = {key_column}
```

Rows of a secondary table are matched to the primary table by the key value. The
default key is the category column, never the row position. A key that appears in
one file only, a duplicated key within one file, and a missing key column all stop
the run with the offending values listed in the error. `data_spec.join_log`
records the method (`explicit_key`), the key column, the matched count and the
unmatched values, so a silent positional join is impossible.

## 3. Element identity

Every data-bearing artist gets a `gid` before saving, so matplotlib writes
`<g id="...">` into the SVG. The scheme is positional and stable across runs:

| mark | pattern | example |
| --- | --- | --- |
| bar / grouped / stacked | `p<panel>-bar-<series>-C<category>` | `p1-bar-S1-C03` |
| stacked segment | `p<panel>-stack-<series>-C<category>` | `p1-stack-S2-C01` |
| line / scatter marker | `p<panel>-line|scatter-<series>-P<point>` | `p1-line-S1-P04` |
| series path | `p<panel>-line-<series>` | `p1-line-S1` |
| error arm | `p<panel>-err-<series>-E<point>` | `p1-err-S1-E02` |
| error caps | `...-E02-capL`, `...-E02-capU` | |
| heat cell | `p<panel>-heat-matrix-R<row>C<col>` | `p1-heat-matrix-R01C02` |
| colour scale | `p<panel>-colorbar` | |
| box body / median / whisker | `p<panel>-box-matrix-BOX|MED|WLO|WHI<n>` | `p1-box-matrix-MED02` |
| flier | `p<panel>-box-matrix-FL<group><k>` | `p1-box-matrix-FL0201` |
| pie wedge | `p<panel>-pie-<series>-W<n>` | `p1-pie-S1-W01` |
| legend | `p<panel>-legend` | |

Marker and error arm never share an id, which matters for the `errorbar` mark
where both are drawn at the same point.

## 4. Independent validation

The validator is a second implementation of the same question, not a re-run of
the renderer.

1. **Sources (`SRC-*`).** Re-read every source file, re-hash it, and compare each
   recorded value with the value found at its recorded row and column. When a
   transform was declared, recompute `raw × factor` for the centre **and** for
   every error quantity and compare with the drawn value.
2. **Semantics (`SEM-*`).** Category order against first appearance; units per
   panel against the series drawn on that panel; the declared error kind against
   the magnitudes actually drawn (SD, SEM, 95 % CI, range, asymmetric bounds);
   the statement in the figure that names the uncertainty; `n` against the plotted
   point count; log domain; the drawn text of every panel (title, axis labels,
   tick labels) against the spec.
3. **Geometry (`GEO-*`, `AXIS-*`).** Recover the mapping from the drawn ticks —
   `pixel = a·value + b` fitted on the `ytick_*` / `xtick_*` groups — and require
   a residual below 2 % of the axis span. Ticks outside the plotted range, or a
   tick set that is not monotone, fails the axis check. Then invert each element:

   | element | measured | compared with |
   | --- | --- | --- |
   | bar | `to_data(top)` and `to_data(bottom)`, sign kept | value, and 0 for the zero line |
   | stacked segment | `to_data(top) − to_data(bottom)` | segment value |
   | marker | `to_data(y)` of the `<use>` position; `to_data(x)` for numeric x | value, x |
   | series path | every vertex, subpath by subpath | the data points, and the points that are absent |
   | error arm | the vertical extent of the drawn arm | `lo`, `hi` |
   | heat cell | centre → nearest tick label, and fill colour | row/column label, value |
   | colour scale | the strip extent and its tick labels | data range and unit |
   | box | box edges, median line, whisker far end | `q1`, `q3`, median, `whis_lo/hi` |
   | flier | marker position | the cell whose value is the outlier |
   | pie sector | the sweep angle of each wedge | `value/Σvalue` |

4. **Text (`TXT-*`).** The strings the figure must draw are collected from the
   spec and the data — titles, axis labels, categories, series and legend names,
   panel ids, colour-scale labels, annotations — and required to appear on the page
   (`TXT-01`). Every character actually drawn is then measured against the font
   files named by the SVG itself (`TXT-02`), against the families resolved before
   rendering (`TXT-04`), and against the glyph warnings captured while drawing
   (`TXT-03`); the drawn strings must also reach the PDF text layer (`TXT-05`). A
   string that is not on the page, a character no named family can draw, or a
   glyph the renderer replaced is a finding, not a warning printed and lost.
5. **Exports.** SVG must contain real `<text>`, no `<image>`, and element ids;
   PNG must be non-blank with the declared dpi; PDF must open, render to a
   non-blank page, embed font programs and keep extractable text.
6. **Cross-format consistency.** The PNG is rendered again from the PDF at the
   same size, converted to ink, and compared with the PNG after both are mapped
   into a common frame by their ink bounding box (uniform scale only, no
   anisotropy). Overlap ≥ 0.70 passes, ≤ 0.55 fails, in between is `UNVERIFIED`.
   The SVG is likewise rasterised again and compared with the delivered PNG. The
   SVG's text is required to be a subset of the PDF's extractable text.

Tolerance is 0.5 % of the axis span, chosen because the tick fit itself is exact
for a linear axis and the comparison is against a rounded tick set otherwise.

## 5. Edit taxonomy and transactions

| class | mechanism | required evidence |
| --- | --- | --- |
| style | re-render with a changed style block | semantic snapshot identical, geometry unchanged |
| annotation | change a label/title string | semantic snapshot identical; a unit change needs `authorized` + `source` + `factor` |
| data | re-render with one record changed | exactly one record differs, all other elements unmoved |
| foreign svg | DOM edit of an existing file | fingerprint of every untouched element identical |

An edit is staged, not applied in place. The pre-edit tree is copied to
`before/`, the post-edit tree is built in `after/`, the post-edit tree is
validated, and only then is it committed to the output directory. A validation
`FAIL`, a scope violation (an element that moved because of a text edit, a second
record that changed because of a data edit) or an out-of-tree path rolls the edit
back and writes `status: validation_failed` with the reason. `edit_report.json`
carries the semantic diff, the geometry diff (which element ids moved), and for
foreign files the count of elements before/after and the list of changed ones.

Every path written into `result.json` is remapped after the commit, so the caller
receives the committed file rather than a staging path. When the status is not
`complete`, `failure.json` next to the result carries the reason, because a
field-list contract may declare no place for it.

`edit-svg` covers the case where a figure arrives as an SVG with no spec and no
table. It validates the requested change, refuses a source that carries a script,
an event handler, a `javascript:` URL, an XML entity or an external reference,
confines the destination to the output directory, and reports which elements
changed, which stayed byte-identical and which were lost. Previews are rendered
from the edited SVG when a rasteriser is installed; the absence of source data is
stated as a limitation rather than glossed over.

## 6. Output contract handling

The contract is searched for at any depth, under any key whose name mentions
contract, schema, output, response or expectation, and recognised as one of four
shapes: a list of field names, a flat field→type map, a schema with `properties`,
or a root schema with `type`. Mixed maps (`{"case_id": "string", "sources":
{"type": "array", "items": …}}`) are read as one object schema, and a single
wrapper key holding a schema (`{"result": {"properties": …}}`) is descended into
instead of being treated as a required field. `input`, `files`, `data` and
`provenance` subtrees are not searched, so a data description inside the case is
never mistaken for the contract.

The result is then **built recursively from the schema**: object → object,
array → array with its items checked one by one, `string` → the payload value or
`null`, `enum` → the member that describes the outcome truthfully, matched by its
own name first and by a recorded alias second. A lookup is tried by exact name, by
alias, and then by a nested search of the payload. A wrong type is an issue and the
field is omitted, never passed through; an array element that violates its schema
is dropped and listed. Nothing the schema does not declare enters the result, and
no `_contract` / `_reference_check` key is added. A required field that stays empty
— absent, `null`, or an empty string — downgrades the status to `material_missing`.

Keywords the interpreter does not decide (`$ref`, `oneOf`, combinations, patterns,
formats, bounds, `$defs`, conditionals) are listed with their consequence and the
audit sets `strict: false`. The result is never described as strictly validated.

The audit trail lives beside the result in `contract_audit.json`: the mode, the
locator, the field map, the filled and unfilled fields, the undecided keywords, the
reference check over every path in the result, and the status transition. The
result stays exactly as the contract asked for.

## 7. Text coverage and font choice

The strings are collected before rendering from two sources: the spec (titles, axis
labels, legend titles, colour-scale labels, annotations, panel ids) and the data
spec (categories, series labels for panels that draw a legend). Their code points
are measured against a family index built from the font files on the host —
matplotlib's font manager when it imports, otherwise the platform font directories
read through Pillow — and a greedy cover chooses the shortest stack that covers
them, with a Latin face placed late for `µ`, `−`, `²` and `Å`. Fonts whose maps
claim every block of Unicode (`Last Resort High-Efficiency`) are excluded, because
they would make an undrawable character look drawable.

The stack is then set as `font.family`, and the drawing is wrapped so that
`tight_layout`, `canvas.draw` and every `savefig` are observed; matplotlib's
"missing from font(s)" warnings are parsed back into code points. `text_report.json`
records the required strings, the code points, the resolved stack, the measured
coverage, the code points uncovered before rendering and any replaced glyph. The
SVG records the resolved families, never the value `auto`.

## 8. Determinism

`svg.hashsalt` is fixed, so two runs of the same input produce the same element
ids and the same geometry. Timestamps come from the wall clock at run time; no
timestamp is written that was not observed.
