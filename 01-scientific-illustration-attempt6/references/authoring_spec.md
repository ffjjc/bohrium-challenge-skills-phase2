# Authoring guide

The spec is the only thing the agent writes by hand. Everything else — geometry,
colours, legend, exports, validation — is derived from it.

## 1. Working from the digest

`intake` writes `digest.json`:

```json
{"evidence": [
  {"id": "EVD-0002", "material_id": "M1", "kind": "sentence",
   "locator": {"page": 3, "line_start": 41, "sentence": 2},
   "quote": "Ligand-bound EGFR autophosphorylates and activates RAS through GRB2 and SOS."}
]}
```

Rules:

- Cite only ids that exist in the digest. Typing `EVD-0009` when the digest stops at
  eight produces IR006 (P0) and the build is `partial` until you fix it.
- One claim may cite several ids; the validator re-checks each quote against the
  cached material text.
- For CSV sources, evidence ids point at a cell or row: the locator carries the column
  name and the row number, so a plotted number can be traced to the cell it came from.

## 2. Mechanism figures

```json
"entities": [
  {"id": "egfr", "label": "EGFR", "category": "receptor", "group": "membrane", "evidence": ["EVD-0001"]},
  {"id": "ras",  "label": "RAS",  "category": "protein",  "group": "cytoplasm", "evidence": ["EVD-0002"]}
],
"relations": [
  {"source": "egfr", "target": "ras", "type": "activation", "label": "via GRB2/SOS", "evidence": ["EVD-0002"]}
]
```

Checklist before building:

1. Does every relation correspond to a sentence, not to your memory of the pathway?
2. Is the direction right? "A activates B" is A→B, even when the sentence names B first, and
   "B was activated by A" is still A→B. A reversed reading is SE004; the validator reports it but
   cannot choose the direction for you.
3. Is the polarity right? "reduces its activity" is inhibition, not activation (SE001/SE002);
   "does not activate" is not activation either.
4. Is the type right? "A binds B" is `binding`, not activation (SE003); a sentence that mentions
   both proteins without a predicate relating them supports nothing (SE005).
5. Are intermediaries that the material mentions but does not connect (like GRB2) drawn as
   entities without relations, or folded into an edge label (`via GRB2/SOS`)? Both are honest;
   inventing the two missing arrows is not.

## 3. Workflows

Use `category: "step"` for actions, `"measurement"` for instruments and readouts, and
`type: "sequence"` for order. Parallel branches are simply two relations from the same
parent; the ranking places them on the same layer.

Groups of type `stage` box a contiguous run of steps. If a stage's steps end up on
different rows, the group becomes a label chip and the layout warning says so.

## 4. Charts

```json
"data": [{
  "id": "D1", "path": "measurements.csv", "chart": "bar",
  "category_column": "Treatment",
  "value_columns": ["Viability (%)", "Apoptosis (%)"],
  "y_label": "Percentage of cells (%)"
}]
```

- The path is relative to the input directory. An absolute path is accepted but not portable.
- `value_columns` must match the header exactly, including units in parentheses. A missing
  column is IR030 (P0) — the build stops rather than plotting something else.
- Units are taken from the header (`"Viability (%)"` → unit `%`) unless overridden in `units`.
- The legend is derived from the series; do not also declare legend text.

## 5. Groups and panels

- A group draws attention to a compartment or stage; it is not a container that owns
  geometry. Members keep their own positions.
- A panel is a separate canvas region with its own sub-layout. Panels only make sense when
  every relation stays inside one panel; a cross-panel relation triggers IR034 and the
  panels are merged so the connection is not lost.

## 6. Uncertainties

Write one entry for every claim the material does not settle:

```json
{"statement": "One source reports activation, another repression; the figure shows activation with a conflict mark.",
 "kind": "conflict", "affects": ["R2"], "evidence": ["EVD-0002", "EVD-0004"]}
```

Kinds: `conflict`, `missing_source`, `inference`, `layout`, `font`, `data`, `other`.
The build adds some automatically (unsupported entities, layout scaling, merged panels);
those appear in `result.json.uncertainties` with generated ids.

## 7. Common authoring mistakes

| Symptom | Cause | Fix |
|---|---|---|
| IR004 on an entity | no evidence captured | cite the sentence, or mark `confidence: "unsupported"` |
| IR006 quote mismatch | you typed a paraphrase as a quote | use the id only, never a hand-typed quote |
| IR007 number unsupported | label states a value the evidence lacks | cite the sentence that contains it, or drop the number |
| SV006 relation missing | endpoint typo or filtered as self-loop | check ids; a self-loop is reported as IR003 |
| SV008 text overflow | label longer than the box at minimum size | shorten it, or raise `columns` so the box grows |
| wide empty band | graph has one long chain | set `layout.columns` to 3–4 to wrap into rows |
| CJK missing glyphs | no CJK font resolvable | install one, or translate labels to the language of the source |

## 8. Rebuilding after an edit

`edit` writes a new `ir.json` and `scene.json`. Feed that IR into the next edit
(`--ir /app/output/ir.json`) so pins come from the last accepted geometry, not from the
original build.
