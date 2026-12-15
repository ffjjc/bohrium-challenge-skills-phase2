# Evidence and validation

## 1. What counts as evidence

Every piece of supplied material is indexed at intake:

| Source | Granularity | Locator fields |
|---|---|---|
| PDF | sentence within a page (and page image hash) | `page`, `line_start`, `line_end`, `sentence` |
| CSV | header cell, data cell, and row | `column`, `row`, `sentence` |
| Markdown / text | sentence within a line block | `line_start`, `line_end`, `sentence` |
| SVG | text element | `element_id`, `sentence` |
| Bitmap | one record, no text | `size`, `sha256` |

Ids are assigned once, in reading order, and never renumbered within a run. A quote is
stored verbatim so it can be re-checked later; a quote that no longer appears in the
material is `quote_mismatch`, not a warning to ignore.

Verification states: `ok`, `missing` (id not in the digest), `quote_mismatch`,
`unverifiable` (the source could not be re-read, e.g. a bitmap), `empty`.

## 2. Validation layers

1. **Semantic model** (`IR*`) — ids, endpoints, evidence resolution, numeric support,
   confidence coherence, dataset agreement, panel/group consistency.
2. **Drawing** (`SV*`) — XML validity, unique ids, provenance attributes, canvas bounds,
   text overflow, node overlap, edge–node collisions, marker presence, legend agreement,
   false containment, font coverage.
3. **Wording** (`SE*`) — cue words that contradict the asserted direction or polarity.
4. **Exports** (`EX*`) — file exists, non-zero, re-reads as the declared type, PDF text
   extracts, PNG has the expected pixel size and DPI.

## 3. Full code list

| Code | Severity | Check | Typical fix |
|---|---|---|---|
| IR001 | P0 | duplicate entity/relation id | rename one |
| IR002 | P0 | relation endpoint not found | correct the id |
| IR003 | P1 | self-loop or duplicate edge | remove or retarget |
| IR004 | P1 | element has no evidence | cite, or mark unsupported |
| IR005 | P0 | evidence id not in the digest | use a real id |
| IR006 | P0 | quote no longer matches the material | cite by id, do not retype text |
| IR007 | P0 | number/unit in the IR not present in the cited evidence | cite the sentence with the number |
| IR008 | P1 | confidence contradicts evidence (e.g. `supported` with empty evidence) | align them |
| IR011 | P1 | unknown category or relation type | use the documented vocabulary |
| IR030 | P0 | dataset missing, unreadable, or requested column absent | fix the path or the column name |
| IR031 | P1 | unit mismatch between header and spec | align the unit |
| IR032 | P2 | duplicate categories in the table | merge or rename rows |
| IR033 | P1 | missing values in the table | report, or complete the data |
| IR034 | P1 | relations cross panel boundaries | merge panels or move the relation |
| SV002 | P0 | duplicate ids in the SVG | rename the group |
| SV003 | P1 | element lacks `data-entity-id` / `data-relation-id` | emitted by the writer |
| SV004 | P1 | text not stored as `<text>`/`<tspan>` | not editable otherwise |
| SV006 | P0 | relation in the model absent from the drawing | check endpoints |
| SV007 | P1 | element outside the canvas | reduce spacing or size |
| SV008 | P1 | label wider than its shape | shorten label |
| SV009 | P1 | two nodes overlap | increase spacing |
| SV010 | P1 | edge crosses an unrelated node | routing retry |
| SV011 | P1 | relation lost its semantic marker | check the type |
| SV012 | P1 | legend and drawing disagree | regenerate the legend |
| SV013 | P1 | compartment encloses a non-member | use a label chip |
| SV014 | P1 | CJK text without a CJK font | install a font |
| SV015 | P1 | legend symbol detached from its label row | regenerate the legend |
| SV016 | P2 | a length unit or viewport could not be resolved as declared | give the SVG a concrete width/height |
| SV017 | P0/P1 | active content or external references: the file stayed out of the browser | remove the script/reference, or accept the rebuild |
| SV018 | P1 | an edge label plate overlaps a node or another label | shorten the label or move it |
| SV019 | P1 | a chart label overlaps another category label or an error bar | shorten or wrap the label |
| CH001 | P1 | a plotted element does not sit at its data value | check the axis mapping |
| SE001 | P0 | typed activation but the sentence inhibits or negates it | fix the type |
| SE002 | P0 | typed inhibition but the sentence activates it | fix the type |
| SE003 | P0 | relation type differs from the sentence (binding drawn as activation) | fix the type |
| SE004 | P0 | direction reversed against an explicit passive construction | swap source and target |
| SE005 | P0/P2 | no predicate supports the relation; co-mention only | add a source sentence or drop the relation |
| SE006 | P1 | the cited sentences disagree with each other | resolve the conflict in the figure |
| SE007 | P2 | evidence is conditional or hedged | draw it as uncertain |
| SE008 | P0/P1 | the predicate belongs to another entity pair | find the sentence for this pair |
| EX001 | P0 | requested export missing | check the backend log |
| EX002 | P1 | export fails inspection (size, DPI, text) | re-render |
| EX003 | P1 | backend fallback used, or a raster export is nearly blank | report which one |
| EX004 | P1 | the edited SVG uses features the fallback rebuild cannot reproduce | keep a real SVG engine available |

`SE001`-`SE005` fall back to P1 when the relation itself is drawn as `conflict`, `uncertain` or
`unsupported`, because the figure then does not assert it as settled.

## 4. What validation does not do

- It does not decide whether a claim is true, novel, or well supported by the field.
  It checks that the drawing agrees with the supplied text and that the text was quoted
  faithfully.
- It does not detect a plausible-but-wrong relation whose wording happens to match the
  cue words. SE001/SE002 catch contradictions, not subtle misreadings.
- It does not judge aesthetics beyond measurable collisions, overflow and containment.
- It reads sentence-level predicates. A relation that only appears as a table row, a figure
  legend or in a language without a detected verb frame is reported as unverifiable.

A clean report therefore means "internally consistent and traceable", and the reviewer
still has to read the figure.

## 5. Reading a report

```json
{"ok": false,
 "counts": {"P0": 1, "P1": 2, "P2": 0},
 "findings": [{"code": "IR006", "severity": "P0", "message": "...", "refs": ["erk", "EVD-0009"]}]}
```

`ok` is true only when P0 is zero. `metrics` carries the numbers behind the verdict:
evidence resolution rate, editable-text ratio, overlap and overflow counts, export
inspection results, canvas size and layout warnings. `scope_note` restates the limits
above so a reader of the JSON cannot mistake it for a scientific review.

## 6. Ablations for comparison

- `--ablate evidence` strips ids and confidence from the spec before building: the
  resulting figure has no provenance attributes and the evidence metrics are null.
- `--ablate layout` keeps the drawing but disables the geometry checks: overlaps and
  overflows are no longer reported.
- `--no-repair` disables the layout retry.
- `--no-pins` (edit) re-lays out every element instead of preserving positions.

These exist so the contribution of each module can be measured, not to produce a
"better-looking" report.
