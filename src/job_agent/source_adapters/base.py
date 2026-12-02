"""Shared HTTP, retry/backoff, rate-limit and normalization helpers.

The public interface stays ``sources.fetch_aggregator(name, ...)``; these
helpers only support the isolated adapter modules behind it.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

USER_AGENT = "LocalJobAgent/0.1 (personal read-only job search)"
DEFAULT_TIMEOUT = 15
DEFAULT_RETRIES = 3
BACKOFF_BASE = 0.5
MAX_BACKOFF = 8.0
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_BODY_BYTES = 5_000_000

_last_request_at: dict[str, float] = {}


class SourceError(RuntimeError):
    """A source failed in a way the caller can report without crashing a run."""

    def __init__(self, source: str, message: str, *, url: str = "", status: int | None = None):
        self.source = source
        self.url = url
        self.status = status
        detail = f"{source}: {message}"
        if status is not None:
            detail += f" (HTTP {status})"
        if url:
            detail += f" [{url}]"
        super().__init__(detail)


def reset_rate_limiter() -> None:
    """Clear per-host throttling state (used by tests and long-lived workers)."""
    _last_request_at.clear()


def _throttle(url: str, min_interval: float, *, clock=time.monotonic, sleep=time.sleep) -> None:
    if min_interval <= 0:
        return
    host = urllib.parse.urlsplit(url).netloc.lower()
    last = _last_request_at.get(host)
    if last is not None:
        wait = min_interval - (clock() - last)
        if wait > 0:
            sleep(wait)
    _last_request_at[host] = clock()


def _retry_after(exc: urllib.error.HTTPError) -> float | None:
    value = exc.headers.get("Retry-After") if exc.headers else None
    try:
        return min(MAX_BACKOFF, max(0.0, float(value)))
    except (TypeError, ValueError):
        return None


def request(
    url: str,
    *,
    source: str = "source",
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    headers: dict[str, str] | None = None,
    min_interval: float = 1.0,
    sleep=time.sleep,
):
    """Fetch a public http(s) URL with a timeout, bounded retries and backoff.

    Retries only transient HTTP statuses and network errors.  A caller-supplied
    ``Retry-After`` header is honoured up to ``MAX_BACKOFF``.
    """
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise SourceError(source, "only public http(s) URLs without embedded credentials are allowed", url=url)
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, application/rss+xml, application/xml, text/xml, */*",
    }
    if headers:
        request_headers.update(headers)

    for attempt in range(retries + 1):
        _throttle(url, min_interval, sleep=sleep)
        req = urllib.request.Request(url, headers=request_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read(MAX_BODY_BYTES)
                return response.status, response.headers.get("Content-Type", ""), body, response.geturl()
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRY_STATUS or attempt >= retries:
                raise SourceError(source, "request failed", url=url, status=exc.code) from exc
            sleep(_retry_after(exc) or min(MAX_BACKOFF, BACKOFF_BASE * (2**attempt)))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt >= retries:
                raise SourceError(source, f"request failed: {type(exc).__name__}", url=url) from exc
            sleep(min(MAX_BACKOFF, BACKOFF_BASE * (2**attempt)))
    raise SourceError(source, "request failed after retries", url=url)


def parse_json(body: bytes, *, source: str, url: str = "") -> Any:
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceError(source, "invalid JSON response", url=url) from exc


def parse_xml(body: bytes, *, source: str, url: str = "") -> ET.Element:
    try:
        return ET.fromstring(body)
    except ET.ParseError as exc:
        raise SourceError(source, "invalid XML response", url=url) from exc


def text(node: ET.Element, tag: str) -> str | None:
    """Read a plain or namespaced RSS/Atom child and return stripped text."""
    value = node.findtext(tag)
    if value is None:
        value = node.findtext(f"{{*}}{tag}")
    if value is None:
        return None
    value = value.strip()
    return value or None


def matches_text(value: str | None, query: str | None) -> bool:
    if not query:
        return True
    return query.casefold() in (value or "").casefold()


def matches_any(values: list | tuple | None, query: str | None) -> bool:
    if not query:
        return True
    return any(query.casefold() in str(value).casefold() for value in (values or []))


def location_matches(location: str | None, country: str | None) -> bool:
    """Apply a conservative country filter without inventing a location.

    Unknown locations and global/remote wording are kept rather than guessed.
    Two-letter codes are expanded so ``in`` does not match arbitrary words.
    """
    if not country or not location:
        return True
    aliases = {
        "in": "india",
        "us": "united states",
        "usa": "united states",
        "uk": "united kingdom",
        "gb": "united kingdom",
        "ca": "canada",
        "de": "germany",
        "au": "australia",
        "sg": "singapore",
        "ae": "united arab emirates",
    }
    term = aliases.get(country.strip().casefold(), country.strip().casefold())
    folded = location.casefold()
    if term in folded:
        return True
    return any(word in folded for word in ("worldwide", "anywhere", "global", "remote"))


def job_record(
    *,
    title: str | None,
    url: str | None,
    source: str,
    company: str | None = None,
    location: str | None = None,
    description: str | None = None,
    date_posted: str | int | float | None = None,
    employment_type: str | None = None,
    remote_mode: str | None = None,
    salary_min: int | float | None = None,
    salary_max: int | float | None = None,
    salary_currency: str | None = None,
    salary_period: str | None = None,
    source_id: str | None = None,
    tags: list | None = None,
    apply_url: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict | None:
    """Normalize one posting; return ``None`` when a required field is absent.

    Required: title and a canonical/source URL.  Every other field is carried
    only when the source supplied it; nothing is inferred from the title.
    """
    if not title or not url:
        return None
    record: dict[str, Any] = {
        "title": str(title).strip(),
        "company": company,
        "url": url,
        "location": location,
        "description": description,
        "date_posted": date_posted,
        "source": source,
    }
    optional = {
        "employment_type": employment_type,
        "remote_mode": remote_mode,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_currency": salary_currency,
        "salary_period": salary_period,
        "source_id": source_id,
        "tags": tags,
        "apply_url": apply_url,
    }
    record.update({key: value for key, value in optional.items() if value is not None})
    if extra:
        record.update({key: value for key, value in extra.items() if value is not None})
    return record
