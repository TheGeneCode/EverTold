# Plan: A Viewer Promoted to Journaler — Phase 1: The Steward's screen

## Phase Context

Phase 1 of 3. `plans/complete/15 - multi-role-people/` built the promotion mechanism —
`POST /admin/people/{person_id}/journal` and the "A journal of their own" control on the admin
person page — for the Steward who also writes, and never revisited it for the other two people
who can reach it: a Viewer, and somebody who holds nothing yet.

This phase makes that screen tell the truth about whoever is on it, and stops it minting a
one-time credential for a person who is already signed in on their own phone.

Run this first; it shares no file with `viewer-becomes-journaler-phase-02.md`, so the two may
run in either order. Strategy index:
`plans/viewer-becomes-journaler/strategy-viewer-becomes-journaler.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The promotion transaction | `backend/src/evertold/people/service.py::give_journal` (currently line 275) |
| Device query shape to mirror | `backend/src/evertold/people/service.py::list_devices` (currently line 708) |
| The "live device" definition already in use | `backend/src/evertold/people/service.py::removal_impact`'s `device_count` (currently line 654) |
| The route to change | `backend/src/evertold/api/admin.py::give_person_journal` |
| Response schemas | `backend/src/evertold/api/schemas.py` — `NewPersonOut` (line 267), `IssuedLinkOut` (line 254), `AdminPersonOut` (line 163) |
| Pure-helper precedent (API shapes → elder-facing sentences, unit-tested apart from the page) | `frontend/src/lib/admin/removal.ts` + `frontend/src/lib/admin/removal.test.ts` |
| The screen | `frontend/src/routes/admin/people/[id]/+page.svelte` — promotion section at line 365, `makeJournal` at line 214, `showIssued` at line 196, `refresh()` populating `devices`/`person`/`impact` at line 95 |
| API client | `frontend/src/lib/api/admin.ts` — `NewPerson` (line 60), `AdminDevice` (line 67), `giveJournal` (line 155) |
| Copy | `frontend/src/lib/strings.ts` — `admin.giveJournal*` block, lines 206–211 |
| Existing coverage that this phase rewrites | `backend/tests/test_admin_person_journal.py` |

## Approach

Two independent corrections to the same screen.

**Which sentence.** `strings.admin.giveJournalExplain` says "`{name}` looks after everyone else
here" — true of a Steward, false of the Viewer and of the person holding nothing, both of whom
also reach this control (its condition is `!writesAJournal`). `AdminPersonOut.roles` already
carries exactly the fact needed, so the branch is three sentences chosen by a pure function in
`$lib/admin/promotion.ts`, testable without mounting the page — the shape `removal.ts` set.

**Whether to mint a link.** The route issues a claim link unconditionally. For somebody already
signed in on their own device that is a live credential the Steward has no reason to send, and
sending it is what produces the duplicate device session phase 2 exists to stop. So: mint only
when the person has no live device session, and say plainly which case this is *before* the
Steward taps, not after.

The nullable link goes on a **new** `GivenJournalOut`, not by loosening `NewPersonOut.link` —
`NewPersonOut` is the create-flow contract, and `routes/admin/+page.svelte::created` hands its
link straight to `holdIssued(personId, link)`, which cannot take a null. The two create flows
always mint; only promotion sometimes doesn't. Considered and rejected: a `?link=false` query
flag (the caller would be guessing at a fact the server already knows), and never issuing on
promotion at all (a brand-new-device Journaler would need two Steward actions).

Third, smaller: `give_journal`'s `default_surface = "journal"` side effect is currently guarded
by `person.is_steward`. The guard is dropped (the `default_surface is None` half stays). The
destination is unchanged for everyone else — `landingRouteFor`'s cascade already sends anyone
with `has_own_journal` to `/home` — but the surface picker then shows "Their own journal"
selected instead of "Work it out for them", which is the difference between a choice the family
can see and change and an invisible cascade side effect.

## Implementation Steps

### Step 1 — `has_live_device`, and widen the surface default

**Model:** sonnet — two small, exactly-specified edits in one file, with named tests as backstop.

Modify `backend/src/evertold/people/service.py`.

**(a)** Add directly above `list_devices` (currently line 708). `DeviceSession` and `sa` are
already imported in this module.

```python
def has_live_device(session: Session, person_id: str) -> bool:
    """Whether this person can already open Evertold on a device of their own.

    "Live" is `revoked_at IS NULL` and nothing else — deliberately **not** also
    `sessions.py::is_expired`. An elder's session window is long and `last_seen_at` moves on
    every request, so a session that has merely gone quiet is still the phone in their hand;
    counting it as gone would hand the Steward a one-time link nobody needs.
    `removal_impact`'s `device_count` counts exactly this way, and the two must not drift.
    """
    return (
        session.execute(
            sa.select(DeviceSession.id)
            .where(
                DeviceSession.person_id == person_id,
                DeviceSession.revoked_at.is_(None),
            )
            .limit(1)
        ).scalar_one_or_none()
        is not None
    )
