# Plan: One Person, More Than One Role — Phase 3: Give an existing person a journal

## Notes for future plans (from phase 2)

- The journal + starter-audience extraction this phase plans to do (§"Approach": pull it out of
  `create_journaler` into `create_journal_for(session, person, ...)`) **already exists** —
  phase 2 needed the same block for its dev-only `create_steward_with_journal` seed helper and
  extracted it first, as `_create_journal_with_starter_audience` in
  `backend/src/evertold/people/service.py` (currently lines 126-148; `create_journaler` now
  calls it at line ~150). It's underscore-prefixed (private/dev-only caller only, so far) —
  this phase's new route needs it too, so drop the underscore and use its existing name/shape
  rather than re-extracting a second copy. Its signature is
  `(session, *, journaler_person_id, display_name, journal_title) -> Journal`.
- The `backend/src/evertold/people/service.py:102-132` line reference above (this file's own
  "Critical Reference Files" table) is stale — phase 2 added `_create_journal_with_starter_audience`
  and `create_steward_with_journal` above `create_journaler`, shifting everything below. Look up
  the current line numbers rather than trusting the ones already written into this plan.
- `frontend/src/routes/login/+page.svelte` no longer hardcodes `goto('/admin')` after login —
  phase 2 routed it through `decideLandingRoute(person, journals)` so a Steward's chosen
  `default_surface` wins on the password-login path too, not just on a `/` boot. If this phase's
  claim-role fix changes how a Steward's own journal is created, double-check the login
  redirect still lands them correctly afterward.

## Phase Context

Phase 3 of 4. Phases 1 and 2 made the backend's picture of a person honest and let a Steward
who writes actually reach the Journaler shell — but there is still no way to *create* that
journal. `POST /admin/people/journaler` (`backend/src/evertold/api/admin.py:191`) always calls
`people_service.create_journaler`, which always makes a **new** `Person`.

This phase splits journal creation out of person creation, adds
`POST /admin/people/{person_id}/journal` behind a button on the person page, and fixes the
claim greeting: `api/auth.py::claim` returns `role = "steward"` whenever `person.is_steward`,
so a Steward redeeming a *claim*-purpose link on their own journal is greeted as an
administrator on the first screen they ever see.

Run this after `multi-role-people-phase-02.md` is complete and all its tests pass.
Strategy index: `plans/multi-role-people/strategy-multi-role-people.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The journal + starter-audience + default-audience block to extract | `backend/src/evertold/people/service.py:102-132` (`create_journaler`) |
| The person shape the new route returns | `backend/src/evertold/api/admin.py::_admin_person_out` (rewritten in phase 1) |
| Link issuing + the one-time-URL response | `backend/src/evertold/auth/links.py::issue_link`, `api/admin.py::_issued_link_out` |
| Which journal a claim link is about | `backend/src/evertold/api/auth.py:233` (`_journal_for_claim`) |
| The role branch to fix | `backend/src/evertold/api/auth.py:298-303` |
| Claim page phases and greetings | `frontend/src/routes/join/+page.svelte`, `strings.join.*` |
| Domain exception → HTTP mapping | `backend/src/evertold/main.py:49` (`_ERROR_MAP`) |
| Existing claim coverage | `backend/tests/test_claim_api.py`, `frontend/e2e/auth.spec.ts` |
| Create-flow UI precedent (`holdIssued` → navigate → show the one-time link) | `frontend/src/routes/admin/+page.svelte:40-44`, `frontend/src/lib/admin/issued.svelte.ts` |

## Approach

`create_journaler` today does two things in one transaction: make a `Person`, and make that
person a journal with a starter audience set as its default. Only the second half is new work,
so it is extracted to `create_journal_for(session, person, ...)` and `create_journaler` calls
it — one journal-creation path, not two (CLAUDE.md: zero code duplication). The starter
audience matters: without it `journal.default_audience_id` is null and every `standing` entry
is visible to nobody, which is the failure `create_journaler`'s own docstring already names.

The route refuses 409 when the person already writes a journal. Multi-journal-per-person is
`FUTURE-IDEAS.md` item 16 (multi-journaler collaboration) and nothing downstream is built for
it — `journals/service.py::list_journals` would return two, `frontend/src/lib/journaler/ownJournal.ts`
picks one, and `CachedAuth.journal_id` is singular. Refusing is honest; half-supporting it is
not.

The claim fix derives `role` from **what the link is for**, not from `person.is_steward`. A
`claim`-purpose link exists because somebody is about to write; the only reason to greet a
claimer as a Steward is that they have no journal to be greeted about. So: a claim link with a
journal → `"journaler"`; a claim link with no journal → `"steward"` if they are one, else
`"journaler"` (unchanged for the ordinary elder); an invite link → `"viewer"`.

Considered and rejected: reusing `POST /admin/people/journaler` with an optional `person_id`
(one route, two very different transactions, and the 201-with-a-new-Person contract is what
`routes/admin/+page.svelte` reads); creating the journal implicitly when a Steward first opens
`/home` (a side effect on a GET, and it would fire for a Steward who simply mistyped a URL).

## Implementation Steps

### Step 1 — Extract journal creation

**Model:** sonnet — a refactor with an exact before/after, and `test_admin_api.py`'s existing
`create_journaler` coverage is the backstop that the extraction changed nothing.

Modify `backend/src/evertold/people/service.py`.

Add beside the other domain exceptions:

```python
class AlreadyWritesError(Exception):
    """Refusing to give somebody a second journal of their own."""
