# Plan: Life facts & personalization — Phase 1: Template engine core

## Phase Context

Phase 1 of 8. Nothing precedes it: phase 6 (`plans/complete/06 - prompt-system/`) left
`prompts/service.py::_is_variable_bearing` excluding every variable-bearing reservoir prompt
from the draw, which is the hook this whole feature replaces.

This phase adds the pure, dependency-free half: year arithmetic, a `FactContext` built from
`LifeFact` rows, and a renderer for scalar variables with `[[…]]` graceful degradation. No
schema change, no HTTP, no client. Fan-out arrives in phase 2.

Run this first. Sized for one `/implement-plan` session; if a limit interrupts the run,
just re-run `/implement-plan` — it resumes from its checkpoint file.

See `plans/life-facts-personalization/strategy-life-facts-personalization.md` for the frozen
grammar and stack decisions.

## Context

The personalization engine is the one piece of this codebase that is *pure*: functions of
their arguments with no clock, no session, and no I/O. Building it first means the six phases
that consume it can be written against a finished, exhaustively-tested contract, and it means
the hardest correctness risk (age arithmetic across pre-1900 birth years and boundary
birthdays) is settled before anything depends on it.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| `LifeFact`, `LifeFactKind`, `Relation` models (already exist, already migrated) | `backend/src/evertold/models/misc.py` |
| Model import surface | `from evertold.models import LifeFact, Relation` |
| Existing pure-logic module to imitate (no clock, no DB, docstring style) | `backend/src/evertold/prompts/cadence.py` |
| Reservoir era tags this engine will later consume | `ReservoirPrompt.era_min_age` / `era_max_age` in `backend/src/evertold/models/prompt.py` |
| Test fixtures | `backend/tests/conftest.py` (`db_session`) — *not needed by this phase's tests, which take plain objects* |
| Lint/format config (line-length 100, double quotes, `E,F,W,I,UP,B,SIM`) | `backend/pyproject.toml` |

## Approach

Three small modules rather than one: `agemath.py` (arithmetic laws, the hypothesis target),
`facts.py` (ORM rows → an immutable value object), `template.py` (string → string). The split
keeps each testable in isolation and keeps the phase-2 fan-out addition confined to
`template.py`.

`render()` resolves `[[…]]` clauses *before* top-level tokens, so a clause that cannot be
satisfied is removed as a unit and the whitespace it leaves is repaired in a single
normalisation pass at the end. A bare unresolved token outside a clause is deliberately *not*
dropped silently: it sets `resolved=False` and names itself in `missing`, which is what phase
5 uses to exclude that reservoir prompt from this journal's draw entirely.

Considered and rejected: `str.format_map` with a defaulting dict (cannot express clause
dropping, and raises on the literal braces family names contain), and a Jinja2 sandbox
(a template language with control flow is far more power than `{age_in(1972)}` needs, and
would make the TypeScript twin in phase 7 impossible).

## Implementation Steps

### Step 1 — Add `hypothesis` to backend dev dependencies
**Model:** haiku — one dependency line plus a lockfile refresh, verified by the import in Step 6.

In `backend/pyproject.toml`, inside `[dependency-groups] dev`, add after `"ruff>=0.12",`:

```toml
    "hypothesis>=6.100",
```

Then run `uv sync --group dev` (from `backend/`) so `uv.lock` records it.

### Step 2 — Create `backend/src/evertold/prompts/agemath.py`
**Model:** opus — the arithmetic contract every later phase depends on; off-by-one here is a silent wrong age in an elder's question.

New file. Module docstring must state the year-granularity decision explicitly.

