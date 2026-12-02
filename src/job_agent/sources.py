"""Public, read-only job source discovery and schema.org JobPosting adapter."""
from __future__ import annotations

import ipaddress
import hashlib
import base64
import json
import xml.etree.ElementTree as ET
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

from sqlalchemy import insert, or_, select, update

from .db import metadata

ATS_PATTERNS = {
    "Greenhouse": (r"greenhouse\.io", r"greenhouse\.com"), "Lever": (r"lever\.co",),
    "Ashby": (r"ashbyhq\.com",), "Workable": (r"workable\.com",),
    "SmartRecruiters": (r"smartrecruiters\.com",), "Recruitee": (r"recruitee\.com",),
    "Breezy": (r"breezy\.hr",), "JazzHR": (r"applytojob\.com", r"jazz\.co"),
    "Jobvite": (r"jobvite\.com",), "Pinpoint": (r"pinpointhq\.com",),
    "Rippling": (r"rippling\.com.*(?:jobs|careers)",), "Workday": (r"myworkdayjobs\.com",),
    "iCIMS": (r"icims\.com",), "Taleo": (r"taleo\.net",),
    "Oracle Recruiting": (r"oraclecloud\.com/.*hcmui",), "SuccessFactors": (r"successfactors\.(?:com|eu)",),
}
ATS_MARKERS = {
    "Greenhouse": (r"gh_jid", r"boards-api\.greenhouse\.io", r"greenhouse job board"),
    "Lever": (r"lever-jobs-container", r"jobs\.lever\.co"),
    "Ashby": (r"ashby-job-posting", r"jobs\.ashbyhq\.com"),
    "Workable": (r"workable-job-board", r"apply\.workable\.com"),
    "SmartRecruiters": (r"smartrecruiters-careers", r"careers\.smartrecruiters\.com"),
    "Recruitee": (r"recruitee-careers", r"\.recruitee\.com"),
    "Breezy": (r"breezy-hr", r"\.breezy\.hr"),
    "JazzHR": (r"applytojob\.com", r"jazzhr"),
    "Jobvite": (r"jobvite",), "Pinpoint": (r"pinpointhq",),
    "Rippling": (r"rippling.*(?:careers|job-board)",),
    "Workday": (r"wd-job", r"wd\d+\.myworkdayjobs\.com", r"data-automation-id=[\"']jobTitle"),
    "iCIMS": (r"icims",), "Taleo": (r"taleo",),
    "Oracle Recruiting": (r"oraclecloud.*hcmui",), "SuccessFactors": (r"successfactors",),
}
ATS_APIS = {
    "Greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "Lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "Ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
    "SmartRecruiters": "https://api.smartrecruiters.com/v1/companies/{slug}/postings",
}
USER_AGENT = "LocalJobAgent/0.1 (public job discovery; contact: local user agent)"


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts, self.links, self.text = [], [], []
        self._script = False
        self._jsonld = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag.lower() == "script":
            self._script = True
            self._jsonld = "ld+json" in a.get("type", "").lower()
            if self._jsonld:
                self.scripts.append("")
        if tag.lower() == "link":
            self.links.append(a)

    def handle_endtag(self, tag):
        if tag.lower() == "script":
            self._script = self._jsonld = False

    def handle_data(self, data):
        if self._script and self._jsonld and self.scripts:
            self.scripts[-1] += data
        elif not self._script:
            self.text.append(data)


class AlertHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = []
        self.href = None
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            self.href = dict(attrs).get("href")
            self.text = []

    def handle_data(self, data):
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self.href:
            title = re.sub(r"\s+", " ", " ".join(self.text)).strip()
            self.results.append((self.href, title))
            self.href = None
            self.text = []


def _public_http_url(url: str) -> str:
    p = urllib.parse.urlsplit(url.strip())
    if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
        raise ValueError("Only public http(s) URLs without embedded credentials are allowed")
    host = p.hostname.encode("idna").decode("ascii").lower()
    try:
        ips = [ipaddress.ip_address(host)] if not any(c.isalpha() for c in host) else [ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, None)]
        if any(not x.is_global for x in ips):
            raise ValueError("Local or non-public URLs are not allowed")
    except socket.gaierror:
        pass
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path or "/", p.query, ""))


def detect_ats(url: str, page_markers: str = "") -> str | None:
    url_value = url.lower()
    markers = page_markers.lower()
    for ats, patterns in ATS_PATTERNS.items():
        if any(re.search(pattern, url_value) for pattern in patterns):
            return ats
        if any(re.search(pattern, markers) for pattern in ATS_MARKERS.get(ats, ())):
            return ats
    return None


def _walk_jobposting(node):
    if isinstance(node, list):
        for item in node:
            yield from _walk_jobposting(item)
    elif isinstance(node, dict):
        typ = node.get("@type", [])
        if isinstance(typ, str):
            typ = [typ]
        if any(str(t).lower().endswith("jobposting") for t in typ):
            yield node
        if "@graph" in node:
            yield from _walk_jobposting(node["@graph"])


def extract_jsonld_jobs(html: str, page_url: str = "") -> list[dict]:
    parser = PageParser()
    parser.feed(html)
    jobs = []
    for block in parser.scripts:
        try:
            data = json.loads(block.strip())
        except (json.JSONDecodeError, TypeError):
            continue
        for item in _walk_jobposting(data):
            org = item.get("hiringOrganization") or {}
            location = item.get("jobLocation") or item.get("jobLocationType")
            if isinstance(location, list):
                location = [x.get("address", x) if isinstance(x, dict) else x for x in location]
            if isinstance(location, dict):
                location = location.get("address", location)
            url = item.get("url") or item.get("sameAs") or page_url
            jobs.append({"title": item.get("title"), "company": org.get("name") if isinstance(org, dict) else None,
                         "company_url": (org.get("sameAs") or org.get("url")) if isinstance(org, dict) else None,
                         "url": urllib.parse.urljoin(page_url, url), "description": item.get("description"),
                         "date_posted": item.get("datePosted"), "valid_through": item.get("validThrough"),
                         "employment_type": item.get("employmentType"), "location": location,
                         "source": page_url, "schema_type": "JobPosting"})
    return jobs