```

Replace `create_journaler` (lines 102-132) with:

```python
def create_journal_for(
    session: Session,
    person: Person,
    *,
    journal_title: str | None = None,
) -> Journal:
    """Give an existing person a journal of their own, with a starter audience.

    Flushes but does **not** commit: the caller owns the transaction, because
    `create_journaler` needs the person and the journal to land together or not at all.

    The starter audience is set as the journal's default so the journal is never in the
    "standing entries visible to nobody" state a null default produces — see
    `journals/visibility.py::visible_entry_filter`, whose `in_default_audience` join simply
    stops matching.

    Refuses a second journal (`AlreadyWritesError`). One person writing two journals is
    `FUTURE-IDEAS.md` item 16 and nothing downstream is built for it: `list_journals` would
    return two, `ownJournal.ts` picks one, and `CachedAuth.journal_id` is a single id.
    """
    existing = session.execute(
        sa.select(Journal.id).where(Journal.journaler_person_id == person.id)
    ).scalar_one_or_none()
    if existing is not None:
        raise AlreadyWritesError(f"{person.display_name} already has a journal.")

    journal = Journal(
        journaler_person_id=person.id,
        title=journal_title or f"{person.display_name}'s journal",
    )
    session.add(journal)
    session.flush()

    audience = Audience(journal_id=journal.id, name=_STARTER_AUDIENCE_NAME)
    session.add(audience)
    session.flush()
    journal.default_audience_id = audience.id
    session.flush()
    return journal


def create_journaler(
    session: Session,
    *,
    display_name: str,
    email: str | None = None,
    journal_title: str | None = None,
) -> tuple[Person, Journal]:
    """Create a Journaler, their journal, and a starter audience, in one transaction."""
    person = Person(display_name=display_name, email=email)
    session.add(person)
    session.flush()

    journal = create_journal_for(session, person, journal_title=journal_title)

    session.commit()
    logger.info("Created journaler %s with journal %s", person.id, journal.id)
    return person, journal


def give_journal(
    session: Session, *, person_id: str, journal_title: str | None = None
) -> Journal:
    """The admin action: a journal for somebody who already exists. Commits."""
    person = get_person(session, person_id)
    journal = create_journal_for(session, person, journal_title=journal_title)
    session.commit()
    logger.info("Gave person %s a journal of their own: %s", person_id, journal.id)
    return journal
```

### Step 2 — Route and schema

**Model:** sonnet — one route on the Steward-guarded router, modelled on `create_journaler`.

1. `backend/src/evertold/api/schemas.py` — add after `NewViewerIn` (line 270):

```python
class GiveJournalIn(BaseModel):
    """Give somebody who already exists a journal of their own.

    `journal_title` is optional; omitted, the service names it after them, exactly as
    `POST /admin/people/journaler` does for a brand-new Journaler.
    """

    journal_title: str | None = Field(default=None, max_length=200)
