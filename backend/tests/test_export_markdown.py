"""`journal.md` rendering: the readability contract (golden document) and the byte-stability
contract (deterministic reading order)."""

from datetime import UTC, date, datetime

from factories import make_entry, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.export.markdown import (
    MarkdownEntry,
    reading_order_key,
    render_journal_md,
)
from evertold.models import EntryStatus, OccurredPrecision


def test_reading_order_puts_oldest_first(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    e_1990 = make_entry(db_session, journal)
    e_1955 = make_entry(db_session, journal)
    e_1972 = make_entry(db_session, journal)
    for entry, year in ((e_1990, 1990), (e_1955, 1955), (e_1972, 1972)):
        entry.occurred_precision = OccurredPrecision.year
        entry.occurred_start = date(year, 1, 1)
    db_session.commit()

    ordered = sorted([e_1990, e_1955, e_1972], key=reading_order_key)

    assert [entry.id for entry in ordered] == [e_1955.id, e_1972.id, e_1990.id]


def test_reading_order_puts_undated_last(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    earlier = make_entry(db_session, journal)
    later = make_entry(db_session, journal)
    undated = make_entry(db_session, journal)
    earlier.occurred_precision = OccurredPrecision.year
    earlier.occurred_start = date(1955, 1, 1)
    later.occurred_precision = OccurredPrecision.year
    later.occurred_start = date(1972, 1, 1)
    db_session.commit()

    ordered = sorted([undated, later, earlier], key=reading_order_key)

    assert ordered[-1].id == undated.id
    assert [entry.id for entry in ordered[:2]] == [earlier.id, later.id]


def test_reading_order_is_total(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    first = make_entry(db_session, journal)
    second = make_entry(db_session, journal)
    same_date = date(2000, 1, 1)
    same_created = datetime(2000, 1, 1, tzinfo=UTC)
    for entry in (first, second):
        entry.occurred_precision = OccurredPrecision.year
        entry.occurred_start = same_date
        entry.created_at = same_created
    db_session.commit()

    expected = sorted([first, second], key=lambda entry: entry.id)
    order_1 = sorted([first, second], key=reading_order_key)
    order_2 = sorted([first, second], key=reading_order_key)

    assert [entry.id for entry in order_1] == [entry.id for entry in expected]
    assert [entry.id for entry in order_1] == [entry.id for entry in order_2]


def test_reading_order_is_total_three_way(db_session: Session) -> None:
    """Mirrors `test_reading_order_is_total` but with three entries sharing an identical
    `occurred_start` AND `created_at`, so the id tiebreak alone must produce a stable total
    order — two colliding entries could coincidentally sort either way, three cannot."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    first = make_entry(db_session, journal)
    second = make_entry(db_session, journal)
    third = make_entry(db_session, journal)
    same_date = date(2000, 1, 1)
    same_created = datetime(2000, 1, 1, tzinfo=UTC)
    for entry in (first, second, third):
        entry.occurred_precision = OccurredPrecision.year
        entry.occurred_start = same_date
        entry.created_at = same_created
    db_session.commit()

    expected = sorted([first, second, third], key=lambda entry: entry.id)
    order_1 = sorted([third, first, second], key=reading_order_key)
    order_2 = sorted([second, third, first], key=reading_order_key)

    assert [entry.id for entry in order_1] == [entry.id for entry in expected]
    assert [entry.id for entry in order_1] == [entry.id for entry in order_2]


def test_journal_md_golden(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler, title="Grandma's stories")
    entry = make_entry(
        db_session,
        journal,
        title="The dance hall",
        body="We met at the dance hall on Main Street.",
        status=EntryStatus.published,
    )
    entry.occurred_precision = OccurredPrecision.year
    entry.occurred_start = date(1955, 1, 1)
    db_session.commit()
    md_entry = MarkdownEntry(entry=entry, question="Where did you meet Grandad?")

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert result == (
        "# Grandma's stories\n"
        "\n"
        "The memories of Ruth.\n"
        "\n"
        "1 memories.\n"
        "\n"
        "---\n"
        "\n"
        "## The dance hall\n"
        "\n"
        "*Around 1955*\n"
        "\n"
        "> Where did you meet Grandad?\n"
        "\n"
        "We met at the dance hall on Main Street.\n"
    )


def test_journal_md_flags_a_draft(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.draft)
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "_Unfinished draft — not shared with anyone._" in result


def test_journal_md_flags_trash(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.draft)
    entry.deleted_at = datetime(2026, 1, 1, tzinfo=UTC)
    db_session.commit()
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    draft_index = result.index("_Unfinished draft — not shared with anyone._")
    trash_index = result.index("_In the trash._")
    assert draft_index < trash_index


def test_journal_md_untitled_entry(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, title=None)
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "## Untitled" in result


def test_journal_md_no_question(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="No blockquote here.")
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert ">" not in result


def test_journal_md_multiline_question(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    md_entry = MarkdownEntry(entry=entry, question="Where?\nAnd when?")

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "> Where?" in result
    assert "> And when?" in result


def test_journal_md_body_is_verbatim(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="# not a heading\n*stars*")
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "# not a heading" in result
    assert "*stars*" in result


def test_journal_md_strips_trailing_spaces(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="Line one.   \nLine two.")
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "Line one.   " not in result
    assert "Line one.\nLine two." in result


def test_journal_md_is_stable(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    md_entry = MarkdownEntry(entry=entry, question="Where?")

    first = render_journal_md(journal, "Ruth", [md_entry])
    second = render_journal_md(journal, "Ruth", [md_entry])

    assert first == second


def test_journal_md_strips_trailing_tabs(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="Line one.\t\t\nLine two.")
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "Line one.\t\t" not in result
    assert "Line one.\nLine two." in result


def test_journal_md_strips_trailing_nbsp(db_session: Session) -> None:
    """`str.rstrip()` with no arguments strips any character where `.isspace()` is True,
    and U+00A0 (NO-BREAK SPACE) qualifies — verified directly: `"a\\xa0".rstrip() == "a"`.
    So a trailing NBSP (a common paste-from-Word artifact) is already handled; this is
    coverage confirming the behavior is real, not a gap."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="Line one.  \nLine two.")
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "Line one. " not in result
    assert "Line one.\nLine two." in result


def test_journal_md_body_of_only_whitespace(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="   \n\t  \n   ")
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    # Every line collapses to empty, leaving just the newlines between them.
    assert "## Untitled\n\n*Date not recorded*\n\n\n\n" in result


def test_journal_md_question_with_blank_line(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    md_entry = MarkdownEntry(entry=entry, question="Where?\n\nReally, where?")

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "> Where?\n> \n> Really, where?" in result


def test_journal_md_question_containing_blockquote_syntax(db_session: Session) -> None:
    """A question that itself already starts with `>` (e.g. copied from a reply thread)
    gets double-prefixed verbatim rather than collapsed or escaped — the renderer treats
    the question as opaque text, same contract as the entry body."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    md_entry = MarkdownEntry(entry=entry, question="> already quoted")

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "> > already quoted" in result


def test_journal_md_zero_entries(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler, title="Grandma's stories")

    result = render_journal_md(journal, "Ruth", [])

    assert result == "# Grandma's stories\n\nThe memories of Ruth.\n\n0 memories.\n"
    assert "---" not in result


def test_journal_md_body_already_ending_in_newline(db_session: Session) -> None:
    """FINDING: `_strip_trailing_whitespace` only strips *trailing whitespace on each
    line*, not a trailing blank line from the body itself. A body ending in `\\n` leaves a
    trailing empty element after `.split("\\n")`, which joins back to a trailing `\\n` on
    the body block; `_entry_section` then joins blocks with `"\\n\\n"`, so the rendered
    output has three newlines (one blank line) between the body and whatever follows —
    here, the draft flag — instead of the usual one blank line. Documented as a rendering
    quirk, not patched: the fix (stripping a single trailing blank line from the body) is
    a product-copy decision, not an obvious guard clause."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="Line one.\n", status=EntryStatus.draft)
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "Line one.\n\n\n_Unfinished draft" in result


def test_journal_md_empty_string_title_renders_as_untitled(db_session: Session) -> None:
    """FINDING: `entry.title or _UNTITLED` treats `title=""` identically to `title=None`.
    The model distinguishes "no title set" (`None`) from "title explicitly cleared to
    blank" (`""`) — plausible if a Journaler types a title then deletes it rather than
    never touching the field — but the archive renders both as "Untitled" with no way to
    tell them apart. Documented, not patched: whether `""` should even be a reachable
    state is a data-entry question outside this module's scope."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, title="")
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "## Untitled" in result


def test_journal_md_names_each_attachment(db_session: Session) -> None:
    """Attachments with captions appear in journal.md; trashed ones do not."""
    from evertold.attachments.service import add_attachment

    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)

    # Create a live attachment with a caption
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    attachment.caption = "Nan on the pier"
    db_session.commit()

    # Create a trashed attachment (should not appear in output)
    trashed_jpeg = b"\xff\xd8\xff\xe0" + b"\x01" * 28
    trashed = add_attachment(db_session, journaler.id, entry.id, [trashed_jpeg])
    trashed.deleted_at = datetime(2026, 1, 1, tzinfo=UTC)
    db_session.commit()

    # Render with only the live attachment
    md_entry = MarkdownEntry(
        entry=entry, question=None, attachments=(attachment,)
    )
    result = render_journal_md(journal, "Ruth", [md_entry])

    # The caption and sha256 should appear
    assert "Nan on the pier" in result
    assert f"media/{attachment.sha256}" in result
    # The trashed one should not
    assert f"media/{trashed.sha256}" not in result
