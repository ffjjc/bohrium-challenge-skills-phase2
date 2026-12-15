# SciSlideGuard — reference: editing and scope

## Planning an edit

`plan_edit` reads the instruction and looks for a replacement that is actually stated:

- `replace "A" with "B"`, `replace "A" by "B"`, `"A" 改为 "B"`, `"A" -> "B"`, or two quoted
  strings in sequence;
- otherwise, if the instruction mentions a figure/image and the case supplies a replacement
  image, the operation is an image replacement;
- otherwise no operation is planned. A descriptive instruction such as "replace one figure on
  one slide without touching the other slide that uses the same image" is a task statement,
  not a replacement, and rewriting text from it would corrupt the deck.

Target resolution is strict: physical page numbers by default (`Slide N`, `Page N`, `第N页`),
body numbering only when the instruction says `content slide N` or `正文第 N 页`; there is no
cover offset, no neighbouring-page fallback and no first-candidate fallback. If the hint is out
of range or the fragment/picture is absent or matches more than one object, zero operations
are planned and the reason is recorded in `ambiguities`.

An instruction may contain several clauses split on `;`, `；`, `。`, newline, or `and` before a
new page/edit verb (or a comma before a new edit verb/page reference). Each clause is resolved
independently on its own page; all clauses must resolve cleanly. If any clause is ambiguous,
missing, or two clauses write different values to the same object, the entire edit is refused
with zero operations and clause-level reasons. A clause that names a page and gives speaker-note
text (`set speaker notes to "..."`, `备注改为 "..."`) becomes a `set_notes` operation for that
slide; a notes edit without a page is refused. Mixed clauses (e.g. one text replacement and one
notes update) are executed as one transaction and diffed against the union of their
authorisations.

## Applying an edit

Every operation is written to a copy, then verified by reading the object back:

- text: the resulting text must differ from the previous text and must contain the replacement;
  otherwise the operation is `no_change` or `failed`, never `done`. `replace_text` edits runs in
  place and leaves inline OMML untouched; `set_text` removes any OMML equations on the object
  before writing plain text (recorded as `equations_removed`), so stale math cannot survive a
  text rewrite;
- image: the picture is pointed at a part holding the new bytes, and the part's bytes are
  hashed and compared with the replacement file;
- notes: the notes text frame of the named slide is replaced and read back.

A picture whose media part is shared with another slide gets its own part, so the other slide
keeps the original image. The operation records `shared_refcount_before`, both part names and
both image hashes. This is what makes "replace one figure without touching the other slide
that uses the same image" verifiable rather than hopeful.

## Scope report

`pptx_diff.report` compares the object index before and after and classifies each difference:

- `authorised_changes` — the object the plan targeted, with the fields that changed; notes are
  authorised only for slides named by a `set_notes` operation;
- `unauthorised_changes` — anything else, including added or removed objects, a changed notes
  slide without authorisation, and any structural change;
- `part_changes` / `master_or_theme_changes` — structural parts (`ppt/presentation.xml`,
  `ppt/slideMasters/*`, `ppt/slideLayouts/*`, `ppt/theme/*`, `ppt/notesMasters/*`) compared by
  canonical-XML SHA-256; any change is classified as an unauthorised `structural_change`;
- `target_completed` — whether the authorised object (or notes) actually changed.

The comparison is semantic: re-serialised XML and different ZIP compression are not changes,
whereas a changed image hash, text hash, equation hash, geometry or structural part is. An edit
run reports `failed` unless the target changed and nothing unauthorised did.

## Rollback

Each stage stores a snapshot with a hash. If an operation fails, the working copy is restored
from the last good snapshot and the rollback is recorded in the change log.
