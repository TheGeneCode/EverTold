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
from collections.abc import Callable
from dataclasses import dataclass

from evertold.models import Relation
from evertold.prompts.agemath import age_in, format_era, year_when_age
from evertold.prompts.facts import FactContext, FactRef

# One pattern for both token shapes so a single pass can tell them apart. `each` is matched
# before the plain-name alternative, otherwise `{each sibling}` would fail to match at all
# (the space is not in `[a-z_]`).
_TOKEN = re.compile(
    r"\{\s*(?:each\s+(?P<relation>[a-z_]+)"
    r"|(?P<name>[a-z_]+)(?:\(\s*(?P<arg>-?\d+)\s*\))?)\s*\}"
)
_CLAUSE_OPEN, _CLAUSE_CLOSE = "[[", "]]"
# Any clause delimiter left unpaired after `_replace_clauses` ran. Removed from the output as a
# unit so a Journaler never sees a raw `[[` or `]]` — well-formed templates leave none, so it
# no-ops.
_STRAY_CLAUSE_DELIM = re.compile(r"\[\[|\]\]")

# Whitespace repair works on whole runs instead of patterns like "whitespace, then punctuation".
# Those retry from every position inside a run, which is quadratic, and `normalize` runs after
# fact values are spliced in, so its input is not held to the 280-character template cap. The
# TypeScript twin keeps such patterns: there a slow template only slows the browser of the
# person who typed it.
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_WHITESPACE_RUN = re.compile(r"\s+")
_CLOSING_PUNCTUATION = frozenset(",.;:!?")
_DASHES = ("—", "–")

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


def _replace_clauses(text: str, replace: Callable[[str], str]) -> str:
    """`text` with each `[[body]]` swapped for `replace(body)`.

    Each `[[` pairs with the nearest `]]` after it; clauses never nest. A malformed template (an
    unclosed `[[`, a lone `]]`, or a nested `[[a[[b]]c]]`) leaves stray delimiters this cannot
    pair; `render` scrubs those (see `_STRAY_CLAUSE_DELIM`) so grammar rule 3 holds even on
    adversarial input.

    A scan rather than a lazy regex, which would read to the end of the text again for every
    unclosed `[[`.
    """
    pieces: list[str] = []
    position = 0
    while (start := text.find(_CLAUSE_OPEN, position)) != -1:
        body_start = start + len(_CLAUSE_OPEN)
        end = text.find(_CLAUSE_CLOSE, body_start)
        if end == -1:
            break
        pieces += (text[position:start], replace(text[body_start:end]))
        position = end + len(_CLAUSE_CLOSE)
    pieces.append(text[position:])
    return "".join(pieces)


def _unless_before_punctuation(run: re.Match[str]) -> str:
    """A whitespace run as it was, or nothing when punctuation comes straight after it."""
    following = run.string[run.end() : run.end() + 1]
    return "" if following in _CLOSING_PUNCTUATION else run.group()


def _trim_dangling_dash(text: str) -> str:
    """`text` without a final dash that has whitespace on both sides."""
    body = text.rstrip()
    if body == text or not body.endswith(_DASHES):
        return text
    before_dash = body[:-1]
    trimmed = before_dash.rstrip()
    return text if trimmed == before_dash else trimmed


def normalize(text: str) -> str:
    """Repair the whitespace a dropped clause or token leaves behind.

    Runs last and once. Order matters: collapse runs of spaces first, then pull punctuation
    back against the word before it, then trim a sentence that now ends on a dangling dash.
    """
    cleaned = _MULTI_SPACE.sub(" ", text)
    cleaned = _WHITESPACE_RUN.sub(_unless_before_punctuation, cleaned)
    return _trim_dangling_dash(cleaned).strip()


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

    def clause(source: str) -> str:
        body, clause_missing, clause_used = _substitute(source, context, era)
        if clause_missing:
            # Dropped whole. Its unmet tokens are NOT reported: an optional clause failing
            # is the designed-for outcome, not a defect in the render.
            return ""
        used.update(clause_used)
        return body

    with_clauses = _replace_clauses(template_text, clause)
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


@dataclass(frozen=True)
class FanoutInstance:
    """One concrete question a fan-out will queue, and the fact it came from."""

    fact_id: str
    fact_name: str
    text: str
    used_fact_ids: tuple[str, ...]