def _fetch(url: str, timeout: int = 15):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json,application/rss+xml,application/atom+xml"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final = _public_http_url(resp.geturl())
        return resp.status, resp.headers.get("Content-Type", ""), resp.read(3_000_000), final


def _slug_for(ats: str, url: str) -> str | None:
    p = urllib.parse.urlsplit(url)
    parts = [x for x in p.path.split("/") if x]
    if not parts:
        return None
    if ats == "Greenhouse" and parts[0] in {"boards", "embed", "job-boards"} and len(parts) > 1:
        return parts[1]
    if ats == "Lever" and parts[0] in {"company", "careers", "jobs"} and len(parts) > 1:
        return parts[1]
    if ats == "Ashby" and parts[0] in {"careers", "jobs"} and len(parts) > 1:
        return parts[1]
    if ats == "SmartRecruiters" and parts[0] in {"careers", "company"} and len(parts) > 1:
        return parts[1]
    return parts[0]


def _jobs_from_api(ats, slug):
    template = ATS_APIS.get(ats)
    if not template or not slug:
        return None, None
    endpoint = template.format(slug=urllib.parse.quote(slug, safe="-_."))
    try:
        status, ctype, raw, _ = _fetch(endpoint)
        payload = json.loads(raw)
        entries = payload.get("jobs", payload.get("content", [])) if isinstance(payload, dict) else payload
        if not isinstance(entries, list):
            return endpoint, []
        results = []
        for item in entries:
            if ats == "Greenhouse":
                loc = (item.get("location") or {}).get("name") if isinstance(item.get("location"), dict) else item.get("location")
                results.append({"title": item.get("title"), "company": slug, "url": item.get("absolute_url"), "location": loc, "description": item.get("content"), "source": endpoint})
            elif ats == "Lever":
                loc = (item.get("categories") or {}).get("location") if isinstance(item.get("categories"), dict) else item.get("location")
                results.append({"title": item.get("text"), "company": slug, "url": item.get("hostedUrl"), "location": loc, "description": item.get("descriptionPlain"), "source": endpoint})
            elif ats == "Ashby":
                loc = item.get("location") or item.get("locationName")
                results.append({"title": item.get("title"), "company": item.get("team") or slug, "url": item.get("jobUrl"), "location": loc, "description": item.get("descriptionHtml"), "source": endpoint})
            else:
                loc = (item.get("location") or {}).get("city") if isinstance(item.get("location"), dict) else item.get("location")
                results.append({"title": item.get("name"), "company": slug, "url": item.get("ref"), "location": loc, "description": item.get("jobAd", {}).get("sections", {}).get("jobDescription", {}).get("text"), "source": endpoint})
        return endpoint, results
    except Exception:
        return endpoint, None