```

2. `backend/src/evertold/api/admin.py` — add `GiveJournalIn` to the schema imports, and add
   the route directly after `create_viewer` (before the grants routes added by
   `plans/journal-grants/`):

```python
@router.post("/people/{person_id}/journal", status_code=status.HTTP_201_CREATED)
def give_person_journal(
    person_id: str, payload: GiveJournalIn, current: StewardDep, db: DbDep
) -> NewPersonOut:
    """Give somebody who already exists a journal of their own.

    `POST /people/journaler` always makes a **new** `Person`, so there was no way to create a
    journal *for* the Steward — `FUTURE-IDEAS.md` item 1's first scenario, and the reason a
    Steward who wanted to write had to be invented twice as two people.

    Issues a fresh **claim** link along with it, like `create_journaler` does: a journal
    nobody has a link to is a journal nobody can open, and re-issuing later is the same
    action anyway.
    """
    person = service.get_person(db, person_id)
    service.give_journal(db, person_id=person.id, journal_title=payload.journal_title)
    issued = issue_link(db, person=person, purpose=LinkPurpose.claim, created_by=current.person)
    logger.info("Steward %s gave person %s a journal", current.person.id, person_id)
    return NewPersonOut(person=_admin_person_out(db, person), link=_issued_link_out(issued))
```

3. `backend/src/evertold/main.py` — add `AlreadyWritesError` to the `people.service` import
   block and to `_ERROR_MAP`:

```python
    (AlreadyWritesError, 409, "They already have a journal."),
```

### Step 3 — The claim greeting

**Model:** opus — the auth path, and the greeting is the first screen an elder ever sees.
A wrong branch here either mislabels an elder or hands a Viewer a journaler's welcome.

Modify `backend/src/evertold/api/auth.py`. Replace the role branch (lines 298-303) with:

```python
    # Derived from what the *link* is for, not from what the person is. A `claim` link exists
    # because somebody is about to write, and returning "steward" for a Steward who also
    # writes greeted them as an administrator on the first screen they ever saw — the concrete
    # symptom `FUTURE-IDEAS.md` item 1 names.
    #
    # The one case where being a Steward still decides it is a claim link with no journal
    # behind it: that is the Steward's own device link, and there is nothing to write.
    if not is_journaler:
        role = "viewer"
    elif journal is None and person.is_steward:
        role = "steward"
    else:
        role = "journaler"
```

`is_journaler` (`token.purpose is LinkPurpose.claim`) and `journal`
(`_journal_for_claim(db, token, person)`) are both already in scope above this block.

### Step 4 — The admin action

**Model:** sonnet — one API function, copy, and a button on an existing page reusing the
established `holdIssued` → navigate → show-the-link flow.

1. `frontend/src/lib/api/admin.ts`:

```ts
/**
 * Give somebody who already exists a journal of their own — the Steward who also writes.
 *
 * Returns the same `NewPerson` shape the two create flows return, one-time link included, so
 * the caller can hand it to `holdIssued` exactly as `routes/admin/+page.svelte` does.
 */
export function giveJournal(personId: string, journalTitle?: string): Promise<NewPerson> {
	return request<NewPerson>(`/admin/people/${personId}/journal`, {
		method: 'POST',
		body: journalTitle ? { journal_title: journalTitle } : {}
	});
}
```

2. `frontend/src/lib/strings.ts`, inside `admin:`:

```ts
		giveJournalHeading: 'A journal of their own',
		giveJournalExplain: (name: string) =>
			`${name} looks after everyone else here. They can also keep a journal of their own.`,
		giveJournal: 'Give them a journal',
		giveJournalWorking: 'Setting it up…',
		giveJournalHas: (name: string) => `${name} already has a journal.`,
```

3. `frontend/src/routes/admin/people/[id]/+page.svelte` — a section that renders only when the
   person writes nothing yet (`!writesAJournal`), placed above the grants section:

```svelte
	{#if person && !writesAJournal}
		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.admin.giveJournalHeading}</h2>
			<p class="text-neutral-700">{strings.admin.giveJournalExplain(person.display_name)}</p>
			<button
				class="min-h-touch-lg w-full rounded-xl border border-neutral-400 text-lg disabled:opacity-60"
				onclick={makeJournal}
				disabled={makingJournal}
				data-testid="person-give-journal"
			>
				{makingJournal ? strings.admin.giveJournalWorking : strings.admin.giveJournal}
			</button>
		</section>
	{/if}
