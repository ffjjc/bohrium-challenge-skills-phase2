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

Target resolution tries the hinted slide number literally, then the same number offset by one
(it is common for decks to number content slides from 1 while the file starts with a cover),
then one before. The chosen interpretation is written into the plan as
`slide_hint_offset` with a note, so a reviewer can see the assumption.

## Applying an edit

Every operation is written to a copy, then verified by reading the object back:

- text: the resulting text must differ from the previous text and must contain the replacement;
  otherwise the operation is `no_change` or `failed`, never `done`;
- image: the picture is pointed at a part holding the new bytes, and the part's bytes are
  hashed and compared with the replacement file.

A picture whose media part is shared with another slide gets its own part, so the other slide
keeps the original image. The operation records `shared_refcount_before`, both part names and
both image hashes. This is what makes "replace one figure without touching the other slide
that uses the same image" verifiable rather than hopeful.

## Scope report

`pptx_diff.report` compares the object index before and after and classifies each difference:

- `authorised_changes` — the object the plan targeted, with the fields that changed;
- `unauthorised_changes` — anything else, including added or removed objects;
- `master_or_theme_changes` — design identity changes;
- `target_completed` — whether the authorised object actually changed.

The comparison is semantic: re-serialised XML and different ZIP compression are not changes,
whereas a changed image hash, text hash or geometry is. An edit run reports `failed` unless
the target changed and nothing unauthorised did.

## Rollback

Each stage stores a snapshot with a hash. If an operation fails, the working copy is restored
from the last good snapshot and the rollback is recorded in the change log.