def _browser_render(url: str) -> str | None:
    """Render a public listing with ordinary Playwright Chromium, when installed."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20_000)
            page.wait_for_timeout(1200)
            return page.content()
        finally:
            browser.close()


def _feed_jobs(feed_url: str) -> list[dict]:
    try:
        _, _, raw, final = _fetch(feed_url)
        root = ET.fromstring(raw)
        jobs = []
        for entry in root.findall(".//item") + root.findall(".//{*}entry"):
            title = entry.findtext("title") or entry.findtext("{*}title")
            link_node = entry.find("link")
            if link_node is None:
                link_node = entry.find("{*}link")
            link = (link_node.text if link_node is not None and link_node.text else (link_node.get("href") if link_node is not None else ""))
            raw_desc = (
                entry.findtext("description")
                or entry.findtext("{*}content")
                or entry.findtext("{*}summary")
                or ""
            )
            desc = re.sub(r"<[^>]+>", " ", raw_desc)
            desc = re.sub(r"\s+", " ", desc).strip()
            loc = entry.findtext("location") or entry.findtext("{*}location")
            pub_date = entry.findtext("pubDate") or entry.findtext("{*}published") or entry.findtext("{*}updated")
            if title and link:
                jobs.append({
                    "title": title.strip(),
                    "url": urllib.parse.urljoin(final, link.strip()),
                    "description": desc,
                    "location": loc.strip() if loc else None,
                    "date_posted": pub_date.strip() if pub_date else None,
                    "source": final,
                })
        return jobs
    except Exception:
        return []


def inspect_website(url: str, *, activate: bool = False, engine=None) -> dict:
    """Probe a user-supplied public careers/listing URL. Activation needs real extracted jobs."""
    url = _public_http_url(url)
    p = urllib.parse.urlsplit(url)
    evidence = []
    errors = []
    status = "discovery only"
    html = ""
    try:
        code, ctype, body, final_url = _fetch(url)
        html = body.decode("utf-8", "replace")
        evidence.append({"type": "page", "url": final_url, "http_status": code, "content_type": ctype})
        url = final_url
    except Exception as exc:
        errors.append(f"page fetch: {type(exc).__name__}: {exc}")
    ats = detect_ats(url, html[:300_000])
    parser = PageParser()
    parser.feed(html)
    api_url, api_jobs = _jobs_from_api(ats, _slug_for(ats, url)) if ats else (None, None)
    if api_url:
        evidence.append({"type": "api_probe", "url": api_url, "result": ("jobs returned" if api_jobs else "success, zero jobs") if api_jobs is not None else "unavailable or failed"})
    jobs = api_jobs or extract_jsonld_jobs(html, url)
    feed_jobs = []
    feed_links = [link.get("href") for link in parser.links if link.get("href") and ("rss" in link.get("type", "").lower() or "atom" in link.get("type", "").lower() or "json" in link.get("type", "").lower())]
    for href in feed_links[:3]:
        feed_url = urllib.parse.urljoin(url, href)
        parsed_feed = _feed_jobs(feed_url)
        evidence.append({"type": "feed_probe", "url": feed_url, "jobs": len(parsed_feed)})
        if parsed_feed:
            feed_jobs = parsed_feed
            break
    jobs = jobs or feed_jobs
    if not jobs and not api_jobs:
        try:
            rendered = _browser_render(url)
            if rendered:
                html = rendered
                jobs = extract_jsonld_jobs(html, url)
                if jobs:
                    evidence.append({"type": "browser_render", "engine": "Playwright Chromium", "result": f"extracted {len(jobs)} jobs"})
        except Exception as exc:
            evidence.append({"type": "browser_render", "engine": "Playwright Chromium", "result": f"failed: {type(exc).__name__}"})
    method = "API" if api_jobs else ("feed" if feed_jobs else ("JSON-LD" if jobs else "browser"))
    if jobs:
        evidence.append({"type": "test_extraction", "jobs": len(jobs), "sample_titles": [j.get("title") for j in jobs[:3]]})
        status = "active" if activate else "discovery only"
    else:
        errors.append("No jobs extracted; source remains inactive")
        status = "unsupported" if not ats else "discovery only"
    robots_url = urllib.parse.urlunsplit((p.scheme, p.netloc, "/robots.txt", "", ""))
    terms_url = next((urllib.parse.urljoin(url, link.get("href", "")) for link in parser.links if "terms" in (link.get("rel", "") + " " + link.get("href", "")).lower()), urllib.parse.urlunsplit((p.scheme, p.netloc, "/terms", "", "")))
    robots_allowed = None
    terms_checked = False
    terms_allowed = True
    for label, probe in (("robots", robots_url), ("terms", terms_url)):
        try:
            code, ctype, body, final = _fetch(probe)
            evidence.append({"type": label, "url": final, "http_status": code, "excerpt": body[:1200].decode("utf-8", "replace")})
            if label == "robots":
                robot_parser = urllib.robotparser.RobotFileParser()
                robot_parser.set_url(final)
                robot_parser.parse(body.decode("utf-8", "replace").splitlines())
                robots_allowed = robot_parser.can_fetch("*", url)
            else:
                terms_checked = code == 200
                terms_text = body.decode("utf-8", "replace")
                clauses = [r"(?:prohibit\w*|not permitted|not allowed|must not|may not).{0,120}(?:scrap\w*|crawling|automated access|data extract\w*)",
                           r"(?:scrap\w*|crawling|automated access|data extract\w*).{0,120}(?:prohibit\w*|not permitted|not allowed|must not|may not)"]
                terms_allowed = not any(re.search(pattern, terms_text, re.I | re.S) for pattern in clauses)
                evidence[-1]["policy_result"] = "prohibitive automation language detected" if not terms_allowed else "page fetched; review the linked excerpt before use"
        except urllib.error.HTTPError as exc:
            evidence.append({"type": label, "url": probe, "http_status": exc.code, "result": "not available at probed URL"})
            if label == "robots" and exc.code in (404, 410):
                robots_allowed = True
        except Exception as exc:
            evidence.append({"type": label, "url": probe, "result": f"check failed: {type(exc).__name__}"})
    allowed_to_enable = bool(jobs and robots_allowed is True and terms_checked and terms_allowed)
    if activate and not allowed_to_enable:
        status = "discovery only"
        errors.append("Activation withheld: require extracted jobs, an allowing robots policy, and a successful terms-page check")
    result = {"name": p.hostname, "url": url, "ats": ats, "method": method, "status": status, "enabled": bool(activate and allowed_to_enable), "jobs": jobs[:50], "job_count": len(jobs), "evidence": evidence, "errors": errors, "robots_url": robots_url, "terms_url": terms_url}
    if engine is not None:
        save_inspection(engine, result)
    return result


def save_inspection(engine, result):
    from . import domain_filter

    t = metadata.tables["sources"]
    now = datetime.now(timezone.utc)
    auto_ats = {"Greenhouse", "Lever", "Ashby", "Workable"}
    apply = "auto" if result["ats"] in auto_ats else ("assisted" if result["ats"] else "manual")
    successful_http = any(item.get("type") == "page" and item.get("http_status") for item in result["evidence"]) or any(item.get("type") == "api_probe" and item.get("result") in {"jobs returned", "success, zero jobs"} for item in result["evidence"])
    values = {"name": result["name"], "base_url": result["url"], "terms_url": result["terms_url"], "kind": result["method"].lower(),
              "method": result["method"], "login_needed": False, "apply_support": apply,
              "health": "healthy" if successful_http else "error", "enabled": result["enabled"], "discovery_status": result["status"],
              "jobs_found": result["job_count"] if successful_http else None, "last_successful_search": now if successful_http else None,
              "last_error": "; ".join(result["errors"]) or None, "evidence_json": result["evidence"], "adapter_key": result["ats"]}
    with engine.begin() as conn:
        domain_profile = domain_filter.load_domain_profile(conn)
        enforce_domain = bool(domain_profile.location and domain_profile.enabled_role_families and domain_profile.verified_skills)
        existing = conn.execute(select(t.c.id).where(t.c.base_url == result["url"])).first()
        if existing:
            source_id = existing[0]
            conn.execute(update(t).where(t.c.id == source_id).values(**values))
        else:
            source_id = conn.execute(insert(t).values(**values)).inserted_primary_key[0]
        job_table = metadata.tables["jobs"]
        duplicates = 0
        relevant = 0
        for job in result.get("jobs", []):
            if not job.get("title") or not job.get("url"):
                continue
            if enforce_domain:
                assessment = domain_filter.assess_job_domain(
                    title=job["title"],
                    description=job.get("description") or "",
                    location=job.get("location"),
                    company=job.get("company") or "",
                    domain_profile=domain_profile,
                )
                if not assessment.in_domain:
                    continue
            relevant += 1
            external_id = hashlib.sha256(job["url"].encode("utf-8")).hexdigest()[:40]
            exists = conn.execute(select(job_table.c.id).where(job_table.c.source_id == source_id, job_table.c.external_id == external_id)).first()
            if exists:
                duplicates += 1
                continue
            conn.execute(insert(job_table).values(source_id=source_id, external_id=external_id, title=job["title"], canonical_url=job["url"], description=job.get("description"), location_json=_location_json(job.get("location")), status="open", content_hash=hashlib.sha256((job.get("description") or "").encode("utf-8")).hexdigest()))
        conn.execute(update(t).where(t.c.id == source_id).values(duplicates=duplicates if successful_http else None, jobs_found=len(result.get("jobs", [])) if successful_http else None, relevant_jobs=relevant if successful_http else None, last_checked_at=now))


def record_job_discoveries(engine, job_id: int | None, job_url: str, company_url: str | None = None):
    t = metadata.tables["source_discoveries"]
    candidates = [(job_url, "job_domain"), (company_url, "company_domain")] if company_url else [(job_url, "job_domain")]
    with engine.begin() as conn:
        for url, kind in candidates:
            if not url:
                continue
            try:
                normalized = _public_http_url(url)
                domain = urllib.parse.urlsplit(normalized).hostname
            except ValueError:
                continue
            if conn.execute(select(t.c.id).where(t.c.url == normalized)).first():
                continue
            conn.execute(insert(t).values(url=normalized, domain=domain, discovery_type=kind, source_job_id=job_id, approval_status="pending", evidence_json={"origin": "processed_job"}))


def discover_ats_links(engine, job_id: int | None, page_url: str, html: str):
    """Queue newly encountered ATS career URLs for review; no fetch is performed here."""
    parser = PageParser()
    parser.feed(html)
    found = []
    for link in parser.links:
        href = link.get("href")
        if not href:
            continue
        absolute = urllib.parse.urljoin(page_url, href)
        if detect_ats(absolute) and re.search(r"career|jobs|opening|posting", absolute, re.I):
            found.append(absolute)
    t = metadata.tables["source_discoveries"]
    with engine.begin() as conn:
        for url in dict.fromkeys(found):
            try:
                normalized = _public_http_url(url)
            except ValueError:
                continue
            if conn.execute(select(t.c.id).where(t.c.url == normalized)).first():
                continue
            conn.execute(insert(t).values(url=normalized, domain=urllib.parse.urlsplit(normalized).hostname, discovery_type="ats_career_page", source_job_id=job_id, approval_status="pending", evidence_json={"source_page": page_url}))


def list_discoveries(engine):
    table = metadata.tables["source_discoveries"]
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(select(table).order_by(table.c.id)).mappings()]


def approve_discovery(engine, discovery_id: int):
    table = metadata.tables["source_discoveries"]
    with engine.begin() as conn:
        result = conn.execute(update(table).where(table.c.id == discovery_id, table.c.approval_status == "pending").values(approval_status="approved"))
    return result.rowcount == 1


def render_source_registry(engine, path="SOURCE_REGISTRY.md"):
    rows = list_source_registry(engine)
    cols = ["name", "base_url", "country_coverage_json", "job_categories_json", "method", "login_needed", "apply_support", "last_successful_search", "jobs_found", "relevant_jobs", "duplicates", "last_error", "health", "enabled"]
    def cell(value):
        if value is None:
            return "—"
        if isinstance(value, (dict, list)):
            return ", ".join(str(x) for x in value) if isinstance(value, list) else json.dumps(value, ensure_ascii=False)
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, bool):
            return "yes" if value else "no"
        return str(value).replace("|", "\\|").replace("\n", " ")
    lines = ["# Source Registry", "", "Local source registry view. Null counts mean no successful search has been recorded; untested sources stay disabled.", "", "| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    lines += ["| " + " | ".join(cell(row.get(c)) for c in cols) + " |" for row in rows]
    from pathlib import Path
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def parse_alert_email(subject: str, body: str, source: str | None = None) -> list[dict]:
    """Extract title/link pairs from a user-provided email body without site login/scraping."""
    lines = body.splitlines()
    html_parser = AlertHTMLParser()
    html_parser.feed(body)
    anchor_titles = {href: title for href, title in html_parser.results if href and title}
    matches = list(re.finditer(r"https?://[^\s<>\]\[\"']+", body))
    results, seen = [], set()
    for match in matches:
        url = match.group(0)
        url = url.rstrip(".,);:")
        if url in seen or not urllib.parse.urlsplit(url).hostname:
            continue
        seen.add(url)
        host = urllib.parse.urlsplit(url).hostname.lower()
        if any(x in host for x in ("unsubscribe", "google.com", "facebook.com", "twitter.com")):
            continue
        line_idx = body[:match.start()].count("\n")
        nearby = [re.sub(r"\s+", " ", x).strip(" \t-*•") for x in lines[max(0, line_idx - 3):line_idx + 1]]
        title = anchor_titles.get(match.group(0)) or next((line for line in reversed(nearby) if len(line) > 5 and not line.startswith("http") and not line.lower().startswith(("view job", "apply now", "unsubscribe")) and line.lower() != subject.lower()), subject.strip() or "Job alert listing")
        results.append({"title": title, "url": url, "source": source})
    return results


def fetch_gmail_alerts(access_token: str, query: str = 'newer_than:7d (job OR jobs OR career OR hiring)') -> list[dict]:
    """Read only matching messages via Gmail's official REST API; token is caller supplied and never persisted."""
    import base64
    import email
    from email.header import decode_header, make_header
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    search = urllib.parse.urlencode({"q": query, "maxResults": 100})
    req = urllib.request.Request(f"https://gmail.googleapis.com/gmail/v1/users/me/messages?{search}", headers=headers)
    with urllib.request.urlopen(req, timeout=20) as response:
        message_ids = [row["id"] for row in json.loads(response.read()).get("messages", [])]
    parsed = []
    for message_id in message_ids:
        req = urllib.request.Request(f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}?format=full", headers=headers)
        with urllib.request.urlopen(req, timeout=20) as response:
            payload = json.loads(response.read())
        fields = {h["name"].lower(): h["value"] for h in payload.get("payload", {}).get("headers", [])}
        subject = str(make_header(decode_header(fields.get("subject", ""))))
        chunks = []
        def walk(part):
            if part.get("mimeType") in {"text/plain", "text/html"} and part.get("body", {}).get("data"):
                chunks.append(base64.urlsafe_b64decode(part["body"]["data"] + "==").decode("utf-8", "replace"))
            for child in part.get("parts", []):
                walk(child)
        walk(payload.get("payload", {}))
        source = fields.get("from", "")
        parsed.extend(parse_alert_email(subject, "\n".join(chunks), source))
    return parsed


GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
)


def gmail_oauth_credentials(client_secrets_path: str, *, interactive: bool = False):
    """Use installed-app OAuth; refresh-token JSON is stored only in the ignored .env."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise RuntimeError("Install the google-auth and google-auth-oauthlib dependencies to use Gmail OAuth") from exc
    encoded = __import__("os").environ.get("GMAIL_TOKEN_B64", "").strip()
    creds = None
    if encoded:
        try:
            token_info = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
            granted_scopes = set(token_info.get("scopes") or [])
            creds = Credentials.from_authorized_user_info(token_info)
            if not set(GMAIL_SCOPES).issubset(granted_scopes):
                creds = None
        except Exception:
            creds = None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _store_gmail_token(creds.to_json())
    if not creds or not creds.valid:
        if not interactive:
            raise RuntimeError("Gmail OAuth is not authorized. Run `python run.py gmail-auth` after configuring the desktop OAuth client JSON.")
        client_path = Path(client_secrets_path)
        if not client_path.is_absolute():
            client_path = Path(__file__).resolve().parents[2] / client_path
        flow = InstalledAppFlow.from_client_secrets_file(str(client_path), list(GMAIL_SCOPES))
        creds = flow.run_local_server(port=0, open_browser=True, access_type="offline", prompt="consent")
        _store_gmail_token(creds.to_json())
    return creds


def _store_gmail_token(token_json: str):
    """Persist OAuth credentials as base64 in the untracked project .env only."""
    import os
    from pathlib import Path
    from .config import ROOT
    encoded = base64.urlsafe_b64encode(token_json.encode()).decode()
    env_path = ROOT / ".env"
    rows = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    rows = [line for line in rows if not line.startswith("GMAIL_TOKEN_B64=")]
    rows.append(f"GMAIL_TOKEN_B64={encoded}")
    env_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    os.environ["GMAIL_TOKEN_B64"] = encoded


def fetch_aggregator(name: str, *, country: str = "", category: str = "", app_id: str = "", api_key: str = "") -> list[dict]:
    """Read-only free APIs. Paid endpoints are deliberately not implemented."""
    key = name.strip().lower()
    if key in {"remote ok", "remoteok"}:
        from .source_adapters import remoteok
        return remoteok.fetch(country=country, category=category, app_id=app_id, api_key=api_key)
    if key in {"we work remotely", "weworkremotely", "wwr"}:
        from .source_adapters import weworkremotely
        return weworkremotely.fetch(country=country, category=category, app_id=app_id, api_key=api_key)
    if key == "remotive":
        from .source_adapters import remotive
        if country or category:
            return remotive.fetch(country=country, category=category, app_id=app_id, api_key=api_key)
        jobs = remotive.fetch(country="", category="", app_id=app_id, api_key=api_key)
        for q_url in (
            "https://remotive.com/api/remote-jobs?category=data&limit=100",
            "https://remotive.com/api/remote-jobs?search=machine+learning&limit=100",
        ):
            try:
                _, _, raw, final = _fetch(q_url)
                for item in json.loads(raw).get("jobs") or []:
                    if isinstance(item, dict) and item.get("title") and item.get("url"):
                        jobs.append({
                            "title": item.get("title"),
                            "company": item.get("company_name"),
                            "url": item.get("url"),
                            "location": item.get("candidate_required_location"),
                            "description": item.get("description"),
                            "date_posted": item.get("publication_date"),
                            "employment_type": item.get("job_type"),
                            "source": final,
                        })
            except Exception:
                pass
        seen: set[str] = set()
        return [j for j in jobs if j.get("url") and not (j["url"] in seen or seen.add(j["url"]))]
    if key == "himalayas":
        from .source_adapters import himalayas
        if country or category:
            return himalayas.fetch(country=country, category=category, app_id=app_id, api_key=api_key)
        combined: list[dict] = []
        for c_code, q in (
            ("IN", ""),
            ("IN", "ai"),
            ("IN", "machine learning"),
            ("IN", "python"),
            ("", "machine learning"),
            ("", "ai engineer"),
            ("", "llm"),
            ("", "data scientist"),
            ("", "nlp"),
        ):
            try:
                combined.extend(himalayas.fetch(country=c_code, category=q, app_id=app_id, api_key=api_key))
            except Exception:
                pass
        seen_h: set[str] = set()
        return [j for j in combined if j.get("url") and not (j["url"] in seen_h or seen_h.add(j["url"]))]
    if key in {"working nomads", "workingnomads"}:
        _, _, raw, final = _fetch("https://www.workingnomads.com/api/exposed_jobs/")
        payload = json.loads(raw)
        return [
            {
                "title": j.get("title"),
                "company": j.get("company_name"),
                "url": j.get("url"),
                "location": j.get("location"),
                "description": j.get("description"),
                "date_posted": j.get("pub_date"),
                "source": final,
            }
            for j in (payload if isinstance(payload, list) else [])
            if isinstance(j, dict) and j.get("title") and j.get("url")
        ]
    if key == "jobicy":
        params = {"count": "50"}
        if country and country.lower() != "in":
            params["geo"] = country
        elif country.lower() == "in":
            params["geo"] = "india"
        try:
            _, _, raw, final = _fetch("https://jobicy.com/api/jobs?" + urllib.parse.urlencode(params))
        except urllib.error.HTTPError:
            _, _, raw, final = _fetch("https://jobicy.com/api/jobs?count=50")
        payload = json.loads(raw)
        return [{"title": j.get("jobTitle"), "company": j.get("companyName"), "url": j.get("url"), "location": j.get("jobGeo"), "description": j.get("jobDescription"), "source": final} for j in payload.get("jobs", []) if j.get("jobTitle") and j.get("url")]
    if key == "arbeitnow":
        _, _, raw, final = _fetch("https://www.arbeitnow.com/api/job-board-api")
        payload = json.loads(raw)
        return [{"title": j.get("title"), "company": j.get("company_name"), "url": j.get("url"), "location": j.get("location"), "description": j.get("description"), "source": final} for j in payload.get("data", []) if j.get("title") and j.get("url")]
    if key in {"python.org", "python.org jobs", "pythonorg"}:
        return _feed_jobs("https://www.python.org/jobs/feed/rss/")
    if key in {"hasjob", "hasjob.co"}:
        return _feed_jobs("https://hasjob.co/feed")
    if key in {"hackernews", "hacker news who is hiring"}:
        q = urllib.parse.urlencode({"query": '"Who is hiring"', "tags": "story,author_whoishiring", "hitsPerPage": "5"})
        _, _, raw, _ = _fetch("https://hn.algolia.com/api/v1/search_by_date?" + q)
        hits = json.loads(raw).get("hits", [])
        if not hits:
            return []
        story_id = hits[0].get("objectID")
        _, _, raw, _ = _fetch(f"https://hacker-news.firebaseio.com/v0/item/{story_id}.json")
        story = json.loads(raw)
        comment_query = urllib.parse.urlencode({"tags": f"comment,story_{story_id}", "hitsPerPage": "1000"})
        _, _, comments_raw, _ = _fetch("https://hn.algolia.com/api/v1/search?" + comment_query)
        comments = json.loads(comments_raw).get("hits", [])
        jobs = []
        for comment in comments:
            comment_id = comment.get("objectID")
            markup = comment.get("comment_text", "")
            text = re.sub(r"<[^>]+>", " ", markup)
            text = re.sub(r"&#x([0-9a-fA-F]+);", lambda m: chr(int(m.group(1), 16)), text)
            text = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))), text)
            text = re.sub(r"&amp;", "&", text)
            title = next((line.strip() for line in text.splitlines() if "|" in line and len(line.strip()) > 5), "Hacker News hiring post")
            links = re.findall(r"https?://[^\s<>\"']+", markup)
            jobs.append({"title": title[:500], "company": None, "url": links[0] if links else f"https://news.ycombinator.com/item?id={comment_id}", "description": text[:8000], "source": f"https://news.ycombinator.com/item?id={story_id}"})
        return jobs
    if key == "adzuna":
        if not (app_id and api_key):
            raise ValueError("Adzuna requires a free API app_id and api_key; configure them before use")
        country_code = country.lower() or "in"
        query = urllib.parse.urlencode({"app_id": app_id, "app_key": api_key, "results_per_page": 50, "what": category})
        _, _, raw, final = _fetch(f"https://api.adzuna.com/v1/api/jobs/{country_code}/search/1?{query}")
        return [{"title": j.get("title"), "company": (j.get("company") or {}).get("display_name"), "url": j.get("redirect_url"), "location": (j.get("location") or {}).get("display_name"), "description": j.get("description"), "source": final} for j in json.loads(raw).get("results", []) if j.get("title") and j.get("redirect_url")]
    if key == "jooble":
        if not api_key:
            raise ValueError("Jooble requires a registered country-specific free API key")
        payload = json.dumps({"keywords": category or "software engineer", "location": country or "India", "page": "1"}).encode()
        req = urllib.request.Request(f"https://in.jooble.org/api/{urllib.parse.quote(api_key)}", data=payload, headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as response:
            items = json.loads(response.read()).get("jobs", [])
        return [{"title": j.get("title"), "company": j.get("company"), "url": j.get("link"), "location": j.get("location"), "description": j.get("snippet"), "source": "https://in.jooble.org/"} for j in items if j.get("title") and j.get("link")]
    if key == "themuse":
        raise ValueError("The Muse public jobs API closed in November 2026 (HTTP 404); no official feed remains, so the source is unsupported and disabled")
    raise ValueError("Unknown or unsupported aggregator; paid sources are not enabled")


def _source_name_key(name: str) -> str:
    return "".join(ch for ch in name.casefold() if ch.isalnum())


def _posted_at(value):
    """Parse a source-supplied post date without inventing a missing one."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None


