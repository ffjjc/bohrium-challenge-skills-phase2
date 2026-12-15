# SciSlideGuard — reference: validation and repair

## Structure

OPC and OOXML are read directly: the ZIP must open, every slide part must be declared in
`[Content_Types].xml`, every internal relationship must resolve, and the library must agree
with the part count. A deck that is only pictures with no editable text is rejected, which
rules out the shortcut of exporting images and calling them slides.

## Science

Every number in every text object and in the notes is re-parsed. A number is accepted when a
ledger value matches it within `max_numeric_deviation_relative`, after applying the unit
conversions in the configuration (`min` to `s`, `MPa` to `Pa`, `%` to fraction, ...). Years in
a range such as `2015` are not treated as measurements, and a bare integer immediately
following "Figure" or "Table" is read as a label. Numbers already present in a supplied deck
are accepted as sourced by that deck.

Reported as P0: a number with no source. Reported as P1: a content slide with no evidence id,
because a reader cannot then trace the claim. A slide that cites an evidence id absent from
the ledger is P0.

## Visual

Rendering happens in a child process so a dead COM server cannot poison a later round. The
renderer is asked for the PDF, for one PNG per slide, and for the text-bound box of every
text run. With that:

- overflow: rendered bound box exceeds the shape box by more than `text_overflow_tolerance`
  (2 %), or page width/height for out-of-page;
- occlusion: two text shapes with more than `occlusion_overlap_ratio` (60 %) box overlap;
- aspect distortion: a picture whose placement ratio differs from its pixel ratio by more than
  `aspect_distortion_tolerance` (2 %);
- font substitution: a theme or run font that does not appear in the PDF font inventory, after
  accounting for subset prefixes.

If no renderer produced a PDF, the visual verdict is `BLOCKED`. It is never `PASS`, and the run
cannot report `success` on a `BLOCKED` visual check.

## Repair

When validation finds visual defects, one bounded round tries to fix them: the offending text
is reduced in steps, re-rendered and re-validated, and the before/after pairs are kept. At most
`max_repair_rounds` (2) rounds run, and the loop stops earlier when the time budget is close.
If defects survive, they are reported at their severity; the deck is not shipped as clean.

## Severity and status

- P0 — the artifact is wrong or unverifiable: broken package, unsourced number, overflow,
  unauthorised edit, failed target.
- P1 — the artifact is defensible but a reviewer should know: no renderer, un-cited content
  slide, unfillable declared field.

`success` requires no P0, a `PASS` visual check, full number support and, for edits, a
completed target with no unauthorised change. `partial` covers a `BLOCKED` visual check or an
unconformant contract. `failed` covers any P0 or a failed edit.
