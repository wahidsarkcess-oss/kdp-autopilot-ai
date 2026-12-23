# OpenRouter AI Model Manager (v0.19.0)

## 1. Starting point (verified before any change)

| | Commit | Version in the code |
| --- | --- | --- |
| `main` | `bd89e66` | 0.16.0 |
| `claude/zen-lovelace-4ztjvj` (the branch the app is deployed from) | `24378ce` | 0.18.2 |

`main` was not at v0.18.2, so work stopped and the owner was asked. The owner chose to build on
`claude/zen-lovelace-4ztjvj` at `24378ce` (v0.18.2). The feature branch is `claude/openrouter-model-manager`.

## 2. Audit of the existing AI architecture

| Part | What was there | Decision |
| --- | --- | --- |
| `ai/base.py` | `AIProvider`, `ProviderKind` (manual Claude, Ollama, external API placeholder), `GenerationRequest/Result` | Added `ProviderKind.OPENROUTER`; same interface, no second engine |
| `ai/ollama.py` | Local-only client, stdlib `urllib`, injectable transport | Pattern reused for the OpenRouter client |
| `ai/external.py` | Placeholder that refuses everything | Left as it is |
| `ai/cost.py` | `authorize` (env lock `KDP_EXTERNAL_AI_ENABLED` + `KDP_MAX_EXTERNAL_API_SPEND_USD` + confirmation), `record_usage` into `ai_usage` | Reused as the app-wide paid lock; `record_usage` now treats OpenRouter as external |
| `ai_usage` table | provider, operation, model, tokens, cost in micro-USD | Reused for spend; no new column |
| `audit_logs` | append-only JSON details, secrets redacted | Used as the request history (estimated vs reported cost, status, warnings) |
| `user_settings` | key/value rows, no secrets | OpenRouter preferences (`ai.openrouter`) and the cached model list (`ai.openrouter_models`) |
| `config.Settings` | env/secrets, `SecretStr` for tokens | Added `openrouter_api_key: SecretStr`, read from `OPENROUTER_API_KEY` |
| Create a book | manual Claude or Ollama for plan, chapters, redo | OpenRouter added as a third choice, only when ready |
| Writing check | copy/paste fix prompt | "Or let OpenRouter write the fixes" |
| Book Factory stages | manual Claude or Ollama; `run_generation` refuses external providers | Unchanged in v0.19.0; OpenRouter added in v0.19.2 (see section 5) |
| `chapter_revisions.source` | CHECK-constrained enum: MANUAL_CLAUDE, OLLAMA, OWNER_EDIT; drives the AI disclosure check | See section 4 |
| Security tests | network imports allowed in three modules only | OpenRouter client added as the fourth; a test pins its only host |

## 3. Design

* **Client** (`ai/openrouter.py`): `POST /chat/completions`, public `GET /models`. Fixed base URL
  `https://openrouter.ai/api/v1`; the transport refuses any other URL. Key only in the Authorization header of
  chat requests. Errors are plain sentences with the key removed and redacted.
* **Free detection**: free only when prompt, completion and request prices are all listed and exactly zero.
  Missing, unreadable or negative (variable) prices are unknown; unknown is never free and cannot be estimated,
  so it can be used neither as free nor as paid. `openrouter/free` is OpenRouter's free router and is allowed in
  free mode.
* **Free requests** send `provider.max_price = 0` and never a `models` fallback list, so OpenRouter cannot move
  the request to a paid model. A reply from another model, a free-router pick not listed as free, or a reported
  cost on a free request is shown as a warning, recorded and never hidden.
* **Paid requests** need, all at once: free-only off; paid on with an OpenRouter budget above $0; the existing
  app-wide paid lock open (`KDP_EXTERNAL_AI_ENABLED` and a cap above $0); a price-based estimate that fits both
  the budget and the cap; and the owner's confirmation of that one request. Writing runs one chapter per press.
  If OpenRouter does not report the cost, the estimate (the maximum) is counted.
* **Service** (`services/openrouter.py`): `plan` (dry run with the reason a request is blocked), `prepare`,
  `generate` (network call outside any database transaction), `record_success`/`record_failure`, `history`,
  `usage`.
* **Screens**: Settings > AI models (`ui/model_manager.py`), the in-task button (`ui/openrouter_panel.py`), an
  OpenRouter line in Home's AI status card.
* **Safety**: answers go through the existing checks (plan parsing, writing check, originality guard on
  approval, claim review). OpenRouter cannot approve text, verify claims, dismiss originality findings, publish
  or upload. Fixes to approved text become proposed corrections the owner accepts or rejects, as before.

## 4. Provenance without a migration

Adding `OPENROUTER` to `chapter_revisions.source` means rebuilding an append-only table that
`manuscript_corrections.applied_revision_id` references with `ON DELETE RESTRICT`. SQLite refuses to drop
it inside the upgrade transaction, so a rebuild would need foreign keys switched off on the production database.
That risk was not taken. Instead:

* OpenRouter text is stored with the `OLLAMA` class, "an AI model the app runs itself". It is in `AI_SOURCES`, so
  the KDP AI disclosure check still fails when AI text is not declared.
* The exact provider and model are on the linked generation record (`generation_requests.provider = openrouter`).
  Writing-check fixes, which have no generation record, carry "fixed by OpenRouter (model)" in their note.
* `quality.checks.revision_tool` names the tool from those records. The disclosure check and the Manuscript
  Editor's revision list show "openrouter", not "ollama".

## 5. What is not wired yet

Market research, quality control and claims assistance can each be given a model, but have no OpenRouter
button yet: they keep using copy and paste. Marketing got one in v0.19.1: the KDP Listing Builder drafts the
description, keywords and categories (`services/listing_ai.py`); the draft only fills the form, the owner's
"describes this book accurately" box is never ticked by it, and the listing checks run on save. The Book Factory got OpenRouter in v0.19.2
(`book_factory.generate_openrouter`): stages use the Book planning model, chapters the Writing model, and each
request passes `services.openrouter.prepare` first.
Quality Control's Fix and proofread tab got buttons in v0.19.3 (proofreading, Editing model) and v0.19.5 (making a
chapter longer, Writing model); v0.20.0 made both tolerant of free-model answers (`factory/additions.py`): only
new paragraphs are taken from an answer, never the chapter's own text, and proofreading fixes are placed despite
straight quotes or other typography. The owner sees every change first and saves it as a new version (the approved
version never changes) or sends it to Corrections.

## 6. Validation

* `tests/test_openrouter.py`: 32 tests with every OpenRouter call faked. They cover free detection, the price
  cap, the key appearing nowhere (database dump and logs), errors, every paid lock, budgets, unreported cost,
  history, substitution warnings, AI disclosure, the Settings page and Create a book end to end.
* `tests/test_security.py`: the OpenRouter client is the only new network module, and its only host is
  openrouter.ai.
