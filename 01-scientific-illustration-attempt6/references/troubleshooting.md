# Troubleshooting

## Rendering

**PNG is missing, status `partial`, reason "PNG export failed".**
Run `python scripts/pipeline.py doctor`. The PNG chain is cairosvg → headless
Chrome/Edge → Pillow. On a machine with none of them, run
`pip install cairosvg` or install Chrome. The SVG is still valid and the PDF still
renders; the status stays `partial` because the requested format is absent.

**Chrome writes nothing and the log says "browser rejected: None".**
Chrome cannot open a path containing non-ASCII characters. The renderer already stages
the SVG in an ASCII temp folder; if it still fails, TEMP itself is on a non-ASCII path.
Set `TEMP` to a short ASCII-only directory and retry, or use Pillow.

**PDF text does not extract.**
The internal writer embeds a subset with a ToUnicode CMap, so `pdftotext` should return
every label. Zero characters means the PDF came from the browser fallback with the font
outline flattened; re-run with the internal writer available (`--formats svg,pdf`).

**Fonts are boxes or blank.**
CJK labels need a CJK font. `doctor` prints the resolved file. Without one, validation
raises SV014 and the status is `partial`.

## Layout

**Text is tiny (scale < 0.8).**
The graph is too wide for the requested width. Raise `layout.columns` (3–4 usually
suffices), shorten labels, or split into two figures. Between 94 % and 100 % the engine
widens the canvas slightly instead of shrinking glyphs.

**A long connector runs back across the figure.**
That is the row-wrap return edge. Add a column or reduce the number of entities so the
chain fits on one row.

**A group shows as a dashed chip, not a box.**
Its members are scattered across rows, so a box would falsely enclose other elements
(SV013). Either regroup the entities or accept the chip; the warning names the group.

**Panel titles disappeared.**
A relation crossed the panel boundary, so panels were merged (IR034) to keep the
connection. Move the relation inside a panel or keep a single canvas.

## Evidence

**IR006 "quote not found verbatim".**
You put text in `evidence` that is not an id, or the material changed after intake.
Delete and re-run `intake`; cite `EVD-####` only.

**IR007 "number not supported".**
A label states a value the cited sentence does not contain. Cite the sentence that has
the number, or remove the number from the label.

**SE001/SE002 polarity warnings.**
The relation type contradicts the cue words in the cited sentence. Re-read the sentence
and change the type — the checker is right far more often than the first draft is.

## Editing

**"target not found", with a list of available ids.**
The target is an id, not a label. Use `ent-<slug>` or the entity id; the error lists what
exists.

**An edit moved everything.**
DOM edits never move unrelated elements. IR edits preserve pinned positions; if a pin
would cause an overlap the whole layout is recomputed. Check `edit_log.json` for the
`warnings` array, and prefer smaller `dx/dy` values.

**The diff reports unexpected changes.**
Something outside the declared scope changed. The element ids are listed; inspect them
before accepting the output. A non-empty list is a defect, not a warning.

## Determinism

Two builds of the same spec produce byte-identical SVG. If they differ, an input file
changed (check `digest.json` hashes) or the browser changed its rasteriser (PNG only;
compare SVG hashes for a layout comparison).