```python
"""Year arithmetic for prompt personalization. No clock, no database, no I/O.

Life facts store **years only** (docs/ARCHITECTURE.md §Data model: `birth_year`,
`start_year`, …), so every function here is year-granular by design rather than by
omission. `age_in(1942, 1972)` is 30 — "the age you reach during that year" — which is
true for the part of 1972 after the birthday and one year high before it. That
imprecision is deliberate and visible: the rendered copy says "You were 30 that year",
which no reader hears as a claim about a specific day. Storing months would be a schema
change and a harder guided form for an elder, for an accuracy nobody asked for.

Pre-1900 birth years get no special case: these are plain integer subtractions, and a
birth year of 1888 behaves exactly like 1988.
"""

# En dash, not a hyphen: this is a range in prose read aloud by screen readers
# (UX-PRINCIPLES §11), not a minus sign.
ERA_DASH = "–"

MIN_PLAUSIBLE_YEAR = 1800
MAX_PLAUSIBLE_AGE = 130


def age_in(birth_year: int, year: int) -> int | None:
    """The age reached during `year`, or None when `year` precedes the birth year.

    None rather than a negative number: "you were -4 that year" is not a sentence, and the
    caller's job on None is to drop the enrichment clause, not to print anything.
    """
    if year < birth_year:
        return None
    return year - birth_year


def year_when_age(birth_year: int, age: int) -> int | None:
    """The year they turned `age`, or None for a negative or implausible age."""
    if age < 0 or age > MAX_PLAUSIBLE_AGE:
        return None
    return birth_year + age


def era_range(
    birth_year: int, min_age: int | None, max_age: int | None
) -> tuple[int, int] | None:
    """The calendar years spanned by an age band, or None when the band is unusable.

    Unusable means: either bound missing (an untagged reservoir prompt), a negative bound,
    or an inverted band. Swapping an inverted band would invent a range nobody authored, so
    it is refused instead.
    """
    if min_age is None or max_age is None:
        return None
    if min_age < 0 or max_age < 0 or max_age < min_age:
        return None
    start = year_when_age(birth_year, min_age)
    end = year_when_age(birth_year, max_age)
    if start is None or end is None:
        return None
    return (start, end)


def format_era(era: tuple[int, int]) -> str:
    """An era band as prose: "1956–1962", or just "1956" when both bounds are one year."""
    start, end = era
    return str(start) if start == end else f"{start}{ERA_DASH}{end}"


def is_plausible_birth_year(year: int | None) -> bool:
    """Whether a stored birth year can be reasoned about at all.

    Guards the guided form and the draw against a typo like `19` or `20422` producing a
    prompt that says "you were 2006 that year". Deliberately generous at the top end
    (`3000`) — the check exists to catch nonsense, not to police the future.
    """
    return year is not None and MIN_PLAUSIBLE_YEAR <= year <= 3000
```

### Step 3 — Create `backend/src/evertold/prompts/facts.py`
**Model:** opus — the ordering rule and the confirmed-only filter are correctness-critical and reused by the TypeScript twin.

New file.