```

**(b)** In `give_journal` (currently line 275), replace the `is_steward`-guarded block:

```python
    if person.is_steward and person.default_surface is None:
```

with:

```python
    if person.default_surface is None:
```

and replace the comment above it with:

```python
        # Landing surface, chosen once at promotion so the family can *see* it in the admin
        # picker rather than inheriting an invisible cascade.
        #
        # For a Steward it is load-bearing: without it `landingRouteFor`'s Steward-first
        # cascade (frontend/src/lib/session.ts) sends them straight back to /admin the moment
        # they claim this journal's link — greeted as a writer, landed as an administrator.
        # For everybody else the cascade already answers "/home", so this changes no
        # destination; it changes the surface picker from "Work it out for them" to "Their own
        # journal", which is a choice a family can then change.
        #
        # Only when nothing was already chosen: somebody who picked a surface before writing
        # anywhere keeps that choice.
```

### Step 2 — The promotion response

**Model:** sonnet — one new schema and one route body, modelled on the route it replaces.

**(a)** `backend/src/evertold/api/schemas.py` — add directly after `NewPersonOut` (line 269):

```python
class GivenJournalOut(BaseModel):
    """The promotion response: a person who now writes, and a link only if one is needed.

    Deliberately *not* `NewPersonOut` with a nullable `link`. The two create flows always mint
    a link and `routes/admin/+page.svelte::created` hands it straight to
    `holdIssued(personId, link)`, which has no null branch — loosening the shared shape would
    push an impossible check into two screens. Promotion is the only caller that can honestly
    answer "nobody needs one".
    """

    person: AdminPersonOut
    #: `None` when the person already has a live device session: they are signed in somewhere
    #: already, and their new journal will simply be there the next time they open the app.
    link: IssuedLinkOut | None = None
```

**(b)** `backend/src/evertold/api/admin.py` — add `GivenJournalOut` to the schema imports and
replace `give_person_journal`'s body and return annotation:

```python
@router.post("/people/{person_id}/journal", status_code=status.HTTP_201_CREATED)
def give_person_journal(
    person_id: str, payload: GiveJournalIn, current: StewardDep, db: DbDep
) -> GivenJournalOut:
    """Give somebody who already exists a journal of their own.

    `POST /people/journaler` always makes a **new** `Person`, so there was no way to create a
    journal *for* somebody already here — a Steward who also writes, or the Viewer of
    `FUTURE-IDEAS.md` item 1 who starts a journal after years of reading one.

    A claim link comes with it **only when nobody is signed in as this person anywhere**. For
    somebody who already has Evertold on their phone the link is a live credential with no job:
    their journal reaches them through the app they already hold, and sending the link instead
    mints a second device session on the same phone (see `api/auth.py::claim`).
    """
    person = service.get_person(db, person_id)
    service.give_journal(db, person_id=person.id, journal_title=payload.journal_title)
    issued = (
        None
        if service.has_live_device(db, person.id)
        else issue_link(db, person=person, purpose=LinkPurpose.claim, created_by=current.person)
    )
    logger.info(
        "Steward %s gave person %s a journal (link issued: %s)",
        current.person.id,
        person_id,
        issued is not None,
    )
    return GivenJournalOut(
        person=_admin_person_out(db, person),
        link=_issued_link_out(issued) if issued is not None else None,
    )
