# ATS Compatibility

Discovery evidence here reflects URL signatures and API probes in the Add Website backend. Apply support reflects existing Phase 5 modules only where present. A URL match is not a successful live source test. No submit behavior is enabled by this table.

| ATS | Discovery status | Apply status | Tested date | Evidence |
|---|---|---|---|---|
| Greenhouse | URL signature unit-tested; live discovery untested | auto (review/approval required by existing adapter) | untested | boards.greenhouse.io / boards-api.greenhouse.io |
| Lever | URL signature unit-tested; live discovery untested | auto (review/approval required by existing adapter) | untested | jobs.lever.co / api.lever.co |
| Ashby | URL signature unit-tested; live discovery untested | auto (review/approval required by existing adapter) | untested | jobs.ashbyhq.com / posting-api.ashbyhq.com |
| Workable | URL signature unit-tested; live discovery untested | auto (review/approval required by existing adapter) | untested | apply.workable.com |
| SmartRecruiters | URL signature unit-tested; live discovery untested | manual | untested | careers.smartrecruiters.com / api.smartrecruiters.com |
| Recruitee | URL signature unit-tested; live discovery untested | manual | untested | recruitee.com |
| Breezy | URL signature unit-tested; live discovery untested | manual | untested | breezy.hr |
| JazzHR | URL signature unit-tested; live discovery untested | manual | untested | applytojob.com / jazz.co |
| Jobvite | URL signature unit-tested; live discovery untested | manual | untested | jobvite.com |
| Pinpoint | URL signature unit-tested; live discovery untested | manual | untested | pinpointhq.com |
| Rippling | URL signature unit-tested; live discovery untested | manual | untested | rippling.com jobs path |
| Workday | URL signature unit-tested; live discovery untested | manual | untested | myworkdayjobs.com |
| iCIMS | URL signature unit-tested; live discovery untested | manual | untested | icims.com |
| Taleo | URL signature unit-tested; live discovery untested | manual | untested | taleo.net |
| Oracle Recruiting | URL path heuristic unit-tested; live discovery untested | manual | untested | oraclecloud.com HCM UI path |
| SuccessFactors | URL signature unit-tested; live discovery untested | manual | untested | successfactors.com |

The universal JSON-LD adapter is ATS-independent and extracts `schema.org/JobPosting` blocks from listing pages. Live browser rendering requires Playwright and Chromium installed locally; if unavailable or a page still yields no jobs, the source stays inactive.