```python
"""Life facts, resolved once into the immutable value the template engine reads.

`build_context` is the *only* place that decides which facts are eligible: confirmed and
not tombstoned. Phase 3 adds `status`; until then every fact counts as confirmed, which is
why the check is written defensively with `getattr`.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from evertold.models import LifeFact, Relation

# `life_fact.role` values with exactly one meaningful holder per journal (phase 3 adds the
# column). Anything else is a collection member, keyed by `relation`.
ROLE_SELF = "self"
ROLE_HOMETOWN = "hometown"


@dataclass(frozen=True)
class FactRef:
    """One fact, flattened to what a template may read about it."""

    id: str
    name: str
    birth_year: int | None = None
    death_year: int | None = None
    start_year: int | None = None
    end_year: int | None = None


@dataclass(frozen=True)
class FactContext:
    """Everything the engine may know about one journal. Immutable and cheap to build."""

    name: str | None = None
    birth_year: int | None = None
    hometown: str | None = None
    spouse: str | None = None
    self_fact_id: str | None = None
    hometown_fact_id: str | None = None
    spouse_fact_id: str | None = None
    # Keyed by `Relation` value ("sibling", "child", …). Every listed relation is present,
    # possibly as an empty tuple, so a lookup never needs a `.get(..., ())` at every call
    # site.
    collections: Mapping[str, tuple[FactRef, ...]] = field(default_factory=dict)

    def collection(self, relation: str) -> tuple[FactRef, ...]:
        return self.collections.get(relation, ())


EMPTY_CONTEXT = FactContext(collections={relation.value: () for relation in Relation})


def _is_eligible(fact: LifeFact) -> bool:
    """Confirmed and live. A Viewer's unconfirmed suggestion never personalizes anything."""
    if fact.deleted_at is not None:
        return False
    status = getattr(fact, "status", "confirmed")
    return str(status) == "confirmed"


def _sort_key(fact: LifeFact) -> tuple[int, int, str, str]:
    """Oldest first, unknown years last, then by name then id.

    Deterministic ordering is not cosmetic: fan-out queues one prompt per member in this
    order, and the phase-2 conformance fixture pins the resulting sequence exactly.
    """
    known = 0 if fact.birth_year is not None else 1
    return (known, fact.birth_year or 0, fact.name.casefold(), fact.id)


def _ref(fact: LifeFact) -> FactRef:
    return FactRef(
        id=fact.id,
        name=fact.name,
        birth_year=fact.birth_year,
        death_year=fact.death_year,
        start_year=fact.start_year,
        end_year=fact.end_year,
    )


def build_context(facts: Iterable[LifeFact]) -> FactContext:
    """Resolve a journal's life facts into a `FactContext`.

    Singletons (`self`, `hometown`) take the first eligible fact in sort order when a
    journal somehow holds two — a Steward correcting a duplicate should see a stable
    answer, not one that flips between renders.
    """
    eligible = sorted((fact for fact in facts if _is_eligible(fact)), key=_sort_key)

    collections: dict[str, list[FactRef]] = {relation.value: [] for relation in Relation}
    self_fact: LifeFact | None = None
    hometown_fact: LifeFact | None = None

    for fact in eligible:
        role = getattr(fact, "role", None)
        if role == ROLE_SELF and self_fact is None:
            self_fact = fact
            continue
        if role == ROLE_HOMETOWN and hometown_fact is None:
            hometown_fact = fact
            continue
        if fact.relation is not None:
            collections[fact.relation.value].append(_ref(fact))

    spouses = collections[Relation.spouse.value]
    return FactContext(
        name=self_fact.name if self_fact is not None else None,
        birth_year=self_fact.birth_year if self_fact is not None else None,
        hometown=hometown_fact.name if hometown_fact is not None else None,
        spouse=spouses[0].name if spouses else None,
        self_fact_id=self_fact.id if self_fact is not None else None,
        hometown_fact_id=hometown_fact.id if hometown_fact is not None else None,
        spouse_fact_id=spouses[0].id if spouses else None,
        collections={key: tuple(value) for key, value in collections.items()},
    )
```

### Step 4 — Create `backend/src/evertold/prompts/template.py` (scalar half)
**Model:** opus — the tokenizer, clause-dropping order, and whitespace repair are the feature's core judgment calls.

New file. Fan-out (`expand`, `fanout_relation`) is added to this same module in phase 2.

```python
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
# Non-greedy and DOTALL: clauses never nest (an author writing `[[a[[b]]c]]` gets the inner
# pair treated as literal text, which is strange input rather than a crash).
_CLAUSE = re.compile(r"\[\[(.*?)\]\]", re.DOTALL)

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
        return ((str(year), context.self_fact_id) if year is not None else (None, None))
    if name == "era":
        return ((format_era(era), context.self_fact_id) if era is not None else (None, None))
    if name in FUNCTION_NAMES:
        if arg is None or context.birth_year is None:
            return (None, None)
        computed = (
            age_in(context.birth_year, int(arg))
            if name == "age_in"
            else year_when_age(context.birth_year, int(arg))
        )
        return ((str(computed), context.self_fact_id) if computed is not None else (None, None))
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
    substituted, top_missing, top_used = _substitute(with_clauses, context, era)
    missing.update(top_missing)
    used.update(top_used)

    return RenderResult(
        text=normalize(substituted),
        resolved=not missing,
        missing=frozenset(missing),
        used_fact_ids=tuple(sorted(used)),
    )
```

### Step 5 — Create `backend/tests/test_agemath.py`
**Model:** haiku — table-driven cases straight from the Tests table, every one caught by pytest.

