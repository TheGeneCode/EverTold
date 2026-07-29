"""The deterministic prompt template engine. Pure string in, pure string out.

There is no LLM here and there never will be (docs/ARCHITECTURE.md §Prompts pipeline). The
whole grammar is:

    {name} {birth_year} {hometown} {spouse}      scalar facts
    {age_in(1972)} {year_when_age(30)}           year arithmetic
    {era}                                        the caller-supplied age band as prose
    {each sibling}                               fan-out marker (phase 2)
    [[ … ]]                                      optional clause

`[[…]]` is what makes "missing facts degrade gracefully" expressible. A clause is emitted
only when every token inside it resolves; otherwise the clause is removed whole and the
whitespace it leaves behind is repaired. That is why enrichment belongs in a clause:

    "What was 1972 like?[[ You were {age_in(1972)} that year, living in {hometown}.]]"

With no birth year and no hometown that renders as "What was 1972 like?" — never as a
blank, a placeholder, or a dangling comma.

A token *outside* a clause that cannot resolve is a different situation: the sentence was
authored around it, so removing it leaves nonsense. Those renders come back
`resolved=False` with the token named in `missing`, and the caller must not queue them
(phase 5 uses exactly this to keep a "tell me about your sisters" prompt out of the draw
for a journal with no sisters).
"""

import re
from dataclasses import dataclass

from evertold.prompts.agemath import age_in, format_era, year_when_age
from evertold.prompts.facts import FactContext

# One pattern for both token shapes so a single pass can tell them apart. `each` is matched
# before the plain-name alternative, otherwise `{each sibling}` would fail to match at all
# (the space is not in `[a-z_]`).
_TOKEN = re.compile(
    r"\{\s*(?:each\s+(?P<relation>[a-z_]+)"
    r"|(?P<name>[a-z_]+)(?:\(\s*(?P<arg>-?\d+)\s*\))?)\s*\}"
)
# Non-greedy and DOTALL: clauses never nest. A malformed template (an unclosed `[[`, a lone
# `]]`, or a nested `[[a[[b]]c]]`) leaves stray delimiters `_CLAUSE` cannot pair; `render`
# scrubs those (see `_STRAY_CLAUSE_DELIM`) so grammar rule 3 holds even on adversarial input.
_CLAUSE = re.compile(r"\[\[(.*?)\]\]", re.DOTALL)
# Any clause delimiter left unpaired after `_CLAUSE` ran. Removed from the output as a unit so
# a Journaler never sees a raw `[[` or `]]` — well-formed templates leave none, so it no-ops.
_STRAY_CLAUSE_DELIM = re.compile(r"\[\[|\]\]")

# Space left in front of punctuation by a dropped clause, and runs of spaces.
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?])")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_DASH = re.compile(r"\s+(—|–)\s+\Z")

SCALAR_NAMES = frozenset({"name", "birth_year", "hometown", "spouse", "era"})
FUNCTION_NAMES = frozenset({"age_in", "year_when_age"})


@dataclass(frozen=True)
class RenderResult:
    """One rendered prompt, plus everything the caller needs to decide what to do with it.

    `text` is always populated — the composer's live preview shows it even when degraded —
    but only a `resolved=True` result may be queued onto a pile.
    """

    text: str
    resolved: bool
    missing: frozenset[str]
    # Sorted and deduped `life_fact.id`s that contributed, frozen onto the prompt at queue
    # time as provenance (phase 5's `prompt.render_context`).
    used_fact_ids: tuple[str, ...]


def _resolve_token(
    match: re.Match[str], context: FactContext, era: tuple[int, int] | None
) -> tuple[str | None, str | None]:
    """One token -> (text, used_fact_id). `text is None` means unresolved.

    A `{each …}` token is never resolvable here; phase 2's `expand` handles it, and a
    caller that renders a fan-out template directly gets `missing={"each <relation>"}`
    rather than a silent drop.
    """
    relation = match.group("relation")
    if relation is not None:
        return (None, None)

    name = match.group("name")
    arg = match.group("arg")

    if name == "name":
        return (context.name, context.self_fact_id)
    if name == "hometown":
        return (context.hometown, context.hometown_fact_id)
    if name == "spouse":
        return (context.spouse, context.spouse_fact_id)
    if name == "birth_year":
        year = context.birth_year
        return (str(year), context.self_fact_id) if year is not None else (None, None)
    if name == "era":
        return (format_era(era), context.self_fact_id) if era is not None else (None, None)
    if name in FUNCTION_NAMES:
        if arg is None or context.birth_year is None:
            return (None, None)
        computed = (
            age_in(context.birth_year, int(arg))
            if name == "age_in"
            else year_when_age(context.birth_year, int(arg))
        )
        return (str(computed), context.self_fact_id) if computed is not None else (None, None)
    return (None, None)


def _token_label(match: re.Match[str]) -> str:
    """How an unresolved token names itself in `missing` — the whole token, minus braces."""
    relation = match.group("relation")
    if relation is not None:
        return f"each {relation}"
    name = match.group("name")
    arg = match.group("arg")
    return name if arg is None else f"{name}({arg})"


def _substitute(
    text: str, context: FactContext, era: tuple[int, int] | None
) -> tuple[str, set[str], set[str]]:
    """Replace every token in `text`. Returns (text, missing labels, used fact ids).

    Unresolved tokens are removed from the text (never left as raw braces an elder could
    see) but reported, so the caller decides whether the result is usable.
    """
    missing: set[str] = set()
    used: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        value, fact_id = _resolve_token(match, context, era)
        if value is None:
            missing.add(_token_label(match))
            return ""
        if fact_id is not None:
            used.add(fact_id)
        return value

    return (_TOKEN.sub(replace, text), missing, used)


def normalize(text: str) -> str:
    """Repair the whitespace a dropped clause or token leaves behind.

    Runs last and once. Order matters: collapse runs of spaces first, then pull punctuation
    back against the word before it, then trim a sentence that now ends on a dangling dash.
    """
    cleaned = _MULTI_SPACE.sub(" ", text)
    cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
    cleaned = _SPACE_BEFORE_DASH.sub("", cleaned)
    return cleaned.strip()


def render(
    template_text: str, context: FactContext, *, era: tuple[int, int] | None = None
) -> RenderResult:
    """Render a template against one journal's facts.

    Clauses are resolved first so a dropped one takes its whole span with it; only then are
    top-level tokens substituted. `era` is supplied by the caller (phase 5 passes the
    reservoir prompt's own `era_min_age`/`era_max_age` through `agemath.era_range`) because
    it is a property of the *prompt*, not of the journal.
    """
    missing: set[str] = set()
    used: set[str] = set()

    def clause(match: re.Match[str]) -> str:
        body, clause_missing, clause_used = _substitute(match.group(1), context, era)
        if clause_missing:
            # Dropped whole. Its unmet tokens are NOT reported: an optional clause failing
            # is the designed-for outcome, not a defect in the render.
            return ""
        used.update(clause_used)
        return body

    with_clauses = _CLAUSE.sub(clause, template_text)
    # Scrub any unpaired `[[`/`]]` a malformed template left behind (rule 3): never surface a
    # raw clause delimiter to an elder. A no-op on well-formed templates, which leave none.
    with_clauses = _STRAY_CLAUSE_DELIM.sub("", with_clauses)
    substituted, top_missing, top_used = _substitute(with_clauses, context, era)
    missing.update(top_missing)
    used.update(top_used)

    return RenderResult(
        text=normalize(substituted),
        resolved=not missing,
        missing=frozenset(missing),
        used_fact_ids=tuple(sorted(used)),
    )
