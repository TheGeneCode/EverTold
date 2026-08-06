## Notes for future plans (from phase 1)

- **`mail/queue.py::claim()` is not exclusive against a bare repeat call.** `status` stays
  `pending` through a claim (no `sending` state), so two `claim()` calls on the same row with
  nothing in between both succeed, each bumping `attempts`. Real exclusion only exists once the
  row is settled (`mark_sent`/`mark_failed` changes `status`/`sent_at`). This is fine for the
  single-worker-thread deployment model and is what phase 4's idempotent-tick claim above
  relies on (via `dedupe_key`, not `claim()`'s own exclusivity) — but don't assume `claim()`
  itself is a mutex if a future phase adds a second caller of it.
- **Any new unique/composite index on a model must be declared as an explicit named
  `sa.Index(...)` in `__table_args__`**, not via column-level `index=True`/`unique=True` —
  the latter auto-generates index names that won't match an explicit `op.create_index(...)`
  call in the migration, and `test_migrations.py::test_migration_matches_metadata` compares by
  name. See `EmailJob.__table_args__` for the pattern.
- **The dev-mailbox route (`api/dev.py`) is mounted per-request in `main.py::create_app()`**,
  not at `api/__init__.py` module-import time — `evertold.api` is only imported once per
  process, so a module-level settings check there would never react to a test's
  `monkeypatch.setenv` + `create_app()` re-invocation. Follow the same per-app-instance pattern
  for any other dev-only, flag-gated route.

# Plan: Email & Notifications — Phase 2: Templates & Rendering

## Phase Context

Phase 2 of 7. Phase 1 built the transport, the `email_job` queue with retries/backoff/dead-letter,
and a worker whose `build_message` stub pulls a pre-rendered subject/text/html straight out of
`job.payload`. This phase replaces that stub with real rendering: one warm, large-type HTML shell
plus a plaintext alternative for all four message kinds (nudge, digest, answered, link), every
string in one module, every URL a deep link into the SPA.

Run this after `email-notifications-phase-01.md` is complete and all its tests pass.
Strategy index: `plans/11 - email-notifications/strategy-email-notifications.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| `OutgoingMessage`, `TransportError`, `get_transport` | `backend/src/evertold/mail/transport.py` (phase 1) |
| `build_message` stub to replace | `backend/src/evertold/mail/worker.py` (phase 1) |
| `public_base_url`, `mail_from`, `mail_from_name` | `backend/src/evertold/config.py` |
| Fragment-URL convention for tokens (`{base}/join#{token}`) | `backend/src/evertold/auth/links.py::claim_url` |
| Deep-link targets the SPA already honours | `frontend/src/routes/(journaler)/write/+page.svelte:15` reads `?prompt=`; `frontend/src/routes/(viewer)/read/[id]/+page.svelte`; `/feed`; `/join#<token>` |
| Copy tone + the exact words to echo | `frontend/src/lib/strings.ts` (`join.*`, `journaler.*`, `viewer.*`) |
| Binding language rules | `docs/UX-PRINCIPLES.md` §9 (plain, warm, "question" never "prompt"), §14 (kind, actionable, always a way out), §1 (large type) |
| Dependency declaration | `backend/pyproject.toml` `[project].dependencies` |
| Test fixtures | `backend/tests/conftest.py::db_session`; `backend/tests/factories.py` |

## Approach

`mail/render.py` exposes a single `render(kind, context) -> RenderedEmail(subject, html, text)`
backed by a module-level Jinja `Environment` with `autoescape=select_autoescape(["html"])`. The
plaintext templates are `.txt.j2` and load through the *same* environment, so autoescape must be
keyed on the filename extension — a `.txt.j2` rendered with autoescape on would put `&amp;` in a
plaintext mail. That is the single subtle thing in this phase and the reason its step is `opus`.

All copy lives in `mail/copy.py` as module-level constants and small functions, not inside the
templates. Templates hold structure; `copy.py` holds words. That mirrors the frontend's
`strings.ts` rule and makes a copy review a one-file read.

The HTML shell is a single `<table>`-free, single-column layout with **inline** styles (Gmail and
Outlook strip `<style>` blocks unpredictably), 18px base type and ~1.6 line-height per
UX-PRINCIPLES §1, a ≥44px-tall button-shaped anchor, and no remote assets of any kind — no images,
no web fonts, no tracking pixel. Snapshot tests assert the no-remote-asset property directly
rather than trusting review.

Considered and rejected: MJML or a prebuilt responsive framework (a build step and a pile of
markup for four one-column emails); rendering HTML and deriving text from it (lossy, and the text
version deserves its own warmer phrasing); putting copy in the templates (a copy change would then
mean reading eight files).

## Implementation Steps

### Step 1 — Add the Jinja2 dependency

**Model:** haiku — a one-line dependency addition plus a lockfile refresh.

Add `"jinja2>=3.1",` to `[project].dependencies` in `backend/pyproject.toml`, keeping the list's
existing ordering style. Then:

```powershell
uv sync --directory backend
```

Commit the updated `backend/uv.lock`.

### Step 2 — Copy module

**Model:** sonnet — a large but fully specified string table; `test_mail_copy.py` and the snapshot
tests are the backstop.

Create `backend/src/evertold/mail/copy.py`. Module docstring: "Every word that reaches a family
member by email. The backend counterpart to `frontend/src/lib/strings.ts`, and bound by the same
rules — `docs/UX-PRINCIPLES.md` §9 (plain, warm, no jargon: a *question*, never a *prompt*) and
§14 (kind, actionable, always a way out)."

Contents — module-level constants and functions, all typed:

```python
FOOTER_WHY_HTML = "You're getting this because {name} is set up to hear from Evertold."
FOOTER_UNSUB = "Don't want these? Turn them off — no sign-in needed."
FOOTER_HELP = "Need help? Ask {steward}."          # §14: always a way out
FOOTER_HELP_PHONE = "Need help? Call {steward} on {phone}."

def nudge_subject(display_name: str, weekday: str) -> str:
    return f"{display_name}, your {weekday} question is ready"

def nudge_greeting(display_name: str) -> str:
    return f"Hello {display_name},"

NUDGE_BODY = "Here's a question for you today. There's no rush, and there's no wrong answer."
NUDGE_ACTION = "Answer this question"
NUDGE_CLOSING = "If today isn't the day, that's fine — it'll still be here tomorrow."

def digest_subject(count: int) -> str:
    return "A new story from your family" if count == 1 else f"{count} new stories from your family"

def digest_greeting(display_name: str) -> str: ...
DIGEST_BODY_ONE = "{journaler} wrote something new this week."
DIGEST_BODY_MANY = "Your family wrote {count} new things this week."
DIGEST_ACTION = "Read them"
DIGEST_ITEM_UNTITLED = "Untitled"          # an entry may legitimately have no title

def answered_subject(journaler: str) -> str:
    return f"{journaler} answered your question"

ANSWERED_BODY = "You asked {journaler} something, and they've written an answer."
ANSWERED_ACTION = "Read the answer"

CLAIM_SUBJECT = "Your place in {journaler}'s journal"
CLAIM_BODY = (
    "This link opens your journal on this device and keeps you signed in. "
    "It works once, so open it on the device you'll use."
)
CLAIM_ACTION = "Open my journal"
INVITE_SUBJECT = "You've been invited to read {journaler}'s journal"
INVITE_BODY = (
    "This link opens {journaler}'s journal on this device and keeps you signed in. "
    "It works once, so open it on the device you'll use."
)
INVITE_ACTION = "Open the journal"
LINK_EXPIRY = "The link stops working after two weeks. Ask {steward} for a new one if it does."
```

Add `def weekday_name(when: datetime, tz: str) -> str` returning `"Tuesday"` etc. from
`when.astimezone(ZoneInfo(tz)).strftime("%A")`, so the nudge subject reads as the *journal's*
Tuesday, not UTC's. Docstring must state that passing a naive datetime is a bug and the function
asserts `when.tzinfo is not None`.

### Step 3 — Link builders

**Model:** sonnet — small, exact, and directly asserted by tests.

Create `backend/src/evertold/mail/links.py`:

```python
def _base() -> str:
    return get_settings().public_base_url.rstrip("/")

def nudge_url(prompt_id: str) -> str:
    """Straight into the answer editor with the question already loaded.

    `/write?prompt=<id>` is the route the SPA already reads (see the journaler write page).
    A signed-out device lands on the claim-refresh page instead — phase 7 wires that guard.
    """
    return f"{_base()}/write?prompt={quote(prompt_id, safe='')}"

def entry_url(entry_id: str) -> str:
    return f"{_base()}/read/{quote(entry_id, safe='')}"

def feed_url() -> str:
    return f"{_base()}/feed"

def unsubscribe_url(raw_token: str, kind: str) -> str:
    """The login-free opt-out.

    The token rides in the **fragment**, exactly as `auth/links.py::claim_url` does it, so it
    never reaches an access log, a proxy log, or a `Referer` header. The query string carries
    only which toggle to flip, which is not a secret.
    """
    return f"{_base()}/unsubscribe?kind={quote(kind, safe='')}#{raw_token}"
```

Import `quote` from `urllib.parse`. Claim/invite links reuse
`evertold.auth.links.claim_url(raw_token)` unchanged — do not add a second builder.

### Step 4 — The base template

**Model:** sonnet — markup with no logic; the snapshot tests and the no-remote-asset test are the
backstop.

Create `backend/src/evertold/mail/templates/base.html.j2`. A complete document with:

- `<!doctype html>`, `<html lang="en">`, `<meta charset="utf-8">`,
  `<meta name="viewport" content="width=device-width, initial-scale=1">`.
- `<body style="margin:0; padding:24px; background:#faf9f7; color:#1c1917;
  font-family: Georgia, 'Times New Roman', serif; font-size:18px; line-height:1.6;">` — 18px base
  and 1.6 line-height are UX-PRINCIPLES §1; a system serif because it is legible and needs no web
  font.
- A single centred `<div style="max-width:34em; margin:0 auto;">` — one column, no tables, no
  media queries.
- Blocks: `{% block preheader %}{% endblock %}` (a visually hidden one-line summary),
  `{% block greeting %}`, `{% block body %}`, `{% block action %}`, `{% block closing %}`,
  `{% block footer %}`.
- The action block renders a button-shaped anchor:
  `<a href="{{ action_url }}" style="display:inline-block; padding:16px 28px; min-height:24px;
  background:#1c1917; color:#ffffff; text-decoration:none; border-radius:10px; font-size:19px;">`
  — ≥48px effective tap height per §4 — followed by the **raw URL in plain text underneath**, so a
  client that strips links still leaves a working address. That is §14's "always a way out".
- The footer renders `FOOTER_WHY_HTML`, the help line, and the unsubscribe anchor when
  `unsubscribe_url` is present, at `font-size:15px; color:#57534e;` — dimmer but still AA on the
  page background (§2 forbids gray-on-gray for anything that matters; this is boilerplate, and
  #57534e on #faf9f7 clears 7:1 regardless).
- **No `<img>`, no `<style>`, no `<link>`, no `url(`, no `http` reference other than
  `{{ action_url }}`, `{{ unsubscribe_url }}` and `{{ help_tel }}`.**

Create `backend/src/evertold/mail/templates/base.txt.j2` as the plaintext shell: greeting, body,
a blank line, the bare action URL on its own line, closing, then `--`, the why-line, and the bare
unsubscribe URL. Wrap nothing manually; let the client wrap.

### Step 5 — The four template pairs

**Model:** haiku — eight small files, each a handful of `{% extends %}` / `{% block %}` fills
against the exact `copy.py` constants named in Step 2; the snapshot tests catch any slip.

Create, all extending the phase-4 shells:

| File | Blocks it fills |
|---|---|
| `nudge.html.j2` / `nudge.txt.j2` | greeting `copy.nudge_greeting(name)`; body `copy.NUDGE_BODY` then the question itself in a `<blockquote style="margin:24px 0; padding:0 0 0 16px; border-left:4px solid #d6d3d1; font-size:21px;">`; action `copy.NUDGE_ACTION` → `nudge_url`; closing `copy.NUDGE_CLOSING` |
| `digest.html.j2` / `digest.txt.j2` | body `DIGEST_BODY_ONE`/`DIGEST_BODY_MANY` by count; then an unordered list of items, each `{{ item.title or copy.DIGEST_ITEM_UNTITLED }}` linked to `item.url`, with `{{ item.journaler }}` and `{{ item.written_on }}` beneath; action `DIGEST_ACTION` → `feed_url` |
| `answered.html.j2` / `answered.txt.j2` | body `ANSWERED_BODY`; the asked question in the same blockquote style; action `ANSWERED_ACTION` → `entry_url` |
| `link.html.j2` / `link.txt.j2` | one template for both claim and invite, branching on `{% if purpose == 'claim' %}`; action → the `claim_url` passed in; closing `LINK_EXPIRY`. **No unsubscribe footer** — a link mail is transactional and there is nothing to unsubscribe from |

The digest list must render correctly for 1 item and for 50 (§19: every list forgiving of size) —
no "and N more" truncation in v1; the digest is capped upstream in phase 5.

### Step 6 — The renderer

**Model:** opus — autoescape keyed on file extension is the one place a mistake fails silently
(HTML entities leaking into plaintext, or unescaped titles leaking into HTML).

Create `backend/src/evertold/mail/render.py`:

```python
@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    html: str
    text: str


#: Autoescape is decided per template name, not globally: `.html.j2` must escape, `.txt.j2`
#: must not. A single global setting gets one of the two wrong every time — either titles
#: land unescaped in HTML mail, or `&amp;` lands in the plaintext part.
_ENV = Environment(
    loader=PackageLoader("evertold.mail", "templates"),
    autoescape=select_autoescape(
        enabled_extensions=("html.j2",),
        default_for_string=False,
        default=False,
    ),
    trim_blocks=True,
    lstrip_blocks=True,
    undefined=StrictUndefined,
)
```

`StrictUndefined` is deliberate: a missing context key must raise at render time (where the worker
catches it and the job retries then dead-letters, visibly) rather than silently emitting "Hello ,".

```python
KIND_NUDGE = "nudge"
KIND_DIGEST = "digest"
KIND_ANSWERED = "answered"
KIND_LINK = "link"

_SUBJECTS: dict[str, Callable[[dict[str, Any]], str]] = { ... }


def render(kind: str, context: dict[str, Any]) -> RenderedEmail:
    """Compose one message. Raises `UnknownEmailKindError` for an unregistered kind."""
```

- Injects `copy` into every context so templates can reach the string table
  (`context = {"copy": copy, **context}`), plus `settings.public_base_url`.
- Renders `f"{kind}.html.j2"` and `f"{kind}.txt.j2"`, computes the subject via `_SUBJECTS[kind]`.
- `class UnknownEmailKindError(ValueError)` for an unregistered kind — the worker treats it as a
  normal failure, so a bad job dead-letters into admin instead of taking the tick down.

Add to `backend/pyproject.toml` under `[tool.hatch.build.targets.wheel]` — templates are package
data and must ship in the wheel:

```toml
[tool.hatch.build.targets.wheel.force-include]
"src/evertold/mail/templates" = "evertold/mail/templates"
```

**Verify** during implementation that `uv run --directory backend python -c "from
evertold.mail.render import render"` finds the templates both from the source tree and from an
installed wheel; if `PackageLoader` misbehaves, fall back to
`FileSystemLoader(Path(__file__).parent / "templates")`, which is loader-equivalent here.

### Step 7 — Wire the renderer into the worker

**Model:** opus — this is the seam where a mistake means either no mail or the wrong recipient;
it also sets up the phase-3 preference hook.

Modify `backend/src/evertold/mail/worker.py::build_message`. Replace the phase-1 stub with:

```python
def build_message(session: Session, job: EmailJob) -> OutgoingMessage | None:
    """Turn a queued job into a message — or into `None`, which means "don't send this".

    `None` is a *correct outcome*, not a failure: the address may have been cleared, the person
    may have gone, and from phase 3 the toggle may be off. The worker marks such a job sent and
    moves on rather than dead-lettering it. This is the same rule that holds
    `notifications/service.py` together — the row records that something happened; whether it
    may still be delivered is re-decided here, now.
    """
    person = session.get(Person, job.person_id)
    if person is None or not person.email:
        return None
    rendered = render(job.kind, job.payload)
    headers: dict[str, str] = {}
    unsubscribe = job.payload.get("unsubscribe_url")
    if unsubscribe:
        # Advertised to the client's own "unsubscribe" affordance. The RFC 8058 one-click
        # POST variant is deliberately not offered (strategy index, Deferred).
        headers["List-Unsubscribe"] = f"<{unsubscribe}>"
    return OutgoingMessage(
        to=person.email,
        subject=rendered.subject,
        text=rendered.text,
        html=rendered.html,
        headers=headers,
    )
```

Add a `# phase 3: preference check goes here` marker comment directly above `render(...)` so the
next phase has one obvious edit point.

Populate `backend/src/evertold/mail/__init__.py` with re-exports:
`from evertold.mail.queue import enqueue`, `from evertold.mail.render import RenderedEmail, render`,
`from evertold.mail.worker import run_email_tick`, plus `__all__`.

## Tests

New files `backend/tests/test_mail_render.py` and `backend/tests/test_mail_links.py`. Snapshots go
in `backend/tests/snapshots/mail/` as `.html` / `.txt` files compared with a helper:

```python
def assert_snapshot(name: str, actual: str) -> None:
    """Compare against tests/snapshots/mail/<name>; write it on first run when
    EVERTOLD_UPDATE_SNAPSHOTS=1, otherwise fail with a diff."""
```

Every snapshot context uses **fixed** inputs (a frozen datetime, a fixed
`EVERTOLD_PUBLIC_BASE_URL=https://evertold.example.com`) so nothing is time- or host-dependent.

| Test | Setup | Expected |
|---|---|---|
| `test_nudge_html_snapshot` | Name "Mary", question "What was your first job?", weekday "Tuesday", prompt id `p-1` | Matches `nudge.html`; contains `https://evertold.example.com/write?prompt=p-1` |
| `test_nudge_text_snapshot` | Same context | Matches `nudge.txt`; contains **no** `&amp;`, `&#`, or `<` |
| `test_nudge_subject` | Same | `"Mary, your Tuesday question is ready"` |
| `test_digest_html_snapshot_one_item` | 1 entry | Matches `digest_one.html`; subject `"A new story from your family"` |
| `test_digest_html_snapshot_many_items` | 12 entries, one with `title=None` | Matches `digest_many.html`; the untitled one renders `"Untitled"`; subject `"12 new stories from your family"` |
| `test_answered_snapshot` | Journaler "Mary", question text, entry id `e-9` | Matches `answered.html`; links `/read/e-9` |
| `test_link_snapshot_claim` / `..._invite` | `purpose="claim"` / `"invite"` | Match their snapshots; **neither contains an unsubscribe link** |
| `test_templates_reference_no_remote_assets` | Render all four kinds | No `<img`, no `<style`, no `<link`, no `url(`; every `http`/`https` occurrence is one of the context URLs passed in |
| `test_html_escapes_hostile_content` | Entry title `<script>alert(1)</script>&"` | HTML contains `&lt;script&gt;` and no raw `<script>`; **text** part contains the raw characters unescaped |
| `test_text_part_is_not_escaped` | Journaler name `Ann & Bob` | Text contains `Ann & Bob`; HTML contains `Ann &amp; Bob` |
| `test_missing_context_key_raises` | Render `"nudge"` without `question` | `jinja2.UndefinedError` |
| `test_unknown_kind_raises` | `render("gibberish", {})` | `UnknownEmailKindError` |
| `test_weekday_name_uses_the_given_timezone` | 2026-08-04T23:30Z, tz `Pacific/Auckland` | `"Wednesday"` (not UTC's Tuesday) |
| `test_weekday_name_rejects_naive_datetime` | naive `datetime(2026, 8, 4)` | Raises |
| `test_nudge_url_escapes_the_id` | prompt id `a b/c` | `/write?prompt=a%20b%2Fc` |
| `test_unsubscribe_url_puts_the_token_in_the_fragment` | token `tok-1`, kind `digest` | `.../unsubscribe?kind=digest#tok-1`; `tok-1` appears **after** the `#` |
| `test_base_url_trailing_slash_is_normalised` | `EVERTOLD_PUBLIC_BASE_URL=https://x.test/` | No `//` in any built URL |

Extend `backend/tests/test_mail_worker.py`:

| Test | Setup | Expected |
|---|---|---|
| `test_worker_renders_from_the_job_kind` | Dev mailbox on; a `nudge` job with a real payload | The written JSON's `subject` matches `nudge_subject(...)`; `html` and `text` both non-empty and different |
| `test_worker_sets_list_unsubscribe_when_present` | Payload carries `unsubscribe_url` | Written `headers` contains `List-Unsubscribe` wrapped in `<>` |
| `test_worker_omits_list_unsubscribe_for_link_mail` | A `link` job | No `List-Unsubscribe` header |
| `test_worker_dead_letters_an_unknown_kind` | Job with `kind="gibberish"`, `email_max_attempts=1` | `status == dead`; `error` mentions the kind |

## Verification

```powershell
uv run --directory backend pytest tests/test_mail_render.py tests/test_mail_links.py tests/test_mail_worker.py -x -q
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
```

Manual smoke — render each kind to a file and open it in a browser to confirm it is legible at
arm's length and has no broken layout:

```powershell
uv run --directory backend python -c "from evertold.mail.render import render; open('nudge.html','w',encoding='utf-8').write(render('nudge', {...}).html)"
```