```

Ordering matters and is deliberate: `has_live_device` is called **after** `give_journal`
commits, so a failed promotion never burns the person's outstanding claim link (`issue_link`
invalidates prior unused links of the same purpose).

### Step 3 — The promotion helper

**Model:** sonnet — a new pure module modelled on the named `removal.ts` precedent.

Create `frontend/src/lib/admin/promotion.ts`:

```ts
import type { AdminDevice, AdminPerson } from '$lib/api/admin';
import { strings } from '$lib/strings';

/**
 * Whether this person can already open Evertold somewhere. Mirrors
 * `people/service.py::has_live_device` — `revoked_at === null` and nothing else, for the same
 * reason: a quiet session is still the phone in their hand.
 */
export function hasLiveDevice(devices: AdminDevice[]): boolean {
	return devices.some((device) => device.revoked_at === null);
}

/**
 * The sentence under "A journal of their own".
 *
 * The control is offered to anyone who doesn't write one yet, which is three different people:
 * the Steward who looks after the family, the Viewer who has been reading somebody else's
 * journal, and somebody holding nothing at all. One sentence cannot be true of all three, and
 * the Steward's was the only one ever written.
 *
 * Steward wins over reader when somebody is both: it is the more defining thing about them on
 * this screen, and `roles` orders journaler → viewer → steward for a different purpose.
 */
export function promotionExplain(person: AdminPerson): string {
	if (person.roles.includes('steward')) {
		return strings.admin.giveJournalExplainSteward(person.display_name);
	}
	if (person.roles.includes('viewer')) {
		return strings.admin.giveJournalExplainReader(person.display_name);
	}
	return strings.admin.giveJournalExplainNobody(person.display_name);
}

/**
 * What the Steward should expect to have to do afterwards, said *before* they tap.
 *
 * A person with a live device needs nothing sent; a person without one gets a link. Telling
 * them after the fact would be a surprise either way round.
 */
export function promotionDelivery(person: AdminPerson, devices: AdminDevice[]): string {
	return hasLiveDevice(devices)
		? strings.admin.giveJournalHasDevice(person.display_name)
		: strings.admin.giveJournalNeedsDevice(person.display_name);
}
```

### Step 4 — Copy

**Model:** haiku — verbatim additions to one strings object, verified by `npm run check` and by
the named tests in step 6.

`frontend/src/lib/strings.ts` — inside `admin:`, replace the single `giveJournalExplain` entry
(lines 207–208) with the five below, keeping `giveJournalHeading`, `giveJournal`,
`giveJournalWorking` and `giveJournalHas` exactly as they are:

```ts
		giveJournalExplainSteward: (name: string) =>
			`${name} looks after everyone else here. They can also keep a journal of their own.`,
		giveJournalExplainReader: (name: string) =>
			`${name} reads other people's journals here. They can start one of their own too.`,
		giveJournalExplainNobody: (name: string) =>
			`${name} isn't reading or writing anything here yet. Give them a journal to start one.`,
		giveJournalHasDevice: (name: string) =>
			`${name} already opens Evertold on a device of their own, so there's nothing for you to send. Their journal will be waiting the next time they open it.`,
		giveJournalNeedsDevice: (name: string) =>
			`${name} hasn't opened Evertold on a device yet, so this comes with a link to get them started.`,
		giveJournalDone: (name: string) =>
			`Done — ${name} has a journal of their own. It'll be there the next time they open Evertold.`,
```

Delete `giveJournalExplain`; nothing else references it (its only reader is the section
rewritten in step 5).

### Step 5 — The screen

**Model:** sonnet — one section on an existing page plus a nullable link on the client type.

**(a)** `frontend/src/lib/api/admin.ts` — add after `NewPerson` (line 64), and change
`giveJournal`'s return type:

```ts
/** Mirrors `GivenJournalOut`. Its `link` is null when the person is already signed in somewhere. */
export interface GivenJournal {
	person: AdminPerson;
	link: IssuedLink | null;
}
```

```ts
/**
 * Give somebody who already exists a journal of their own — the Steward who also writes, or a
 * Viewer starting one after years of reading.
 *
 * `link` is null when the person already has a live device session: there is nothing to send,
 * and the journal reaches them through the app they already hold.
 */
