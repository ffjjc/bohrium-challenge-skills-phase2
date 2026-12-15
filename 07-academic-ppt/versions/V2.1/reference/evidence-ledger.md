# SciSlideGuard — reference: evidence ledger

The ledger is the only source of text the planner may put on a slide, and the only source of
numbers the validator will accept.

## Ingestion

`build(paths)` dispatches on file type: PDF, delimited table, row-oriented JSON, plain text or
Markdown, and images (hashed, registered, not parsed).

For PDFs, per page:

1. text blocks are read with bounding boxes and merged when a heading or paragraph was split
   by the layout (small vertical gap, same left edge, no terminal punctuation);
2. short narrow blocks in the top or bottom page margin that **repeat across pages** are
   treated as running headers/footers and dropped — repetition is required, so a document
   title in the top margin survives on page 1;
3. author/affiliation lines are recognised and dropped;
4. a line matching a figure/table/scheme caption pattern opens a caption record; following
   lines in the same block continue that caption;
5. remaining lines accumulate into one paragraph record, so a sentence interrupted by a line
   break is not split into two claims;
6. the section heading state is updated per page and stored on every record.

## Records

```json
{"evidence_id": "EV-0005", "kind": "caption", "page": 2,
 "locator": {"bbox": [64.0, 508.9, 518.6, 536.0], "label": "Figure 1", "section": "3. Results"},
 "quote": "Figure 1. Room-temperature ionic conductivity versus ...",
 "values": [{"raw": "1.05 S cm-1", "value": 1.05, "unit": "S/cm"}]}
```

Kinds: `text`, `caption`, `table_row`. `figure_labels` maps `Figure 1` to the caption record
ids so a result slide can be tied to its figure.

## Numbers and units

Units are matched longest-first, so `300 MPa` yields `MPa` and never `M`. Superscript-minus
notation is normalised before parsing: `S cm-1` becomes `S/cm`, `s-1` becomes `/s`. The same
function parses source text and finished slide text, so both sides cannot disagree about what
a number is. Chemical formulae (`Li7La3Zr2O12`) contribute spurious integers; they are
harmless because slide text never contains them, and the validator compares against the same
parse.

## Limits

At most 400 records, quotes at most 320 characters, at most 60 PDF pages unless configured
otherwise. Truncation is recorded in the ledger summary rather than applied silently.
