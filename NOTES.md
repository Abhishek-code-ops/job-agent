# Reuse and model notes

Repository review checked 1 Dec 2026. Reuse interface ideas only; no source was copied.

| Project | License | Potential reusable idea | Decision |
|---|---|---|---|
| [AIHawk](https://github.com/feder-cr/Jobs_Applier_AI_Agent) | MIT (repo LICENSE) | visible user-reviewed application flow | inspect later for safety UX; do not import its site automation |
| [JobSpy](https://github.com/speedyapply/JobSpy) | MIT (repo LICENSE) | normalized multi-source job results | consider adapter shape only after source terms review |
| [browser-use](https://github.com/browser-use/browser-use) | MIT | local browser control patterns | do not adopt; Playwright is the specified browser and simpler dependency |
| [Playwright examples](https://github.com/microsoft/playwright-examples) | MIT; repository archived 13 Oct 2026 | basic browser test patterns | read-only reference for Phase 5; no form actions in Phase 1 |

Phase 1 runtime inspection: Windows reports Python 3.12.10, not the requested Python 3.11. Ollama 0.40.19 lists Nemotron (25 GB) above the 12 GB VRAM target. Qwen3 4B and 8B Q4 (Apache-2.0) ran locally on GPU; see [MODEL_BENCHMARK.md](MODEL_BENCHMARK.md) for measured results. Gemma 3 was removed and not used after its custom license was found not to meet the strict OSS rule.

## Optional public-page fetchers (evaluated, not installed)

- [Obscura](https://github.com/h4ckf0r0day/obscura): Apache-2.0; latest reviewed release v0.2.8 (30 Nov 2026), with a Windows x86-64 archive. Standard archive is the non-stealth variant. Release notes list dependency/security fixes and built-in safeguards for exposed control ports, but that is not a substitute for an independent audit. It's a custom Rust/V8 renderer and CDP server, so adds a substantial surface and does not replace required Chrome/Playwright form workflows. Not installed: no evidence it beats Playwright for our sources.
- [Firecrawl](https://github.com/firecrawl/firecrawl): AGPL-3.0 for the main project; the repo's self-host flow uses Docker Compose with multiple services. The latest visible release page shows v2.11.0 from 19 Jun 2026; Windows local build was not tested. Larger dependency and operational footprint than direct Playwright; no security audit completed. Not installed or selected. Cloud tiers are excluded.

Decision: use plain permitted HTTP/feeds and Playwright first. Revisit either optional fetcher only after a measured public-page comparison and source-permission check. Neither is used for login or applying.
