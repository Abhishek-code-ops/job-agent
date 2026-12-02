"""We Work Remotely adapter: official public RSS feed, attribution required."""
from __future__ import annotations

from . import base

NAME = "We Work Remotely"
FEED_URL = "https://weworkremotely.com/remote-jobs.rss"
TERMS_URL = "https://weworkremotely.com/remote-job-rss-feed"
LOGIN_REQUIRED = False
RATE_LIMIT = "Feed TTL is 60 seconds; one request per run with a 1 request/second throttle."
ATTRIBUTION = "Attribute each link back to We Work Remotely."


def _split_company(title: str) -> tuple[str | None, str]:
    """The public feed titles are ``Company: Role``; keep unknown shapes intact."""
    company, separator, role = title.partition(": ")
    if separator and company.strip() and role.strip():
        return company.strip(), role.strip()
    return None, title.strip()


def fetch(*, country: str = "", category: str = "", app_id: str = "", api_key: str = "") -> list[dict]:
    _status, _content_type, body, final_url = base.request(FEED_URL, source=NAME, min_interval=1.0)
    root = base.parse_xml(body, source=NAME, url=final_url)

    jobs: list[dict] = []
    for item in root.findall(".//item"):
        title = base.text(item, "title")
        link = base.text(item, "link") or base.text(item, "guid")
        if not title or not link:
            continue
        feed_category = base.text(item, "category")
        if category and not (
            base.matches_text(feed_category, category) or base.matches_text(title, category)
        ):
            continue
        region = base.text(item, "region")
        if not base.location_matches(region, country):
            continue
        company, role = _split_company(title)
        record = base.job_record(
            title=role,
            company=company,
            url=link,
            location=region,
            description=base.text(item, "description"),
            date_posted=base.text(item, "pubDate"),
            employment_type=base.text(item, "type"),
            source=final_url,
            source_id=base.text(item, "guid") or link,
            tags=[feed_category] if feed_category else None,
            extra={"expires_at": base.text(item, "expires_at")},
        )
        if record:
            jobs.append(record)
    return jobs
