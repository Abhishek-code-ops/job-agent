"""Remotive adapter: official public JSON API with attribution requirements."""
from __future__ import annotations

import urllib.parse

from . import base

NAME = "Remotive"
API_URL = "https://remotive.com/api/remote-jobs"
TERMS_URL = "https://remotive.com/api-documentation"
LOGIN_REQUIRED = False
RATE_LIMIT = "One request per run; 1 request/second throttle. Jobs are delayed 24 hours by the API."
ATTRIBUTION = (
    "Link back to the Remotive job URL and mention Remotive as the source. "
    "Do not republish Remotive jobs to third-party job boards."
)


def fetch(*, country: str = "", category: str = "", app_id: str = "", api_key: str = "") -> list[dict]:
    url = f"{API_URL}?{urllib.parse.urlencode({'limit': '100'})}"
    _status, _content_type, body, final_url = base.request(url, source=NAME, min_interval=1.0)
    payload = base.parse_json(body, source=NAME, url=final_url)
    if not isinstance(payload, dict):
        raise base.SourceError(NAME, "expected a JSON object", url=final_url)

    jobs: list[dict] = []
    for item in payload.get("jobs") or []:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        job_url = item.get("url")
        if not title or not job_url:
            continue
        tags = item.get("tags") or []
        if category and not (
            base.matches_text(item.get("category"), category)
            or base.matches_any(tags, category)
            or base.matches_text(title, category)
        ):
            continue
        location = item.get("candidate_required_location")
        if not base.location_matches(location, country):
            continue
        record = base.job_record(
            title=title,
            company=item.get("company_name"),
            url=job_url,
            location=location,
            description=item.get("description"),
            date_posted=item.get("publication_date"),
            employment_type=item.get("job_type"),
            source=final_url,
            source_id=str(item.get("id")) if item.get("id") is not None else None,
            tags=tags or None,
            extra={"salary_text": item.get("salary")},
        )
        if record:
            jobs.append(record)
    return jobs
