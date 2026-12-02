# Phase roadmap

- [x] Planning baseline and full tier schema drafted.
- [x] Phase 1 foundation: complete forward-compatible schema, local resume parser, unconfirmed profile import, answer bank, Ollama abstraction, benchmark command.
- [x] Phase 1 model benchmark: Qwen3 4B/8B Q4 tested; 8B selected provisionally with limits documented.
- [x] Phases 1–6: completed (per user's current project status).
- [ ] Phase 7: Gmail drafts, inbox classification and follow-ups (backend in development; OAuth dry run pending).
- [ ] Phase 8: Daily runner and Windows scheduler setup (runner implemented; complete pipeline remains blocked on missing scoring/tailoring/LinkedIn/application workflows and Gmail runtime setup).
- [ ] Job-source adapters: Remote OK, We Work Remotely, Remotive and Himalayas via their official free APIs/feeds, one adapter per file, with real-response fixtures and tests. Adzuna/Jooble/Jobicy/Arbeitnow/Hacker News already exist; The Muse public jobs API closed in November 2026. **Claimed by DeepSeek: source adapters.**
- [ ] Later tiers only after Phases 1-8 are verified.

Current blockers: Gmail desktop OAuth client credentials and user consent are not present in this checkout, so the requested real-inbox dry run is pending. Python 3.11 and profile closeout were reported complete by the user for the current project state.
