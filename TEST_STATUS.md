# Test status

## Source adapter verification (2026-12-02)

| Check | Result |
|---|---|
| Full suite after source adapters | **119 passed, 1 skipped in 9.95s** |
| Adapter plus existing source tests | **26 passed in 0.41s** |
| Live Remote OK / We Work Remotely / Remotive / Himalayas | 100 / 100 / 16 / 20 jobs from official endpoints |
| Himalayas India/software search | 20 jobs |
| Live CLI run into a temporary SQLite database | All four enabled sources exited 0; **236 jobs** persisted with URL, post date and location; repeat run added 0 rows (100 duplicates) |
| The Muse | HTTP 404; public jobs API closed November 2026; disabled; CLI exits 2 with a one-line message |
| Adzuna / Jooble | Existing API code; free key absent; CLI exits 2 with a one-line message |

The 1 skip is the existing private-resume fixture. Source fixtures are real public responses reduced to two records; tests replace the HTTP layer and make no network calls. No database, inbox, OAuth token or personal data was touched.

## Current verification (2026-12-01)

| Check | Result |
|---|---|
| Baseline before Tier 2 (Phase 1–8 prerequisite run) | **41 passed in 2.43s** |
| Final full suite after Tier 2 | **55 passed in 3.30s** |
| Tier 1 filter/search/saved-search/eligibility/snapshot/evidence/dashboard tests | **7 passed** as part of full suite; behavior tests were also run individually before dashboard coverage was added |
| Tier 2 contacts/networking/reminders/Gmail extraction tests | **14 passed in 1.55s** |
| Custom CV verification, migration, export and dashboard tests | Passed as part of full suite; full run result above |
| `python run.py job-search --help` | Passed; command and JSON filter option shown |
| `git diff --check` | Passed; Git reports a README line-ending conversion warning |
| Alembic legacy migration test for `0006_custom_cv_engine` | Passed as part of full suite |

The test suite uses isolated fixture records. It does not establish that real inbox, live source, real profile/job, scheduled search, public company research, contact discovery, or live link-check workflows work. The local production database currently has zero confirmed profile facts and zero open jobs, so Custom CV and profile-dependent eligibility have not been verified in a real user workflow.

## Historical checks

- Phase 1 setup and model benchmark results are recorded in `MODEL_BENCHMARK.md` and the earlier history in `HANDOFF.md`; those results are historical, not rerun as live workflows here.
- Phase 2: prior unit tests and migration passed. Live network verification was blocked by DNS; Gmail and browser rendering were skipped. See `HANDOFF.md`.
- Phase 7: unit tests passed; OAuth and real inbox access were skipped due absent credentials/dependencies. See `HANDOFF.md`.
- Phase 8: a dry run was previously executed and is documented in `HANDOFF.md`; it reported missing Gmail dependencies and skipped unimplemented score/tailor/application/LinkedIn workflows. It was not rerun in this turn.
- Tier 1: basic local functions are covered by tests, but remain `in development` because no real jobs/profile/public evidence or scheduled workflows were verified.
- Tier 2: local contact records, networking drafts, follow-up reminders, and Gmail extraction/matching are covered by unit tests. Real public contacts and real Gmail OAuth/inbox workflow were skipped; all Tier 2 rows remain `in development`.