Plain example tests (no hypothesis) covering the table below. Import
`from evertold.prompts.agemath import age_in, era_range, format_era, is_plausible_birth_year,
year_when_age`.

### Step 6 — Create `backend/tests/test_agemath_properties.py`
**Model:** opus — property strategies and their bounds are a design task; a too-loose strategy passes vacuously.

```python
"""Property tests for the year arithmetic. The laws, not a list of examples."""

from hypothesis import given
from hypothesis import strategies as st

from evertold.prompts.agemath import MAX_PLAUSIBLE_AGE, age_in, era_range, year_when_age

birth_years = st.integers(min_value=1800, max_value=2030)
ages = st.integers(min_value=0, max_value=MAX_PLAUSIBLE_AGE)
years = st.integers(min_value=1700, max_value=2200)
```

Properties (one test each):

- `test_age_year_round_trip` — `age_in(b, year_when_age(b, a)) == a`
- `test_year_age_round_trip` — for `y >= b`, `year_when_age(b, age_in(b, y)) == y`
- `test_age_is_monotonic` — `y1 <= y2` implies `age_in(b, y1) <= age_in(b, y2)` (both non-None)
- `test_age_never_negative` — `age_in(b, y)` is `None` or `>= 0`, for all `b`, `y`
- `test_pre_1900_has_no_special_case` — `age_in(1888, 1888 + a) == age_in(1988, 1988 + a)`
- `test_era_range_is_ordered_and_within_band` — when `era_range` returns a pair, `start <= end`
  and `age_in(b, start) == min_age` and `age_in(b, end) == max_age`
- `test_era_range_refuses_inverted_bands` — `max_age < min_age` always returns `None`

### Step 7 — Create `backend/tests/test_facts_context.py` and `backend/tests/test_template_render.py`
**Model:** sonnet — two well-specified test files whose cases are fully enumerated in the Tests table below.

Both build `LifeFact` objects **in memory** (no session, no fixture): the models are plain
declarative classes, so `LifeFact(id="f1", journal_id="j", kind=LifeFactKind.person,
relation=Relation.sibling, name="Ruth", birth_year=1944)` is constructible directly. Set
`deleted_at=None` explicitly where a test needs it, since the mixin default is applied at
INSERT time, not on construction (see `test_sync_conventions.py:251`).

Add a module-level helper in `test_template_render.py`:

```python
def ctx(**overrides) -> FactContext:
    """A FactContext with everything present, minus whatever the case removes."""
```