@dataclass(frozen=True)
class FanoutPlan:
    """What composing a template over a collection *would* do, before anything is queued.

    `relation is None` means this is not a fan-out template at all — the caller should fall
    back to a plain `render()`. An empty `instances` with `relation` set means the template
    is a fan-out but the journal has nobody in that collection yet, which is a thing to say
    kindly rather than an error.
    """

    relation: str | None
    instances: tuple[FanoutInstance, ...]
    resolved: bool
    missing: frozenset[str]

    @property
    def count(self) -> int:
        return len(self.instances)


# Every collection a template may fan out over. `other` is deliberately included: a Steward
# who filed "the neighbours" under `other` should still be able to ask about each of them.
FANOUT_RELATIONS = frozenset(relation.value for relation in Relation)

# A member's name is spliced into the template and then re-rendered, so any template
# metacharacter it carries would be reinterpreted as grammar instead of printed: a sibling
# named "{name}" would otherwise render as the journal owner's own name, and one carrying
# "[["/"]]" could repaint a real `[[…]]` clause boundary and splice unrelated text together.
# A person, place, or pet name never legitimately contains `{`, `}`, `[`, or `]`; stripping
# them keeps grammar rule 3 (no raw delimiters, no re-templating) unconditional for fan-out,
# the same way `_STRAY_CLAUSE_DELIM` keeps it for malformed scalar templates.
_NAME_METACHARS = re.compile(r"[{}\[\]]")


def fanout_relations(template_text: str) -> frozenset[str]:
    """Every distinct `{each …}` relation named in a template, in no particular order."""
    return frozenset(
        match.group("relation")
        for match in _TOKEN.finditer(template_text)
        if match.group("relation") is not None
    )


def is_fanout(template_text: str) -> bool:
    """Whether this template queues one question per collection member."""
    return bool(fanout_relations(template_text))


def expand(
    template_text: str, context: FactContext, *, era: tuple[int, int] | None = None
) -> FanoutPlan:
    """Plan the concrete questions a fan-out template produces. Queues nothing.

    Every `{each X}` occurrence in one instance renders as that member's name, so
    "Tell me about {each sibling} — what made {each sibling} laugh?" reads correctly.
    All other tokens resolve against the journal context exactly as in `render`, which is
    why per-instance sub-variables (a sibling's *own* birth year) are out of scope for v1:
    the instance contributes a name, not a nested context.
    """
    relations = fanout_relations(template_text)
    if not relations:
        return FanoutPlan(relation=None, instances=(), resolved=False, missing=frozenset())
    if len(relations) > 1:
        # Refused, not cross-producted. There is no honest preview for n×m questions.
        return FanoutPlan(
            relation=None,
            instances=(),
            resolved=False,
            missing=frozenset({"multiple_collections"}),
        )

    relation = next(iter(relations))
    if relation not in FANOUT_RELATIONS:
        return FanoutPlan(
            relation=relation, instances=(), resolved=False, missing=frozenset({relation})
        )

    members: tuple[FactRef, ...] = context.collection(relation)
    if not members:
        return FanoutPlan(
            relation=relation, instances=(), resolved=False, missing=frozenset({relation})
        )

    instances: list[FanoutInstance] = []
    missing: set[str] = set()
    for member in members:
        # Substituting the name *before* rendering keeps one engine: from here on the text
        # is an ordinary scalar template, so clause dropping and normalisation are
        # identical to a non-fan-out prompt. The name is stripped of template metacharacters
        # first (`_NAME_METACHARS`) so it is inert data, never re-interpreted grammar.
        safe_name = _NAME_METACHARS.sub("", member.name)
        bound = _TOKEN.sub(
            lambda match, name=safe_name: (
                name if match.group("relation") == relation else match.group(0)
            ),
            template_text,
        )
        rendered = render(bound, context, era=era)
        missing.update(rendered.missing)
        instances.append(
            FanoutInstance(
                fact_id=member.id,
                fact_name=member.name,
                text=rendered.text,
                used_fact_ids=tuple(sorted({member.id, *rendered.used_fact_ids})),
            )
        )

    return FanoutPlan(
        relation=relation,
        instances=tuple(instances),
        resolved=not missing,
        missing=frozenset(missing),
    )
