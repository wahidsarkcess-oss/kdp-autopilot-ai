# Intelligence and production upgrade: gap audit

Audit of v0.14.6 (commit `b6252f5`, the tip of `main` when this upgrade began) against the 11-step upgrade
brief. Every feature in the brief was looked for in the code before anything was built, so nothing is built
twice. Baseline: **996 tests passing** on a clean checkout of `b6252f5`; `ruff check --select F,E9,B` clean.
The repository has no CI workflow and no type-checker configuration.

Legend: **Present** = built and tested; **Partial** = built, with a gap named here; **Missing** = not built.

## Step 2: Bestseller intelligence

| Brief item | Status | Where it lives / the gap |
|---|---|---|
| Direct, related, indirect competitors | Present | `research/classify.py` (rule-based, RapidFuzz); scoring weighs direct 1.0, related 0.5, indirect 0 |
| Pricing, ratings, review counts, BSR compared | Present | `research/scoring.py` (engine 3.0), `services/dashboard.py`, Research Dashboard |
| Review concentration | Present | `scoring.py` `CONCENTRATION_ADJUST`, `services/opportunities.review_gain` |
| Content gaps, reader needs, complaints | Partial | Owner evidence notes per factor (`NicheEvidence`, factor `CONTENT_GAPS`, 1-5 rating). Review text is deliberately refused on import (copying ban), so complaints can only be the owner's own summaries |
| Observations vs interpretations | Present | Measured factors vs owner-judged factors are labelled separately in each result |
| Score 0-100, confidence, evidence, missing evidence, reasons, recommendation | Present | `OpportunityResult`; `INSUFFICIENT_DATA` when < 3 competitors, demand unscorable or < 70 % weight coverage |
| List position never treated as BSR; BSR never as sales | Present | Pasted list positions are stored apart from BSR; `DISCLAIMER` in every result |
| Recommended book concept | Partial | A scored niche starts a Book Factory project whose concept stage drafts concepts from the niche; no concept is produced by the scorer itself (by design: it would be invented) |
| Research history between sessions | Present | `research/history.py` (sessions, compare, trend), Research Dashboard |
| Improving / declining opportunities | Partial | Every scoring run is kept (`score_history`), but no comparison of runs. **Built in this upgrade (phase 6).** |
| Authorised data sources, manual import, paste | Present | `research/providers.py` adapter (disabled until configured, no paid default), CSV import, best-seller paste, owner URLs. Nothing claims to be live |

## Step 3: Book production

| Brief item | Status | Where it lives / the gap |
|---|---|---|
| Concept, reader, USP, length, outline | Present | Book Factory stages 1-8 (`services/book_factory.py`), "Create a book" plan (`services/quick_book.py`) |
| Multi-chapter production, cut-off detection, recovery | Present | `quick_book.chapters_request/apply_chapters`, `_looks_cut_off`, per-chapter revisions, autosaved drafts (`services/drafts.py`) |
| Duplicate / repetitive sections | Present | Repetition check, chapter structure checks, competitor-title guard |
| Manual Claude and local Ollama | Present | `ai/manual.py`, `ai/ollama.py` (private network only) |
| Examples, exercises, tables, case studies | Partial | The plan asks for "activities" per chapter; no workbook structure |
| Specialised workbook templates (educational, nursing clinical skills, practice, case studies, checklists, answer keys) | Missing | **Built in this upgrade (phase 5).** Clinical material is tied to the claim verification gate |

## Step 4: Fact verification and originality

| Brief item | Status | Where it lives / the gap |
|---|---|---|
| Unsupported-claim warnings | Present | `quality/checks.check_unsupported_claims` (rule-based screen) |
| Citation completeness | Present | `check_citation_integrity` (footnotes, `[SOURCE NEEDED]`, links) |
| Repeated content, placeholders | Present | Repetition check; placeholder guard in `factory/guards.py` and chapter checks |
| Originality (internal similarity, trademarks, characters) | Present | `quality/originality.py`; explicitly not legal clearance |
| Claim extraction and a human verification workflow | Missing | Accuracy was one owner-confirmable "not evaluable" check for the whole book. **Built (phase 2):** a claim register per manuscript version, with a verdict and a source for each claim |
| Never auto-approve unverified medical or scientific claims | Partial | The owner's single signed review could cover them. **Built (phase 2):** unverified medical or scientific claims now FAIL the quality gate |
| Contradictions between chapters | Missing | **Built (phase 2)**, rule-based (conflicting figures for the same thing) |
| Reference-list consistency | Partial | Only "author-year citations but no References section". **Built (phase 2):** each citation is matched to an entry and the reverse |

