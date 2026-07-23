# Phase 8 — Viewer experience (MVP milestone)

Builds on Phases 6–7. Paste into `/plan-feature`:

---

/plan-feature Build the Viewer-facing app: reading shared entries, asking follow-up
questions, and contributing prompts. This closes the family loop and completes the MVP.
Viewers are often elderly too (siblings, spouses) — `docs/UX-PRINCIPLES.md` binds these
screens with full force, not just the Journaler's.

Requirements:
- Viewer shell (role-appropriate tabs: Home / ⟨Journaler⟩'s Journal / Ask): if a person
  views multiple journals, a simple journal switcher; people who are both Journaler and
  Viewer get a unified shell without role confusion.
- Home feed: new-since-last-visit entries across their journals, warm and simple ("Mary
  wrote about her wedding — Tuesday"); read state tracked locally per device; visibility
  predicate enforced by the server on every payload (no client-side trust).
- Entry reading view: big type, the prompt that sparked it (if any) shown as context, memory
  date displayed in fuzzy-friendly words ("around 1972", "in her childhood").
- Follow-up questions: one visible action on every entry ("Ask ⟨name⟩ about this") → the
  phase-7 composer (personalization available) → lands in the pile linked to the entry
  (`about_entry_id`, source=followup); the asker sees its state (waiting/answered); when
  answered with an entry they can see, an in-app notification links them to it. If the
  answer's visibility excludes the asker, they simply never hear more (no leak, test this).
- Prompt contribution: "Ask a question" from anywhere (not tied to an entry) via the same
  composer → pile as source=custom with author attribution shown to the Journaler ("From
  Ruth: …").
- Viewer offline behavior per architecture: opened entries cached for offline re-reading;
  follow-ups/prompts composed offline queue through the outbox.
- In-app notification bell for Viewers (answered follow-ups, and a lightweight "N new
  entries" badge); the Journaler side stays notification-minimal by design (their signal is
  Today's Question).

Tests: API tests re-exercising the visibility predicate through feed/read/follow-up paths
(including the answered-but-private no-leak case and revoked-grant mid-session); Playwright
multi-context family simulation: Grandma publishes → Ruth's feed shows it → Ruth asks a
follow-up → Grandma's pile shows "From Ruth" → she answers → Ruth gets notified and reads
it; axe-core on all new screens. Out of scope: comments/reactions, email notifications
(phase 11), search (phase 9).