export function giveJournal(personId: string, journalTitle?: string): Promise<GivenJournal> {
	return request<GivenJournal>(`/admin/people/${personId}/journal`, {
		method: 'POST',
		body: journalTitle ? { journal_title: journalTitle } : {}
	});
}
```

**(b)** `frontend/src/routes/admin/people/[id]/+page.svelte`:

Import `promotionDelivery, promotionExplain` from `$lib/admin/promotion`. Add beside
`makingJournal`:

```ts
	/** Set when a promotion produced no link, so the screen confirms instead of going silent. */
	let promotedName = $state<string | null>(null);
```

Replace `makeJournal` (line 214) with:

```ts
	async function makeJournal() {
		makingJournal = true;
		error = '';
		try {
			const result = await giveJournal(personId);
			person = result.person;
			// `showIssued(null)` clears any stale link and its QR, which is exactly right here:
			// the person is signed in already and there is nothing to show.
			promotedName = result.link === null ? result.person.display_name : null;
			showIssued(result.link);
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			makingJournal = false;
		}
	}
```

Replace the promotion section (line 365) with:

```svelte
	{#if promotedName}
		<p
			class="rounded-xl border-2 border-neutral-800 bg-neutral-100 p-4 text-lg"
			data-testid="give-journal-done"
		>
			{strings.admin.giveJournalDone(promotedName)}
		</p>
	{/if}

	{#if person && !writesAJournal}
		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.admin.giveJournalHeading}</h2>
			<p class="text-neutral-700" data-testid="give-journal-explain">
				{promotionExplain(person)}
			</p>
			<p class="text-neutral-700" data-testid="give-journal-delivery">
				{promotionDelivery(person, devices)}
			</p>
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

`devices` is already `$state<AdminDevice[]>([])` on this page (line 56) and is repopulated by
`refresh()` (line 101), so no new fetch is needed.

### Step 6 — Tests

**Model:** opus — this step **rewrites two existing tests whose current assertions this phase
deliberately inverts**, and getting that wrong looks like a passing suite hiding a regression.
Read the two rewrites below carefully; they are the whole reason this step is not `haiku`.

Everything needed is here; the escalated agent does not need the planning conversation.

Files: `backend/tests/test_admin_person_journal.py` (rewrite two tests, add four),
`frontend/src/lib/admin/promotion.test.ts` (new),
`frontend/src/lib/admin/personPage.svelte.test.ts` (add three).
Fixtures: `backend/tests/conftest.py`; factories `steward_client`, `make_person`, `make_journal`,
`make_grant`, `login_as` from `backend/tests/factories.py`.

**Rewrite 1 — `test_give_journal_issues_a_claim_link` (currently line 43).** It promotes
`steward_client(client)`, the *signed-in* bootstrapped Steward. `api/auth.py::login` mints a
`DeviceSession` (line 78), so that Steward now has a live device and the response's `link` is
**null** — the new correct answer. Rewrite it as two tests:

```python
def test_give_journal_issues_a_claim_link_when_nobody_is_signed_in(
    client: TestClient, app_db: Session
) -> None:
    """Somebody who has never opened Evertold needs a way in, so the promotion mints one."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")

    body = _give_journal(client, grandma.id).json()

    assert body["link"]["purpose"] == "claim"
    assert body["link"]["url"]


def test_give_journal_issues_no_link_for_somebody_already_signed_in(
    client: TestClient, app_db: Session
) -> None:
    """The signed-in Steward promoting themself is the clearest case: they are holding the
    device this link would sign in."""
    steward = steward_client(client)

    body = _give_journal(client, steward["id"]).json()

    assert body["link"] is None
```

**Rewrite 2 — `test_give_journal_does_not_set_default_surface_for_a_non_steward` (currently
line 244).** Its docstring says the `is_steward` guard is "the way a future
Viewer-promoted-to-Journaler (phase 4) should be". This plan is that phase and it decided the
other way (strategy index, "Stack Decisions"). Replace the whole test with:

```python
def test_give_journal_sets_a_promoted_readers_landing_surface_to_their_journal(
    client: TestClient, app_db: Session
) -> None:
    """The `is_steward` guard on `give_journal`'s `default_surface` side effect is gone. The
    destination is unchanged — `landingRouteFor`'s cascade already answers "/home" for anyone
    with a journal — but the admin surface picker now reads "Their own journal" rather than
    "Work it out for them", so the family can see the choice and change it."""
    steward_client(client)
    grandpa = make_person(app_db, name="Grandpa")
    journal = make_journal(app_db, grandpa)
    grandma = make_person(app_db, name="Grandma")
    make_grant(app_db, journal, grandma)

    body = _give_journal(client, grandma.id).json()

    assert body["person"]["default_surface"] == "journal"
```

Use whatever signature `make_grant` actually has in `backend/tests/factories.py:89` — read it
rather than assuming the argument order above.

New backend tests to add:

| Test name | Setup | Expected result |
|---|---|---|
| `test_give_journal_issues_a_link_when_every_device_is_revoked` | Person with one `DeviceSession` whose `revoked_at` is set | `link` is not null — a revoked device is not a way in |
| `test_give_journal_keeps_an_existing_surface_choice_on_promotion` | Person with `default_surface = "feed"`, granted a journal to read | Response `default_surface` is still `"feed"` |
| `test_give_journal_does_not_burn_the_link_when_promotion_fails` | Person who already writes a journal, holding an unused claim link | 409, and that link's `used_at` and row are untouched (`give_journal` raises before `issue_link` runs) |
| `test_promoted_reader_holds_both_roles` | Viewer promoted | Response `person.roles == ["journaler", "viewer"]`, `journals` has one `writes` and one `reads` |

**`frontend/src/lib/admin/promotion.test.ts`** (new). Build `AdminPerson` fixtures the way
`frontend/src/lib/admin/removal.test.ts:44` and `personPage.svelte.test.ts:105` already do —
copy one of those factory helpers rather than writing a third shape.

| Test name | Setup | Expected result |
|---|---|---|
| `names the Steward's job for a Steward` | `roles: ['steward']` | `promotionExplain` contains "looks after everyone else" |
| `names reading for a Viewer` | `roles: ['viewer']` | contains "reads other people's journals" |
| `Steward wins when they are both` | `roles: ['viewer', 'steward']` | the Steward sentence |
| `says so when they hold nothing yet` | `roles: []` | contains "isn't reading or writing anything here yet" |
| `promises no link when a device is live` | one device, `revoked_at: null` | `promotionDelivery` contains "nothing for you to send" |
| `promises a link when every device is revoked` | one device with a `revoked_at` timestamp | contains "comes with a link" |
| `promises a link when there are no devices at all` | `[]` | contains "comes with a link" |

**`frontend/src/lib/admin/personPage.svelte.test.ts`** (add three):

| Test name | Setup | Expected result |
|---|---|---|
| `the promotion section names the reader, not the Steward` | Mount for a `roles: ['viewer']` person with no journal | `give-journal-explain` reads the reader sentence |
| `promoting somebody with a device shows a confirmation, not a link` | `giveJournal` mocked to resolve `{ person, link: null }` | after clicking `person-give-journal`, `give-journal-done` is visible and `link-url` has count 0 |
| `promoting somebody with no device still shows the link` | `giveJournal` mocked to resolve a link | `link-url` visible, `give-journal-done` count 0 |

## Verification

```powershell
cd backend; uv run pytest tests/test_admin_person_journal.py tests/test_admin_people_roles.py -x -q
cd backend; uv run pytest tests/test_admin_api.py tests/test_links.py tests/test_demo_seed.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check
cd frontend; npm run test:unit -- src/lib/admin
cd frontend; npx playwright test e2e/multi-role.spec.ts
```

`multi-role.spec.ts` is in the list because its two promotion tests read `link-url` after
clicking `person-give-journal`. They should still pass unchanged: `makeBareSteward` and
`makeStewardWithJournal` create a Steward through the dev-seed route who has **never signed
in**, so there is no live device and the link is still minted. If either fails, the fixture —
not the assertion — is what changed; do not weaken the test to make it pass.
