"""Remote OK adapter: official public JSON feed, no login or key."""
from __future__ import annotations

from . import base

NAME = "Remote OK"
BASE_URL = "https://remoteok.com/api"
TERMS_URL = "https://remoteok.com/legal"
LOGIN_REQUIRED = False
RATE_LIMIT = "One feed request per run; 1 request/second throttle."
ATTRIBUTION = "Link back to the Remote OK job URL and mention Remote OK as the source."


def fetch(*, country: str = "", category: str = "", app_id: str = "", api_key: str = "") -> list[dict]:
    _status, _content_type, body, final_url = base.request(BASE_URL, source=NAME, min_interval=1.0)
    payload = base.parse_json(body, source=NAME, url=final_url)
    if not isinstance(payload, list):
        raise base.SourceError(NAME, "expected a JSON array", url=final_url)

    jobs: list[dict] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        title = item.get("position")
        url = item.get("url")
        if not title or not url:
            # The first element is Remote OK's legal notice, not a job.
            continue
        tags = item.get("tags") or []
        if category and not (base.matches_text(title, category) or base.matches_any(tags, category)):
            continue
        if not base.location_matches(item.get("location"), country):
            continue
        # Remote OK uses 0 for "not supplied"; keep it unknown, not a fake salary.
        salary_min = item.get("salary_min") or None
        salary_max = item.get("salary_max") or None
        record = base.job_record(
            title=title,
            company=item.get("company"),
            url=url,
            location=item.get("location"),
            description=item.get("description"),
            date_posted=item.get("date"),
            source=final_url,
            salary_min=salary_min,
            salary_max=salary_max,
            source_id=str(item.get("id")) if item.get("id") is not None else None,
            tags=tags or None,
            apply_url=item.get("apply_url"),
        )
        if record:
            jobs.append(record)
    return jobs