so the degradation truth table reads as one line per missing fact.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_age_in_same_year_is_zero` | `age_in(1942, 1942)` | `0` |
| `test_age_in_before_birth_is_none` | `age_in(1942, 1941)` | `None` |
| `test_age_in_boundary_birthday_year` | `age_in(1942, 1972)` | `30` — documented as "the age reached during 1972" |
| `test_age_in_pre_1900_birth_year` | `age_in(1888, 1912)` | `24` |
| `test_year_when_age_zero` | `year_when_age(1942, 0)` | `1942` |
| `test_year_when_age_negative_is_none` | `year_when_age(1942, -1)` | `None` |
| `test_year_when_age_implausible_is_none` | `year_when_age(1942, 200)` | `None` |
| `test_era_range_teenager` | `era_range(1942, 13, 19)` | `(1955, 1961)` |
| `test_era_range_missing_bound_is_none` | `era_range(1942, 13, None)` | `None` |
| `test_era_range_inverted_is_none` | `era_range(1942, 19, 13)` | `None` |
| `test_format_era_uses_en_dash` | `format_era((1956, 1962))` | `"1956–1962"` (U+2013) |
| `test_format_era_single_year` | `format_era((1956, 1956))` | `"1956"` |
| `test_is_plausible_birth_year_rejects_typos` | `19`, `20422`, `None` | all `False`; `1942` `True` |
| `test_context_reads_self_role` | one fact `role="self"`, name "Marjorie", birth_year 1942 | `name == "Marjorie"`, `birth_year == 1942`, `self_fact_id` set |
| `test_context_reads_hometown_role` | one fact `role="hometown"`, kind place, name "Dayton" | `hometown == "Dayton"` |
| `test_context_spouse_from_relation` | one fact `relation=spouse`, name "Harold" | `spouse == "Harold"`, and `collection("spouse")` has one member |
| `test_context_orders_collection_oldest_first` | siblings born 1944, 1938, and one with `birth_year=None` | order: 1938, 1944, then the unknown-year one |
| `test_context_excludes_tombstoned_facts` | a sibling with `deleted_at` set | absent from `collection("sibling")` |
| `test_context_excludes_unconfirmed_facts` | a fact with `status="suggested"` | absent from every field and collection |
| `test_context_empty_input_is_empty_context` | `build_context([])` | every scalar `None`, every collection `()` |
| `test_render_all_facts_present` | `"What was 1972 like?[[ You were {age_in(1972)} that year, living in {hometown}.]]"`, full context | `"What was 1972 like? You were 30 that year, living in Dayton."`, `resolved=True` |
| `test_render_drops_clause_when_birth_year_missing` | same template, context without `birth_year` | `"What was 1972 like?"`, `resolved=True`, `missing` empty |
| `test_render_drops_clause_when_hometown_missing` | same template, context without `hometown` | `"What was 1972 like?"`, `resolved=True` |
| `test_render_keeps_clause_when_only_unused_fact_missing` | same template, context without `spouse` | full enrichment still present |
| `test_render_unresolved_top_level_token_marks_unresolved` | `"Tell me about {hometown}."`, no hometown | `resolved=False`, `missing == {"hometown"}`, text has no braces |
| `test_render_never_emits_raw_braces` | every template in the degradation matrix, every context | `"{" not in text and "}" not in text and "[[" not in text` |
| `test_render_repairs_space_before_punctuation` | `"Who was there[[ in {hometown}]]?"`, no hometown | `"Who was there?"` (no space before `?`) |
| `test_render_collapses_double_space` | `"A [[{spouse}]] B"`, no spouse | `"A B"` |
| `test_render_trims_dangling_em_dash` | `"Tell me about music[[ — around {era} —]]"`, no era | `"Tell me about music"` |
| `test_render_era_token_uses_supplied_band` | `"[[Around {era}]] what music mattered?"`, `era=(1956, 1962)` | `"Around 1956–1962 what music mattered?"` |
| `test_render_era_token_without_band_drops_clause` | same template, `era=None` | `"what music mattered?"` |
| `test_render_year_when_age` | `"[[In {year_when_age(30)}]] where did you live?"`, birth 1942 | `"In 1972 where did you live?"` |
| `test_render_is_idempotent` | any resolved result, re-rendered against the same context | identical text |
| `test_render_reports_used_fact_ids_sorted` | template using `{name}` and `{hometown}` | `used_fact_ids` equals the two ids, sorted, no duplicates |
| `test_render_fanout_token_is_unresolved_here` | `"Tell me about {each sibling}."` | `resolved=False`, `missing == {"each sibling"}` (phase 2 handles it) |
| `test_render_empty_template_is_empty` | `""` | `text == ""`, `resolved=True` |
| **Property** `test_age_year_round_trip` | hypothesis: `birth_years`, `ages` | `age_in(b, year_when_age(b, a)) == a` |
| **Property** `test_age_never_negative` | hypothesis: `birth_years`, `years` | result is `None` or `>= 0` |
| **Property** `test_pre_1900_has_no_special_case` | hypothesis: `ages` | 1888-based and 1988-based ages agree |
| **Property** `test_era_range_is_ordered_and_within_band` | hypothesis: `birth_years`, two `ages` | see Step 6 |

## Verification

```powershell
cd backend
uv sync --group dev
uv run pytest tests/test_agemath.py tests/test_agemath_properties.py tests/test_facts_context.py tests/test_template_render.py -x -q
uv run ruff check src/evertold/prompts tests
uv run ruff format --check src/evertold/prompts tests
```

Then confirm nothing already-shipped regressed (this phase adds only new modules, so the
existing suite must be untouched):

```powershell
uv run pytest -q
```
