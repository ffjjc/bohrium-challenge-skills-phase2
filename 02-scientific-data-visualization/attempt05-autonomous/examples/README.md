# Minimal example

Two files, one command, and the run produces a figure plus its evidence.

```bash
python ../scripts/scichart.py run \
  --spec minimal_example.json \
  --out ./out \
  --work ./work
```

Expected output in `./out`:

| file | content |
| --- | --- |
| `figure.svg` | editable vector figure, real `<text>`, element ids |
| `figure.png` | raster preview at the requested dpi |
| `figure.pdf` | vector pdf with embedded fonts |
| `chart_spec.json` | the spec that was actually rendered |
| `data_spec.json` | every record with file, sha256, row, column, raw text, value, unit |
| `source_manifest.json` | sources, units, transforms, anomalies |
| `element_mapping.json` | element id to record id, both directions, with coverage |
| `validation_report.json` | per-check status, expected, actual, rule, reason |
| `text_report.json` | required strings, code points, resolved font stack, glyph coverage |
| `result.json` | output contract fields, artifact paths, uncertainties, limits |
| `run_log.json` | step-by-step log with timings |

The figure is 85 mm wide, so the four bars carry the values 2.0, 4.0, 3.0 and 3.5
in source order, each with its sd arm, and every one of them is addressable as
`p1-bar-S1-C01` … `p1-bar-S1-C04`.

## What to look at first

1. `validation_report.json` — the `counts` block, then any check whose status is
   not `PASS`.
2. `element_mapping.json` — `coverage.ratio`, and `unmapped` if it is not 1.0.
3. `contract_audit.json` — `mode`: `field_list` / `field_map` /
   `json_schema` / `field_schema` when the case carried an `output_contract`,
   `fallback_minimal` otherwise, plus `strict` and any undecided keywords.
4. `text_report.json` — the font stack that was chosen and whether every character
   of every drawn string is covered by it.

## Editing the same figure

```bash
cd ../examples
python ../scripts/scichart.py edit --spec minimal_example.json --ops ops.json --out ./edit
```

with `ops.json`:

```json
{"annotation": [{"panel": "p1", "field": "title", "value": "Revised title"}],
 "style": [{"path": "style.font_size", "value": 11}]}
```

`edit_report.json` then shows the semantic snapshot (identical), the geometry
diff (nothing moved) and the SVG elements that actually changed. Add
`--case /input/case.json` to make the edit answer the case's own contract.

## Editing a figure with no data behind it

```bash
python ../scripts/scichart.py edit-svg --src figure.svg --ops svg_ops.json --out ./edit_svg
```

with `svg_ops.json`:

```json
{"ops": [{"op": "set_text", "id": "caption", "value": "Revised title"},
         {"op": "set_style", "id": "bar-2", "prop": "fill", "value": "#808080"}]}
```

Elements are addressed by their `id`. The report counts the elements before and
after, lists the changed ones and proves that every other element is unchanged. No
value can be recomputed without a source table, and `result.json` states that.
