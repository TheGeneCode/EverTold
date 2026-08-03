"""Where the matches are, as offsets. Never as markup."""

from dataclasses import dataclass

#: How much text either side of the first match a snippet carries.
SNIPPET_RADIUS = 90

#: The character a trimmed snippet ends or begins with. A real ellipsis, not three dots:
#: a screen reader says "ellipsis" once instead of "dot dot dot".
ELLIPSIS = "…"


@dataclass(frozen=True)
class Snippet:
    """A piece of text plus where inside it the search terms fall.

    Offsets, not `<b>` tags, on purpose. The client renders a body a family member typed;
    handing it HTML would mean rendering that body through Svelte's `{@html}`, which is an
    injection hole in exactly the field with the least validation in the product. Offsets
    render as ordinary text nodes with `<mark>` around slices.

    `marks` are half-open `(start, end)` pairs into `text`, sorted, non-overlapping.
    """

    text: str
    marks: tuple[tuple[int, int], ...]


def mark_all(text: str, terms: list[str]) -> tuple[tuple[int, int], ...]:
    """Every case-insensitive occurrence of any term, merged where they overlap.

    Overlaps are real: searching "ruth ruthie" marks "Ruthie" twice from index 0, and two
    <mark> elements starting at the same offset would nest and double-emphasise. Merging
    keeps the output a flat, sorted list of disjoint ranges.
    """
    lowered = text.lower()
    spans: list[tuple[int, int]] = []
    for term in terms:
        if not term:
            continue
        needle = term.lower()
        start = lowered.find(needle)
        while start != -1:
            spans.append((start, start + len(needle)))
            start = lowered.find(needle, start + 1)

    if not spans:
        return ()
    spans.sort()
    merged = [spans[0]]
    for start, end in spans[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def make_snippet(text: str, terms: list[str], radius: int = SNIPPET_RADIUS) -> Snippet:
    """A window of `text` around its first match, with the marks re-based into that window.

    With no match at all, the opening of the text is returned unmarked rather than nothing:
    a result found by title still has to show *something* of its body, and an empty card
    would read as a bug.

    The window is widened to word boundaries so a snippet never begins or ends mid-word,
    and an ellipsis is added on whichever side was actually cut. Whitespace is collapsed
    first — a body with hard-wrapped paragraphs would otherwise produce a snippet that is
    mostly newlines, and `entryPreview` on the client already collapses for the same reason.
    """
    collapsed = " ".join(text.split())
    marks = mark_all(collapsed, terms)

    if not marks:
        if len(collapsed) <= radius * 2:
            return Snippet(text=collapsed, marks=())
        cut = _back_to_space(collapsed, radius * 2)
        return Snippet(text=f"{collapsed[:cut].rstrip()}{ELLIPSIS}", marks=())

    first_start, first_end = marks[0]
    # Word-boundary widening is a nicety; keeping the match inside the window is not. A body
    # that is one enormous unbroken word has no space to snap to, and an unclamped snap would
    # skip clean past the very match the snippet exists to show — leaving a window with no
    # marks at all. The clamps cost a mid-word edge in that case and never lose the match.
    start = min(_forward_to_space(collapsed, max(0, first_start - radius)), first_start)
    end = max(_back_to_space(collapsed, min(len(collapsed), first_end + radius)), first_end)

    window = collapsed[start:end]
    prefix = ELLIPSIS if start > 0 else ""
    suffix = ELLIPSIS if end < len(collapsed) else ""
    shift = len(prefix) - start
    inside = tuple(
        (mark_start + shift, mark_end + shift)
        for mark_start, mark_end in marks
        if mark_start >= start and mark_end <= end
    )
    return Snippet(text=f"{prefix}{window}{suffix}", marks=inside)


def to_utf16(text: str, marks: tuple[tuple[int, int], ...]) -> tuple[tuple[int, int], ...]:
    """Re-base code-point offsets onto UTF-16 code units — the unit the client slices with.

    Python indexes strings by code point. JavaScript's `String.prototype.slice`, which is what
    actually renders these marks, indexes by UTF-16 code unit, and every astral character —
    which is to say every emoji a family types — counts as two there. Uncorrected, one 🎂
    earlier in a body shifts every `<mark>` on that card one character to the left, and the
    highlight lands on the wrong word.

    The device-side port in `$lib/search/highlight.ts` works in code units natively, because it
    has no choice. This is what makes the server agree with it rather than the other way round:
    the offsets exist to be sliced, so they are stated in the slicer's units. Applied at the
    hit-building boundary, so the functions above stay in Python's own indexing and the marks
    only change basis on their way to a client.
    """
    if not marks or text.isascii():
        return marks
    shift_at: list[int] = []
    extra = 0
    for character in text:
        shift_at.append(extra)
        if ord(character) > 0xFFFF:
            extra += 1
    # One past the end: a mark may end exactly at len(text).
    shift_at.append(extra)
    return tuple((start + shift_at[start], end + shift_at[end]) for start, end in marks)


def _forward_to_space(text: str, index: int) -> int:
    """Move `index` forward to just after the next space, so a window starts on a word."""
    if index <= 0:
        return 0
    space = text.find(" ", index)
    return index if space == -1 else space + 1


def _back_to_space(text: str, index: int) -> int:
    """Move `index` back to the previous space, so a window ends on a word."""
    if index >= len(text):
        return len(text)
    space = text.rfind(" ", 0, index)
    return index if space == -1 else space