## Step 5: Professional production

| Brief item | Status | Where it lives / the gap |
|---|---|---|
| Interior, cover, spine, bleed, image resolution, fonts, EPUB structure | Present | `production/validate.py` reads the written files back (ten formatting checks) |
| Cover templates | Present | Cover Studio styles (`production/cover.py`); made books have their own covers |
| Official EPUBCheck | Missing | The app's own EPUB check says it is not EPUBCheck. **Built (phase 7):** used when the owner has Java and EPUBCheck; otherwise reported as not available, never as a pass |

## Step 6: KDP compliance

| Brief item | Status | Where it lives / the gap |
|---|---|---|
| Title, subtitle, 7 keywords, categories, description, trademarks, AI disclosure, prices and printing costs, low-content, metadata | Present | `listing/validate.py`, `listing/coloring.py`, `listing/rules.py` |
| Editable rules | Present | KDP Listing Builder (rules JSON) and Cover Studio (spec JSON) |
| When the rules were last verified | Missing | **Built (phase 4):** the owner records the date they compared the rules with KDP's help pages; an old or missing date is shown as a warning |
| Royalties never shown as guaranteed | Present | Every royalty figure is labelled an estimate |

## Step 7: Analytics

| Brief item | Status | Where it lives / the gap |
|---|---|---|
| CSV imports, duplicate protection, append-only history, withdraw | Present | `analytics/kdp_reports.py`, `services/sales.py` |
| Marketplace reporting, actual (payments) vs estimated royalties, expenses, profit by book, trends | Present | `analytics/aggregate.py`, Sales Analytics |
| Missing figures never zero | Present | `KnownSum`, `values.py` |
| Direct XLSX import | Missing | KDP downloads are XLSX; the owner had to save each sheet as CSV. **Built (phase 1).** |

## Steps 8 and 9: Workflow and dashboard

| Brief item | Status | Where it lives / the gap |
|---|---|---|
| Guided path for written books | Partial | "Create a book" covers topic → plan → write → approve text → files; quality, originality, listing, approval and publishing are separate pages, and Home shows only "Files ready" after that |
| Made books (coloring, puzzle, journal) | Present | v0.14.6 journey bar from the same facts as Home |
| One 16-stage tracker with problems and next action | Missing | **Built (phase 3):** worked out from existing records (no new state to drift), shown on Home and in "Create a book" |
| Approval invalidated when content or files change | Present | Publishing approval records hashes of the version, files and listing; any change cancels it |
| No automatic submission or publishing | Present | Nothing contacts KDP |

## Reusable services (used by the phases)

`services/quality.py` (report building, gate), `quality/text.py`, `services/manuscripts.py` (immutable
versions), `services/home.py` (stages), `analytics/kdp_reports.py` (row parser), `services/opportunities.py`
(score history), `listing/rules.py`, `production/validate.py`, `db/migrations.py`.

## Risks

* **The quality gate gets stricter.** Unverified medical or scientific claims now block approval. Books
  already approved keep their approval; a new quality report shows the new check.
* **Schema change (v15)** for the claim register: one new table only, added by a migration that backs up the
  database first, like every earlier one. No existing table changes.
* **XLSX files are zip archives.** They are size- and entry-checked before parsing.
* **EPUBCheck needs Java.** The app never starts other programs (a hardening test forbids it), so the owner
  runs EPUBCheck and uploads its report, which is matched to the exact EPUB before it is read.
* Rule-based screens (claims, contradictions) miss things and flag some harmless text. They support the
  owner's review and never replace it.

## Phases

1. XLSX sales report import. 2. Claim register, verification gate, contradictions, reference matching
(schema v15). 3. Workflow tracker on Home and "Create a book". 4. "Rules last verified". 5. Workbook
templates (clinical ones gated by phase 2). 6. Opportunity trend between scoring runs. 7. Optional
EPUBCheck. Each phase ships with tests and is committed on its own.
