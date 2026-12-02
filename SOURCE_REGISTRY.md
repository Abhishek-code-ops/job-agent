# Source Registry

Local source registry view. Null counts mean no successful search has been recorded; untested sources stay disabled. Rows with a live-test date were verified on 2026-12-02 through the official public API or feed; run `python run.py fetch-source <name>` to persist the counts in the local database.

| name | base_url | country_coverage_json | job_categories_json | method | login_needed | apply_support | last_successful_search | jobs_found | relevant_jobs | duplicates | last_error | health | enabled |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Adzuna | https://developer.adzuna.com/ | country-specific; India market available, confirm in API, global varies by market | general jobs | API | yes | manual | — | — | — | — | not tested: free API key not present in this checkout | untested | no |
| Arbeitnow | https://www.arbeitnow.com/api/job-board-api | Europe, United Kingdom endpoint; India coverage unclear | general, remote, visa sponsorship filter | API | no | manual | — | — | — | — | — | untested | no |
| Gmail job alerts | https://gmail.googleapis.com/gmail/v1/users/me/messages | depends on user's subscriptions | subscribed job alerts | email alert | yes | none | — | — | — | — | — | untested | no |
| Hacker News Who is hiring | https://news.ycombinator.com/ | global posts; no guaranteed India coverage | community postings | API | no | manual | — | — | — | — | — | untested | no |
| Himalayas | https://himalayas.app/jobs/api | global remote feed; country filter on the search endpoint | remote jobs, engineering, data, design, marketing, support | API | no | manual | 2026-12-02T08:50:59+00:00 | 20 | — | — | — | healthy | yes |
| Jobicy | https://jobicy.com/api/jobs | remote international; per-job country eligibility varies | remote jobs | API | no | manual | — | — | — | — | — | untested | no |
| Jooble | https://in.jooble.org/api/about | India endpoint/key is country-specific | general jobs | API | yes | manual | — | — | — | — | not tested: free API key not present in this checkout | untested | no |
| Remote OK | https://remoteok.com/api | global remote feed; per-job location restrictions | remote jobs, engineering, design, marketing, support, sales | API | no | manual | 2026-12-02T08:50:59+00:00 | 100 | — | — | — | healthy | yes |
| Remotive | https://remotive.com/api/remote-jobs | global remote feed; per-job candidate_required_location | remote jobs, software development, design, marketing, customer support | API | no | manual | 2026-12-02T08:50:59+00:00 | 16 | — | — | — | healthy | yes |
| The Muse | https://www.themuse.com/developers/api/v2 | predominantly United States; India coverage unverified | general jobs, companies, career content | API | yes | manual | — | — | — | — | public jobs API returned HTTP 404; closed November 2026 | unsupported | no |
| We Work Remotely | https://weworkremotely.com/remote-jobs.rss | global remote feed; per-job region restrictions | remote jobs, programming, design, marketing, customer support, sales | RSS | no | manual | 2026-12-02T08:50:59+00:00 | 100 | — | — | — | healthy | yes |
| boards.greenhouse.io | https://boards.greenhouse.io/airbnb | — | — | browser | no | auto | — | — | — | — | page fetch: URLError: <urlopen error [Errno 11001] getaddrinfo failed>; No jobs extracted; source remains inactive; Activation withheld: require extracted jobs, an allowing robots policy, and a successful terms-page check | error | no |
