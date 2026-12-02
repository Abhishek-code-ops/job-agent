# Source Registry

Local source registry view. Null counts mean no successful search has been recorded; untested sources stay disabled.

| name | base_url | country_coverage_json | job_categories_json | method | login_needed | apply_support | last_successful_search | jobs_found | relevant_jobs | duplicates | last_error | health | enabled |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Adzuna | https://developer.adzuna.com/ | country-specific; India market available, confirm in API, global varies by market | general jobs | API | yes | manual | — | — | — | — | — | untested | no |
| Arbeitnow | https://www.arbeitnow.com/api/job-board-api | Europe, United Kingdom endpoint; India coverage unclear | general, remote, visa sponsorship filter | API | no | manual | — | — | — | — | — | untested | no |
| Gmail job alerts | https://gmail.googleapis.com/gmail/v1/users/me/messages | depends on user's subscriptions | subscribed job alerts | email alert | yes | none | — | — | — | — | — | untested | no |
| Hacker News Who is hiring | https://news.ycombinator.com/ | global posts; no guaranteed India coverage | community postings | API | no | manual | — | — | — | — | — | untested | no |
| Jobicy | https://jobicy.com/api/jobs | remote international; per-job country eligibility varies | remote jobs | API | no | manual | — | — | — | — | — | untested | no |
| Jooble | https://in.jooble.org/api/about | India endpoint/key is country-specific | general jobs | API | yes | manual | — | — | — | — | — | untested | no |
| The Muse | https://www.themuse.com/developers/api/v2 | predominantly United States; India coverage unverified | general jobs, companies, career content | API | yes | manual | — | — | — | — | — | untested | no |
| boards.greenhouse.io | https://boards.greenhouse.io/airbnb | — | — | browser | no | auto | — | — | — | — | page fetch: URLError: <urlopen error [Errno 11001] getaddrinfo failed>; No jobs extracted; source remains inactive; Activation withheld: require extracted jobs, an allowing robots policy, and a successful terms-page check | error | no |
