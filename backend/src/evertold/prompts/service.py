"""Prompt domain service: pile ordering, drawing, and every state transition.

Pure functions over a `Session`, no HTTP and no scheduler — exactly the shape of
`journals/service.py`, and for the same reason: phase 3's REST endpoints and phase 4's sync
push path both reuse this, so the rules (journaler-only writes, no hard deletes, no-repeat
draws) live here rather than in a router where sync would skip them.

Two kinds of function live here:

* **System functions** — `list_pile`, `current_offered`, `offer_next`, `draw_reservoir`,
  `wake_due_snoozes` — take no `person_id` and apply no guard. The cadence scheduler (phase 3)
  runs them with no person in scope, and shuffling/offering is a system decision about what to
  surface, not a per-caller write.
* **Journaler actions** — answer / skip / snooze / return-to-pile / compose / reorder / retire
  and the `shuffle_current` composite — take `person_id` and go through `_require_journaler`,
  the same 404-vs-403 oracle guard entry writes use. (The plan sketches these without a
  `person_id`; it is required to honour `test_non_journaler_forbidden`, and matches the entry
  service that phases 3–4 wire alongside this one.)

This module is now a **facade**. The implementation lives in six siblings, layered so imports
flow one way and no cycle is possible:

* `prompts/guards.py`      — `_require_prompt`, `_require_reader`
* `prompts/render.py`      — `journal_context`, `_provenance`, and the draw's render gates
* `prompts/pile.py`        — the listings (`list_pile`, `list_all_prompts`, `list_asks`) plus
  `reorder_custom`
* `prompts/actions.py`     — answer / skip / snooze / return-to-pile / retire
* `prompts/composition.py` — every path that creates a question, fan-out included
* `prompts/lifecycle.py`   — offer / draw / cadence / shuffle; the only cross-seam edge is
  `shuffle_current` -> `actions.return_to_pile`

Every public name stays importable from here, so the routers, `sync/service.py`,
`jobs/cadence.py`, `demo_seed/` and the test suite keep the imports they already had.

**Patching caveat.** The names below are re-export *bindings*, not the names the
implementations resolve at call time. `monkeypatch.setattr(prompts.service,
"_next_custom_position", ...)` does **not** affect `composition.compose_custom` — patch
`evertold.prompts.composition` instead. Two concurrency tests depend on this
(`test_prompt_fanout.py` and `test_viewer_asks.py`), and `test_prompts_facade.py` pins the rule.
"""

from evertold.journals.service import ConflictStateError, NotFoundError, _require_journaler
from evertold.prompts.actions import (
    answer_prompt,
    retire_prompt,
    return_to_pile,
    skip_prompt,
    snooze_prompt,
)
from evertold.prompts.composition import (
    FanoutPreview,
    _next_custom_position,
    compose_custom,
    compose_fanout,
    compose_question,
    compose_viewer_prompt,
    preview_fanout,
)
from evertold.prompts.guards import _require_prompt, _require_reader
from evertold.prompts.lifecycle import (
    _journal_offer_lock,
    current_offered,
    draw_reservoir,
    ensure_offered,
    offer_next,
    shuffle_current,
    wake_due_snoozes,
)
from evertold.prompts.pile import (
    Ask,
    journal_for_prompt,
    list_all_prompts,
    list_asks,
    list_pile,
    reorder_custom,
)
from evertold.prompts.render import journal_context

__all__ = [
    "Ask",
    "ConflictStateError",
    "FanoutPreview",
    "NotFoundError",
    "_journal_offer_lock",
    "_next_custom_position",
    "_require_journaler",
    "_require_prompt",
    "_require_reader",
    "answer_prompt",
    "compose_custom",
    "compose_fanout",
    "compose_question",
    "compose_viewer_prompt",
    "current_offered",
    "draw_reservoir",
    "ensure_offered",
    "journal_context",
    "journal_for_prompt",
    "list_all_prompts",
    "list_asks",
    "list_pile",
    "offer_next",
    "preview_fanout",
    "reorder_custom",
    "retire_prompt",
    "return_to_pile",
    "shuffle_current",
    "skip_prompt",
    "snooze_prompt",
    "wake_due_snoozes",
]
