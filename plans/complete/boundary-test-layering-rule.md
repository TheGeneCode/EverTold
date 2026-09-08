# Plan: Boundary-test layering rule (T6), plus one demonstration module

## Context

`docs/TEST-PERFORMANCE.md` §T6 records that exhaustive boundary matrices are written behind
`client`/`db_session` fixtures whenever the changed function happens to live behind an
endpoint, because `/implement-plan` Step 5 said nothing about which layer to assert at. The
policy half of T6 was resolved on 2026-09-05 inside `~/.claude/agents/qa-boundary-tester.md`
(§ Admission test), but two pieces of the T6 plan-feature prompt are still open: the rule is
not in this repo's `CLAUDE.md` § Workflow, and it has never been demonstrated on a real
module. This plan closes both, and closes T6.

### Re-measurement (the prompt requires it, because T1 has landed)

T1 landed 2026-09-05, so the absolute figures in the T6 prompt are stale. Measured
2026-09-08 on this box, `uv run pytest -q -p no:randomly`:

| Subject | Tests | Wall | Per test |
|---|---|---|---|
| `backend/tests/test_agemath.py` (pure) | 22 | 0.54s | ~24ms |
| `backend/tests/test_admin_prompts.py` (`client` + `app_db`) | 40 | 7.55s | ~189ms |
| the compose-validation cluster inside it (`-k "compose_strips or compose_rejects or compose_accepts"`) | 13 | 6.81s | — |

Per-test `--durations=0` for that module: ~0.15s setup + ~0.13s call. So the fixture
constant fell roughly 3–5x under T1 (460–970ms → 189ms) and **the ratio is now ~8–14x, not
40–70x**. The rule must be written on the ratio, and the T6 close-out must say so plainly
rather than quoting the pre-T1 numbers as if they still held. The ratio is the durable part:
a matrix driven through `TestClient` and a real SQLite file will always cost an order of
magnitude more per cell than the same matrix against the function.

### What must not be touched

`docs/BACKLOG.md` item 18, and any test that exists to reproduce a known race. Neither is in
the blast radius of this plan — item 18 is a frontend `applyPull` mirror race, and no test in
`backend/tests/test_admin_prompts.py` is a race reproduction — but do not widen the change to
reach them.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The rule's destination | `C:\Users\localuser\dev\evertold\CLAUDE.md` § Workflow (last bullet block) |
| The issue this closes | `C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md` § T6 (P3 section) |
| Demonstration module (endpoint layer) | `C:\Users\localuser\dev\evertold\backend\tests\test_admin_prompts.py` |
| The pure validator the matrix belongs on | `evertold.api.schemas.prompts._strip_required_text` (`backend/src/evertold/api/schemas/prompts.py:61-71`) |
| The models that bind it | `PromptComposeIn` (`:74`), `ViewerAskIn` (`:86`), `PromptPreviewIn` (`:181`), `FanoutComposeIn` (`:234`) |
| Endpoint under test | `compose_journal_prompt` (`backend/src/evertold/api/admin.py:855-871`), guarded by `StewardDep` |
| Pure-test conventions to mirror | `backend/tests/test_agemath.py` (module docstring, direct import, no fixtures) |
| Auth-refusal test pattern to copy | `test_api_admin_fanout_rejects_non_steward` (`backend/tests/test_admin_prompts.py:318-334`) |
| Factory helpers | `backend/tests/factories.py` — `steward_client`, `login_as`, `make_person`, `make_grant`, `make_journal` |

## Approach

The compose-validation cluster in `test_admin_prompts.py` is the cleanest instance of the T6
shape in the tree: **13 of the module's 40 tests** hold a `client` + `app_db` fixture in order
to assert on a Pydantic validator that needs no database at all. `PromptComposeIn` is the pure
function — `PromptComposeIn.model_validate({"text": ...})` reaches every one of those cells
with no HTTP round-trip, no SQLite file and no Steward bootstrap.

Eleven of the thirteen relocate to a new pure module `backend/tests/test_schemas_prompts.py`.
Two deliberately stay at the endpoint, and *which two* is the whole point of the rule:

- `test_compose_strips_surrounding_whitespace` stays, because it asserts the stripped value
  comes back in the response body — that is a **wiring** assertion (the validator is actually
  bound to the route, and the stripped value survives the service into `PromptOut`). It is
  exactly the "a correct validator that is never called" bug class the rule names, and a
  pure-schema test cannot catch it.
