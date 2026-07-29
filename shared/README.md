# `shared/`

Language-neutral contracts consumed by **both** the Python backend and the TypeScript
frontend. Nothing in this directory may gain a language-specific dependency, import, or
build step — a file here is data (or, later, a schema) that each stack loads with its own
plain reader.

Today it holds one file:

- **`template-cases.json`** — the golden conformance fixture for the prompt personalization
  engine. It is executed by `backend/tests/test_template_conformance.py` *and* (from phase 7)
  `frontend/src/lib/prompts/template.conformance.test.ts`. Both must pass against the same
  cases. When the engine's behaviour changes, edit this file first, then make both
  implementations pass — never edit one implementation to match the other, or the two silently
  drift apart. That drift is the one failure this fixture exists to prevent.