def _location_json(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        return {"display": value.strip()}
    return None


def _int_salary(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def save_aggregator_run(engine, name: str, jobs: list[dict]):
    from . import domain_filter

    source = next((x for x in KNOWN_PUBLIC_SOURCES if _source_name_key(x["name"]) == _source_name_key(name)), None)
    if not source:
        raise ValueError("Unknown aggregator")
    now = datetime.now(timezone.utc)
    table, job_table = metadata.tables["sources"], metadata.tables["jobs"]
    with engine.begin() as conn:
        domain_profile = domain_filter.load_domain_profile(conn)
        enforce_domain = bool(domain_profile.location and domain_profile.enabled_role_families and domain_profile.verified_skills)
        row = conn.execute(select(table.c.id).where(table.c.base_url == source["base_url"])).first()
        if not row:
            row = conn.execute(select(table.c.id).where(table.c.name == source["name"])).first()
        source_id = row[0] if row else conn.execute(insert(table).values(**{**source, "enabled": False})).inserted_primary_key[0]
        existing = conn.execute(select(job_table.c.external_id).where(job_table.c.source_id == source_id)).scalars().all()
        seen = set(existing)
        dupes = 0
        relevant = 0
        filtered_out = 0
        for job in jobs:
            url = job.get("url")
            title = job.get("title")
            if not url or not title:
                continue
            if enforce_domain:
                assessment = domain_filter.assess_job_domain(
                    title=title,
                    description=job.get("description") or "",
                    location=job.get("location"),
                    company=job.get("company") or "",
                    domain_profile=domain_profile,
                )
                if not assessment.in_domain:
                    filtered_out += 1
                    continue
            relevant += 1
            external_id = hashlib.sha256(url.encode()).hexdigest()[:40]
            if external_id in seen:
                dupes += 1
                continue
            seen.add(external_id)
            conn.execute(insert(job_table).values(
                source_id=source_id,
                external_id=external_id,
                title=title,
                canonical_url=url,
                description=job.get("description"),
                status="open",
                content_hash=hashlib.sha256((job.get("description") or "").encode()).hexdigest(),
                posted_at=_posted_at(job.get("date_posted")),
                location_json=_location_json(job.get("location")),
                employment_type=job.get("employment_type"),
                salary_min=_int_salary(job.get("salary_min")),
                salary_max=_int_salary(job.get("salary_max")),
                salary_currency=job.get("salary_currency"),
                salary_period=job.get("salary_period"),
            ))
        conn.execute(update(table).where(table.c.id == source_id).values(
            last_checked_at=now,
            last_successful_search=now,
            jobs_found=len(jobs),
            relevant_jobs=relevant,
            duplicates=dupes,
            last_error=None,
            health="healthy",
            enabled=bool(jobs),
            discovery_status="active" if jobs else "discovery only",
            evidence_json={"last_test_extraction": len(jobs), "relevant_jobs": relevant, "filtered_out": filtered_out, "checked_at": now.isoformat()},
        ))
    return {"source": source["name"], "jobs_found": len(jobs), "relevant_jobs": relevant, "filtered_out": filtered_out, "duplicates": dupes, "enabled": bool(jobs)}


def save_gmail_alerts(engine, jobs: list[dict]):
    source = next(x for x in KNOWN_PUBLIC_SOURCES if x["name"] == "Gmail job alerts")
    now = datetime.now(timezone.utc)
    table, job_table = metadata.tables["sources"], metadata.tables["jobs"]
    with engine.begin() as conn:
        row = conn.execute(select(table.c.id).where(table.c.name == source["name"])).first()
        source_id = row[0] if row else conn.execute(insert(table).values(**source)).inserted_primary_key[0]
        seen, dupes = set(conn.execute(select(job_table.c.external_id).where(job_table.c.source_id == source_id)).scalars()), 0
        for job in jobs:
            if not job.get("title") or not job.get("url"):
                continue
            external_id = hashlib.sha256(job["url"].encode()).hexdigest()[:40]
            if external_id in seen:
                dupes += 1
                continue
            seen.add(external_id)
            conn.execute(insert(job_table).values(source_id=source_id, external_id=external_id, title=job["title"], canonical_url=job["url"], status="open"))
        conn.execute(update(table).where(table.c.id == source_id).values(last_checked_at=now, last_successful_search=now, jobs_found=len(jobs), duplicates=dupes, last_error=None, health="healthy", enabled=True, discovery_status="active", evidence_json={"extraction": "Gmail API alert links", "checked_at": now.isoformat()}))
    return {"source": source["name"], "jobs_found": len(jobs), "duplicates": dupes, "enabled": True}


def list_source_registry(engine):
    t = metadata.tables["sources"]
    with engine.connect() as conn:
        rows = conn.execute(select(t).order_by(t.c.name)).mappings().all()
    return [dict(row) for row in rows]


KNOWN_PUBLIC_SOURCES = [
    {"name": "Adzuna", "base_url": "https://developer.adzuna.com/", "kind": "api", "method": "API", "country_coverage_json": ["country-specific; India market available, confirm in API", "global varies by market"], "job_categories_json": ["general jobs"], "login_needed": True, "apply_support": "manual", "health": "untested", "enabled": False, "discovery_status": "api registration required", "terms_url": "https://developer.adzuna.com/docs/terms_of_service"},
    {"name": "Jooble", "base_url": "https://in.jooble.org/api/about", "kind": "api", "method": "API", "country_coverage_json": ["India endpoint/key is country-specific"], "job_categories_json": ["general jobs"], "login_needed": True, "apply_support": "manual", "health": "untested", "enabled": False, "discovery_status": "free API key registration required", "terms_url": "https://jooblehelpcenter.freshdesk.com/en/support/solutions/articles/60001448238-rest-api-documentation"},
    {"name": "Arbeitnow", "base_url": "https://www.arbeitnow.com/api/job-board-api", "kind": "api", "method": "API", "country_coverage_json": ["Europe", "United Kingdom endpoint; India coverage unclear"], "job_categories_json": ["general", "remote", "visa sponsorship filter"], "login_needed": False, "apply_support": "manual", "health": "untested", "enabled": False, "discovery_status": "free public API; test extraction pending", "terms_url": "https://www.arbeitnow.com/terms"},
    {"name": "Jobicy", "base_url": "https://jobicy.com/api/jobs", "kind": "api", "method": "API", "country_coverage_json": ["remote international; per-job country eligibility varies"], "job_categories_json": ["remote jobs"], "login_needed": False, "apply_support": "manual", "health": "untested", "enabled": False, "discovery_status": "free public API; test extraction pending", "terms_url": "https://jobicy.com/jobs-rss-feed"},
    {"name": "Remote OK", "base_url": "https://remoteok.com/api", "kind": "api", "method": "API", "country_coverage_json": ["global remote feed; per-job location restrictions"], "job_categories_json": ["remote jobs", "engineering", "design", "marketing", "support", "sales"], "login_needed": False, "apply_support": "manual", "health": "healthy", "enabled": True, "discovery_status": "free public JSON feed; live test passed 2026-12-02 (100 jobs)", "terms_url": "https://remoteok.com/legal"},
    {"name": "We Work Remotely", "base_url": "https://weworkremotely.com/remote-jobs.rss", "kind": "feed", "method": "RSS", "country_coverage_json": ["global remote feed; per-job region restrictions"], "job_categories_json": ["remote jobs", "programming", "design", "marketing", "customer support", "sales"], "login_needed": False, "apply_support": "manual", "health": "healthy", "enabled": True, "discovery_status": "free public RSS feed; live test passed 2026-12-02 (100 jobs)", "terms_url": "https://weworkremotely.com/remote-job-rss-feed"},
    {"name": "Remotive", "base_url": "https://remotive.com/api/remote-jobs", "kind": "api", "method": "API", "country_coverage_json": ["global remote feed; per-job candidate_required_location"], "job_categories_json": ["remote jobs", "software development", "design", "marketing", "customer support"], "login_needed": False, "apply_support": "manual", "health": "healthy", "enabled": True, "discovery_status": "free public JSON API; live test passed 2026-12-02 (16 jobs)", "terms_url": "https://remotive.com/api-documentation"},
    {"name": "Himalayas", "base_url": "https://himalayas.app/jobs/api", "kind": "api", "method": "API", "country_coverage_json": ["global remote feed; country filter on the search endpoint"], "job_categories_json": ["remote jobs", "engineering", "data", "design", "marketing", "support"], "login_needed": False, "apply_support": "manual", "health": "healthy", "enabled": True, "discovery_status": "free public JSON API, optional free key; live test passed 2026-12-02 (20 jobs)", "terms_url": "https://himalayas.app/terms#api"},
    {"name": "The Muse", "base_url": "https://www.themuse.com/developers/api/v2", "kind": "api", "method": "API", "country_coverage_json": ["predominantly United States; India coverage unverified"], "job_categories_json": ["general jobs", "companies", "career content"], "login_needed": True, "apply_support": "manual", "health": "unsupported", "enabled": False, "discovery_status": "unsupported: public jobs API closed November 2026 (HTTP 404)", "terms_url": "https://www.themuse.com/developers/api/v2/terms"},
    {"name": "Hacker News Who is hiring", "base_url": "https://news.ycombinator.com/", "kind": "api", "method": "API", "country_coverage_json": ["global posts; no guaranteed India coverage"], "job_categories_json": ["community postings"], "login_needed": False, "apply_support": "manual", "health": "untested", "enabled": True, "discovery_status": "public HN and Algolia APIs; live tested", "terms_url": "https://news.ycombinator.com/"},
    {"name": "Python.org Jobs", "base_url": "https://www.python.org/jobs/feed/rss/", "kind": "feed", "method": "RSS", "country_coverage_json": ["global & India Python postings"], "job_categories_json": ["python", "backend", "ai/ml", "data"], "login_needed": False, "apply_support": "manual", "health": "untested", "enabled": True, "discovery_status": "official Python Software Foundation RSS feed", "terms_url": "https://www.python.org/about/legal/"},
    {"name": "Hasjob", "base_url": "https://hasjob.co/feed", "kind": "feed", "method": "RSS", "country_coverage_json": ["India & remote tech postings"], "job_categories_json": ["engineering", "data", "ai/ml"], "login_needed": False, "apply_support": "manual", "health": "untested", "enabled": True, "discovery_status": "Hasgeek India public Atom feed", "terms_url": "https://hasjob.co/"},
    {"name": "Working Nomads", "base_url": "https://www.workingnomads.com/api/exposed_jobs/", "kind": "api", "method": "API", "country_coverage_json": ["global remote & India-eligible postings"], "job_categories_json": ["ai/ml", "data", "development"], "login_needed": False, "apply_support": "manual", "health": "untested", "enabled": True, "discovery_status": "free public JSON API", "terms_url": "https://www.workingnomads.com/"},
    {"name": "Gmail job alerts", "base_url": "https://gmail.googleapis.com/gmail/v1/users/me/messages", "kind": "email_alert", "method": "email alert", "country_coverage_json": ["depends on user's subscriptions"], "job_categories_json": ["subscribed job alerts"], "login_needed": True, "apply_support": "none", "health": "untested", "enabled": False, "discovery_status": "OAuth access token required; no inbox read yet", "terms_url": "https://developers.google.com/gmail/api/auth/scopes"},
]


def seed_public_sources(engine):
    table = metadata.tables["sources"]
    with engine.begin() as conn:
        for source in KNOWN_PUBLIC_SOURCES:
            existing = conn.execute(
                select(table.c.id, table.c.last_successful_search)
                .where(or_(table.c.name == source["name"], table.c.base_url == source["base_url"]))
                .order_by(table.c.id)
            ).first()
            if existing:
                if existing.last_successful_search is None:
                    conn.execute(update(table).where(table.c.id == existing.id).values(jobs_found=None, relevant_jobs=None, duplicates=None))
                continue
            conn.execute(insert(table).values(**source, jobs_found=None, relevant_jobs=None, duplicates=None, evidence_json={"checked_at": "2026-12-01", "basis": "official public documentation reviewed; source not yet live-tested"}))