```

with, in the script block:

```ts
	let makingJournal = $state(false);

	const writesAJournal = $derived(
		person?.journals.some((entry) => entry.relation === 'writes') ?? false
	);

	/**
	 * The new journal comes with a fresh claim link, and this page is already the screen that
	 * shows a one-time link — so it is shown in place rather than round-tripped through
	 * `holdIssued`, which exists for the *other* screen navigating here.
	 */
	async function makeJournal() {
		makingJournal = true;
		error = '';
		try {
			const result = await giveJournal(personId);
			person = result.person;
			showIssued(result.link);
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			makingJournal = false;
		}
	}
```

Note the ordering: `showIssued` before `refresh()`, and `refresh()` must not clear `fresh` —
it does not today, so no change is needed, but a reordering here would destroy the one-time
URL, which the file's own opening comment warns about.

### Step 5 — Backend tests

**Model:** haiku — every case, setup and expectation is in the table below.

Create `backend/tests/test_admin_person_journal.py`; extend `backend/tests/test_claim_api.py`
with the greeting cases.

### Step 6 — e2e

**Model:** sonnet — extends the multi-role spec through a claim redemption.

Extend `frontend/e2e/multi-role.spec.ts` (created in phase 2) with the journal-creation and
greeting flow, using `frontend/e2e/steward.ts` and the claim helper `frontend/e2e/auth.spec.ts`
already uses.

## Tests

Fixtures: `backend/tests/conftest.py`; factories from `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_give_journal_creates_journal_and_starter_audience` | Steward S with no journal | `POST /api/admin/people/{S}/journal` → 201; a `Journal` with `journaler_person_id = S`; an `Audience` named "Family"; `journal.default_audience_id` is that audience |
| `test_give_journal_issues_a_claim_link` | As above | Response `link.purpose == "claim"` and `link.url` is present exactly once |
| `test_give_journal_titles_it_after_them` | Steward named "Sam" | `journal.title == "Sam's journal"` |
| `test_give_journal_accepts_a_title` | — | `{"journal_title": "The Kitchen Table"}` → that title |
| `test_give_journal_refuses_a_second` | Person who already writes one | 409, detail "They already have a journal.", still exactly one `Journal` row |
| `test_give_journal_updates_the_person_shape` | Steward S | Response `person.roles == ["journaler", "steward"]`, one `journals` entry with `relation == "writes"` |
| `test_give_journal_requires_steward` | Signed in as a Journaler | 403 |
| `test_give_journal_unknown_person` | — | 404 |
| `test_create_journaler_unchanged` (existing, `test_admin_api.py`) | — | Still creates person + journal + starter default audience — the extraction's backstop |
| `test_claim_greets_a_steward_who_writes_as_a_journaler` | Steward with a journal, claim-purpose link | `ClaimOut.role == "journaler"` |
| `test_claim_greets_a_bare_steward_as_a_steward` | Steward with no journal, claim-purpose link | `ClaimOut.role == "steward"` |
| `test_claim_greets_an_ordinary_journaler_unchanged` | Non-steward Journaler, claim link | `"journaler"` — the existing behaviour |
| `test_claim_greets_an_invite_as_a_viewer` | Invite link, even for a Steward | `"viewer"` — being a Steward must not hijack an invite's greeting |
| `test_claim_journal_title_for_a_steward_who_writes` | Steward with a journal | `journal_title` is their journal's title, not the `"your journal"` fallback |

e2e (`frontend/e2e/multi-role.spec.ts`):

| Test name | Setup | Expected result |
|---|---|---|
| `a Steward gives themself a journal and claims it` | Steward, no journal | `person-give-journal` → the one-time `link-url` appears; opening it in a fresh context shows `join-greeting` with the **journaler** copy, and lands on `/home` |
| `the button disappears once they write one` | After the above | Reloading `/admin/people/<id>` shows no `person-give-journal` |

## Verification

```powershell
cd backend; uv run pytest tests/test_admin_person_journal.py tests/test_claim_api.py -x -q
cd backend; uv run pytest tests/test_admin_api.py tests/test_auth.py tests/test_links.py tests/test_demo_seed.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit -- src/lib/admin
cd frontend; npx playwright test e2e/multi-role.spec.ts e2e/auth.spec.ts e2e/onboarding-drill.spec.ts
```

`test_demo_seed.py` and `onboarding-drill.spec.ts` are in the list because both build a family
through `create_journaler`; they are what proves the extraction in step 1 changed nothing.
