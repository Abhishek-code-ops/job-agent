"""Himalayas adapter: official free JSON API, optional key for higher limits."""
from __future__ import annotations

import urllib.parse
from datetime import datetime, timezone

from . import base

NAME = "Himalayas"
BROWSE_URL = "https://himalayas.app/jobs/api"
SEARCH_URL = "https://himalayas.app/jobs/api/search"
TERMS_URL = "https://himalayas.app/terms#api"
LOGIN_REQUIRED = False
RATE_LIMIT = (
    "No key: lower limits. Free key: 60 requests/minute and 10,000/day. "
    "One request per run with a 1 request/second throttle."
)
ATTRIBUTION = (
    "Credit Himalayas with a visible source link and use the supplied "
    "applicationLink for every Apply action."
)


def _posted_at(value) -> str | None:
    """Keep the raw epoch separately; expose an ISO UTC value for the model."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return str(value)


def fetch(*, country: str = "", category: str = "", app_id: str = "", api_key: str = "") -> list[dict]:
    params: dict[str, str] = {}
    if country or category:
        if country:
            params["country"] = country
        if category:
            params["q"] = category
        params["page"] = "1"
        url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    else:
        params["limit"] = "20"
        url = f"{BROWSE_URL}?{urllib.parse.urlencode(params)}"

    headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
    _status, _content_type, body, final_url = base.request(
        url, source=NAME, headers=headers, min_interval=1.0
    )
    payload = base.parse_json(body, source=NAME, url=final_url)
    if not isinstance(payload, dict):
        raise base.SourceError(NAME, "expected a JSON object", url=final_url)

    jobs: list[dict] = []
    for item in payload.get("jobs") or []:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        canonical = item.get("guid") or item.get("applicationLink")
        if not title or not canonical:
            continue
        restrictions = item.get("locationRestrictions") or []
        location = ", ".join(str(value) for value in restrictions) or None
        record = base.job_record(
            title=title,
            company=item.get("companyName"),
            url=canonical,
            location=location,
            description=item.get("description"),
            date_posted=_posted_at(item.get("pubDate")),
            employment_type=item.get("employmentType"),
            salary_min=item.get("minSalary"),
            salary_max=item.get("maxSalary"),
            salary_currency=item.get("currency"),
            salary_period=item.get("salaryPeriod"),
            source=final_url,
            source_id=item.get("guid") or canonical,
            tags=item.get("categories") or None,
            apply_url=item.get("applicationLink"),
            extra={
                "date_posted_epoch": item.get("pubDate"),
                "expires_at": item.get("expiryDate"),
                "seniority": item.get("seniority"),
            },
        )
        if record:
            jobs.append(record)
    return jobs
