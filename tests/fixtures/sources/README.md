# Source adapter fixtures

Captured on 2026-12-02 from the official public endpoints:

- `remoteok.json` — <https://remoteok.com/api> (legal-notice element plus two jobs)
- `weworkremotely.xml` — <https://weworkremotely.com/remote-jobs.rss> (two items)
- `remotive.json` — <https://remotive.com/api/remote-jobs?limit=100> (two jobs)
- `himalayas.json` — <https://himalayas.app/jobs/api?limit=2> (two jobs)

Each file is reduced to two records to keep the repository small; field names and
values are unchanged. Descriptions are public job-ad text and may contain an
employer contact address. No account data, OAuth token, inbox content or user
personal data is included. Tests replace the HTTP layer and do not call the
network.