- `test_compose_rejects_blank_text` stays as the single validation-rejection representative.

The demonstration also *adds* endpoint coverage rather than only removing it: `compose_journal_prompt`
is `StewardDep`-guarded but has **no authorisation-refusal test** today (the list route and the
fanout route each have one; compose does not). Under "one representative test per branch" that
branch is missing, so the module ends with a branch it did not have before. This is the
strongest available answer to the risk T6 itself names — that the rule reads as permission to
thin endpoint coverage.

Rejected: retro-fitting the other fixture-backed matrices found during exploration
(`test_prompt_visibility.py`'s 9-cell hashable-type matrix, `test_search_api.py`'s FTS-operator
matrices, `test_import_reader.py`'s identity combinatorics). T6 is explicit that this is not a
retro-fit — the rule applies to the next module touched, and one worked example is the
deliverable.

### One tension to state, not to resolve silently

The user-global CLAUDE.md says *"Never restate a global rule in a project file"*, and the
layering rule already lives in `~/.claude/agents/qa-boundary-tester.md` § Admission test. The
addition is still justified, and the wording in Step 1 is chosen to make the justification
visible: the agent definition binds **the QA agent only**, whereas `CLAUDE.md` § Workflow binds
**`/implement-plan` Step 4 and any test written by hand** — the layers where most tests in this
repo are actually born. It is a different audience, not a restatement.

The budget is genuinely tight: `CLAUDE.md` is **90 lines / 5437 bytes** against the ~150 line /
~6 KB cap. The Step 1 text is 7 lines / 582 bytes, landing the file at **97 lines / 6019
bytes** — inside the cap with ~125 bytes of headroom. If Step 1's byte check comes out over
6144, cut the parenthetical `(a correct validator that is never called, a schema that silently
drops a field)` down to `(a validator never called, a dropped field)` rather than cutting the
anti-pattern sentence — the anti-pattern is the part T6 specifically asked not to be a bare
preference.

## Implementation Steps

**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — Add the layering rule to `CLAUDE.md` § Workflow

**Model:** sonnet — verbatim text supplied, but it needs a byte-cap check and a judged trim if it fails.

File: `C:\Users\localuser\dev\evertold\CLAUDE.md`.

Insert the following bullet in § Workflow, **immediately after** the existing `` `QA mode:` ``
bullet (which currently ends `...  `race` shared state, `review` docs/config.`) and before the
`Keep README.md, .env.example, and docs/ current` bullet. It reads as the natural continuation
of the QA-mode bullet, which is the other half of the same handoff:

```markdown
- **Test layering.** Exhaustive boundary cells belong on the pure function or Pydantic
  model, with no `client`/`db_session` fixture; the endpoint keeps *one* representative test
  per branch — validation rejection, authorisation refusal, success. This is not permission
  to thin endpoint coverage: endpoint tests catch wiring a pure test cannot (a correct
  validator that is never called, a schema that silently drops a field), so every branch
  keeps its case. Anti-pattern: a 7-cell whitespace `parametrize` behind `client`.
  Measurements: `docs/TEST-PERFORMANCE.md` §T6.
```

Then verify the budget:

```bash
cd /c/Users/localuser/dev/evertold && wc -l -c CLAUDE.md
```

Expected: **97 lines, 6019 bytes**. If bytes exceed 6144, apply the trim named in the Approach
section above and re-check. Do not remove any existing bullet to make room.

### Step 2 — Create the pure-schema test module

**Model:** sonnet — a new file modelled on a named analogous pattern (`tests/test_agemath.py`).

Create `C:\Users\localuser\dev\evertold\backend\tests\test_schemas_prompts.py`. No fixtures of any
kind — no `client`, `app_db`, `db_session`, `tmp_path`. Imports only:

```python
import pytest
from pydantic import ValidationError

from evertold.api.schemas.prompts import (
    FanoutComposeIn,
    PromptComposeIn,
    PromptPreviewIn,
    ViewerAskIn,
)
```

Module docstring must say *why the module exists*, in this repo's voice — something like: the
composer inputs share one text rule (`_strip_required_text` plus a 1–280 bound), the rule is
pure, and these are its exhaustive cells; the endpoint keeps one case per branch, see
`docs/TEST-PERFORMANCE.md` §T6.

Write these tests (contents relocated from `test_admin_prompts.py`, with the `client.post(...)`
round-trip replaced by `PromptComposeIn.model_validate({"text": ...})`):

1. `test_compose_in_rejects_text_past_the_cap` — `"q" * 281` raises `ValidationError`.
2. `test_compose_in_accepts_text_at_exactly_the_cap` — `"q" * 280` validates, `len(...text) == 280`. **Carry over the existing docstring** explaining the `max_length=280` off-by-one it protects.
3. `test_compose_in_accepts_a_single_character` — `"q"` validates. **Carry over its `min_length=1` docstring.**
4. `test_compose_in_rejects_every_flavour_of_whitespace_only_text` — `@pytest.mark.parametrize("blank", [...])` with all **seven** cells copied verbatim from `test_admin_prompts.py:208-219`, comments included (`" "` NBSP with its "Python's `str.strip()` treats it as whitespace, unlike JS `trim()`" note, `"\u3000"` ideographic space, `"\u2028"` line separator, `"\t\n\r"`, `" "`, `"   "`, `"   \u3000  "`). Each raises `ValidationError`.
5. `test_compose_in_accepts_a_zero_width_space_as_visible_text` — `"\u200b"` validates and round-trips unchanged. **Carry its full docstring over verbatim.** It documents a real gap in the blank guard; it is being relocated, not deleted, and its docstring is the only record of why it exists.
6. `test_compose_in_strips_surrounding_whitespace` — `"  Tell me about Nan.  "` → `"Tell me about Nan."`. This one is *duplicated* down rather than moved: the endpoint copy stays (Step 3) because it asserts the wiring; this copy asserts the function.
7. `test_every_composer_input_shares_the_text_rule` — `@pytest.mark.parametrize("model, field", [(PromptComposeIn, "text"), (ViewerAskIn, "text"), (PromptPreviewIn, "template_text"), (FanoutComposeIn, "template_text")])`; for each, assert `"   "` raises `ValidationError` and `"  ok  "` validates to `"ok"` on that field. This is the one genuinely new assertion: `_strip_required_text` is bound to four models by hand (`prompts.py:83, 101, 190, 241`) and a fifth composer added without the `field_validator` line would otherwise ship silently. 4 cells.

Naming follows the repo convention `test_<function>_<condition>_<expected>`. Double quotes,
full type hints on every test signature (`-> None`, `blank: str`, etc.), Ruff-clean at
`line-length = 100`.

Do **not** add a `pytest.mark.ops` or `pytest.mark.slow` marker — this module shells out to
nothing and is not a durations outlier, so `test_pytest_markers.py`'s
`test_every_subprocess_module_is_classified` will not see it.

### Step 3 — Thin `test_admin_prompts.py` to one test per branch, and add the missing branch

**Model:** sonnet — deletions are mechanical, but the retained/added set is the point of the demonstration.

File: `C:\Users\localuser\dev\evertold\backend\tests\test_admin_prompts.py`.

**Delete** these five test functions (11 collected tests) — every cell now lives in Step 2's
module:

| Line (current) | Function | Cells |
|---|---|---|
| 176 | `test_compose_rejects_text_past_the_cap` | 1 |
| 185 | `test_compose_accepts_text_at_exactly_the_cap` | 1 |
| 197 | `test_compose_accepts_a_single_character` | 1 |
| 208–230 | `test_compose_rejects_every_flavour_of_whitespace_only_text` (+ its `@pytest.mark.parametrize`) | 7 |
| 231–248 | `test_compose_accepts_a_zero_width_space_as_visible_text` | 1 |

**Keep unchanged**: `test_compose_strips_surrounding_whitespace` (:154) — the wiring case — and
`test_compose_rejects_blank_text` (:165) — the validation-rejection representative. Keep every
other test in the module untouched: the listing tests, `test_compose_adds_a_custom_pile_prompt_authored_by_the_steward`,
`test_compose_appends_to_the_bottom_of_the_custom_pile`, `test_compose_for_an_unknown_journal_is_404`,
and the whole fanout / reorder / retire / cadence sections.

**Add** the missing authorisation-refusal branch, immediately after
`test_compose_rejects_blank_text`, modelled exactly on `test_api_admin_fanout_rejects_non_steward`
(`:318`):

```python
def test_compose_rejects_a_non_steward(client: TestClient, app_db: Session) -> None:
    """The composing route is `StewardDep`-guarded like the listing and fan-out routes, but
    had no test saying so. Under the layering rule the endpoint keeps one case per branch —
    validation rejection, authorisation refusal, success — and this was the missing one."""
    steward_client(client)
    grandma, journal = _journaler_with_journal(app_db)
    login_as(client, app_db, grandma)

    response = client.post(
        f"/api/admin/journals/{journal.id}/prompts", json={"text": "Tell me about Nan."}
    )

    assert response.status_code == 403
```

Add a short comment above the retained pair recording where the matrix went, so the next
reader does not "restore" it — one line, e.g.:
`# Exhaustive text-validation cells live in test_schemas_prompts.py (docs/TEST-PERFORMANCE.md §T6);`
`# what stays here is one case per branch, including the strip case that proves the validator is wired.`

Do not touch any import — `pytest` is still used elsewhere in the module (verify before
removing anything; if `pytest` becomes unused, Ruff F401 will say so in verification).

### Step 4 — Measure, then close T6 in `docs/TEST-PERFORMANCE.md`

**Model:** sonnet — the numbers must be measured and transcribed, not estimated.

First measure, in this order, and record the exact output of each:

```bash
cd /c/Users/localuser/dev/evertold/backend
uv run pytest tests/test_admin_prompts.py -q -p no:randomly
uv run pytest tests/test_schemas_prompts.py -q -p no:randomly
uv run pytest tests/test_admin_prompts.py tests/test_schemas_prompts.py -q -p no:randomly
```

Expected shape (do **not** write these into the doc — write what you measure): 40 → 30 tests
in `test_admin_prompts.py`, ~5.7s; ~16 collected in `test_schemas_prompts.py`, well under 1s;
combined test count 46 against a before of 40, with combined wall-clock below the 7.55s before.
Note that the count *rises* while the runtime falls — say so, because it is the evidence that
this was a relocation plus a coverage gain, not a deletion.

Then edit `C:\Users\localuser\dev\evertold\docs\TEST-PERFORMANCE.md`, § P3, item T6:

1. Change the heading to `### T6. ~~Boundary tests hold a database fixture when the boundary is a pure function~~ — RESOLVED 2026-09-08`, matching the strikethrough-plus-date form T1/T3/T4 already use.
2. Replace the existing `> **Policy half resolved 2026-09-05.**` block with a full resolution block that keeps the 2026-09-05 agent-definition sentence and adds: the `CLAUDE.md` § Workflow rule (Step 1); the demonstration module, naming `test_admin_prompts.py` → `test_schemas_prompts.py`, which two endpoint tests stayed and why (the strip case is the wiring case), and the authorisation-refusal branch that was **added**; and the before/after table below.
3. **Correct the stale numbers in the body**, do not leave them standing. The body currently says "460–970ms/test" and "40–70x". Add a sentence stating that T1 landed between the diagnosis and the fix, that a re-measurement on 2026-09-08 puts `test_admin_prompts.py` at 189ms/test against `test_agemath.py`'s ~24ms/test, and that the argument therefore rests on the surviving **~8–14x ratio** rather than the pre-T1 absolutes. Keep the original figures visible as the record of what was diagnosed — this document's convention is to keep the analysis, not overwrite it.
4. Add the before/after table with your measured values:

   | Module | Before | After |
   |---|---|---|
   | `tests/test_admin_prompts.py` | 40 tests, 7.55s | *measured* |
   | `tests/test_schemas_prompts.py` | — | *measured* |
   | both, combined | 40 tests, 7.55s | *measured* |

5. Keep the `> **plan-feature prompt**` block that follows — every resolved item in this
   document keeps its prompt as the record of what was asked.
6. Leave `Next issue number: T7` alone; T6 is being closed, not renumbered.
7. In § Sequencing, the line "T6 is a standing policy change with no deadline" is now false —
   update it to say T6 landed 2026-09-08 (rule in `CLAUDE.md` § Workflow, demonstrated on
   `test_admin_prompts.py`), the same way the section already handles T4 and T5.
8. In § Deliberately not doing, the bullet "T6 changes where new tests are written, not how
   many" is still true and stays — but it is now also demonstrably true, so append that the
   demonstration raised the module's test count from 40 to 46 while cutting its runtime.

Do not touch `docs/BACKLOG.md`.

## Tests

The changed artefacts here *are* tests, so the table below is the relocated/added set. Shared
fixture file for the endpoint layer: `backend/tests/conftest.py` (`client`, `app_db`) with
helpers from `backend/tests/factories.py`. Step 2's module deliberately uses **no** fixture file.

| Test | Setup | Expected |
|---|---|---|
| `test_schemas_prompts.py::test_compose_in_accepts_text_at_exactly_the_cap` | none — `PromptComposeIn.model_validate({"text": "q" * 280})` | validates; `.text` is 280 chars (happy path, upper boundary) |
| `test_schemas_prompts.py::test_compose_in_rejects_text_past_the_cap` | none — `"q" * 281` | raises `ValidationError` (edge: cap + 1) |
| `test_schemas_prompts.py::test_compose_in_accepts_a_single_character` | none — `"q"` | validates (edge: `min_length` lower boundary) |
| `test_schemas_prompts.py::test_compose_in_rejects_every_flavour_of_whitespace_only_text` | none — 7 parametrized blanks incl. NBSP, U+3000, U+2028 | each raises `ValidationError` (the relocated matrix) |
| `test_schemas_prompts.py::test_compose_in_accepts_a_zero_width_space_as_visible_text` | none — `"\u200b"` | validates unchanged (edge: known gap, documented, relocated not deleted) |
| `test_schemas_prompts.py::test_compose_in_strips_surrounding_whitespace` | none — `"  Tell me about Nan.  "` | `.text == "Tell me about Nan."` |
| `test_schemas_prompts.py::test_every_composer_input_shares_the_text_rule` | none — 4 parametrized `(model, field)` pairs | `"   "` rejected and `"  ok  "` → `"ok"` on each; catches a fifth composer that forgets the `field_validator` line |
| `test_admin_prompts.py::test_compose_strips_surrounding_whitespace` (retained) | `client`, `app_db`; `steward_client` + `_journaler_with_journal` | response `template_text == "Tell me about Nan."` — proves the validator is bound to the route and the value survives into `PromptOut` |
| `test_admin_prompts.py::test_compose_rejects_blank_text` (retained) | same | 422 for `"   "` and `""` — the validation-rejection branch |
| `test_admin_prompts.py::test_compose_rejects_a_non_steward` (**new**) | `client`, `app_db`; bootstrap a Steward, then `login_as` the Journaler | 403 — the authorisation-refusal branch, absent before this change |

Coverage check before declaring done: every branch asserted by the five deleted functions must
be asserted by a Step 2 test with the same input value. Diff the two files side by side; a cell
that exists in neither is a regression, not a saving.

## Verification

Run from the repo root unless noted. Per `CLAUDE.md` § Workflow this change touches no
`scripts/`, `ops/`, `docker-compose*.yml` or deploy config, so `just test-api-ops` is not
required; it touches no shared layout, bottom bar, `app.css`/Tailwind config or
`src/lib/shell/`, so `just test-matrix-fast` is not required either.

```bash
# the two modules this plan touches, plus the marker guard that watches new test modules
cd /c/Users/localuser/dev/evertold/backend
uv run pytest tests/test_admin_prompts.py tests/test_schemas_prompts.py tests/test_pytest_markers.py -q -p no:randomly
uv run ruff check tests/test_admin_prompts.py tests/test_schemas_prompts.py
uv run ruff format --check tests/test_admin_prompts.py tests/test_schemas_prompts.py
```

```bash
# the fast tier, once, from the repo root (per CLAUDE.md: /implement-plan runs this exactly
# once per phase, in Step 5b after the qa-boundary-tester handoff)
cd /c/Users/localuser/dev/evertold
just check-fast
```

Manual checks, all cheap:

- `wc -l -c CLAUDE.md` — ≤ 150 lines and ≤ 6144 bytes (expected 97 / 6019).
- `git diff --stat docs/BACKLOG.md` — empty. Item 18 and every race-reproduction test are out
  of scope by instruction.
- `git diff --stat backend/src/` — empty. This plan changes no production code; if a
  production file appears in the diff, something was misread.
- Confirm the before/after numbers written into `docs/TEST-PERFORMANCE.md` §T6 are the ones
  actually printed by Step 4's commands, not the estimates in this plan.

**QA handoff mode:** `review`. The change is test relocation plus two documentation edits —
there is no new production behaviour for `unit`, `wiring` or `race` to probe, and the one new
endpoint test is itself the missing wiring branch. Ask the agent for a gap list against the
deleted-vs-relocated cell diff rather than for new tests.
