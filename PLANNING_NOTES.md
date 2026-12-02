# Risks and unresolved decisions

- The two reference files in `/docs` are empty. The master prompt has since been supplied; this plan uses its phase sequence and the earlier pasted tier list as the requirements baseline.
- Phase 1 creates the forward-compatible schema, but tier workflows stay deferred. In particular, do not implement all feature-register rows simply because their tables exist.
- ATS auto-submit is limited to named ATS hosts and requires dashboard approval by default. Any automatic mode is an explicit user opt-in. Assisted Fill is separate: it always stops before Submit. This distinction must remain visible in future controls.
- The local Nemotron model is installed but is 25 GB, larger than 12 GB VRAM. The instruction to benchmark only models fitting 12 GB conflicts with including that model; it is recorded as excluded unless the hardware constraint changes.
- Python 3.11 is specified, but only Python 3.12.10 is currently installed. Current checks pass on 3.12; compatibility with 3.11 remains to verify.
- The repo's `/docs` backlog files are empty, so any details expected from those docs are still missing.
- Phase 6 cloud work conflicts with the current ₹0 / no cloud spend rule unless free, policy-permitted hosting exists. Docker is only a packaging scaffold; no cloud is enabled.
- Obscura's standard Windows build is non-stealth, but it is a custom browser and is not a Playwright/Chrome form driver. It was not installed or benchmarked. Firecrawl is AGPL-3.0 and operationally larger; its Windows setup was not tested. Neither is selected without a measured win over plain Playwright.
- Profile fields and resume evidence remain pending until the user confirms them. Answer-bank entries are only accepted when the user supplies the exact answer.
