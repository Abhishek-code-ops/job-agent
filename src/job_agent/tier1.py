"""Local structured job search, saved queries, eligibility, history, and evidence."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import insert, select, update

from .db import make_engine, metadata

TITLE_ALIASES = {
    "ml engineer": ("machine learning engineer", "ai engineer"),
    "ai engineer": ("ml engineer", "machine learning engineer"),
    "data scientist": ("data analyst", "machine learning scientist"),
    "backend developer": ("backend engineer", "software engineer"),
    "python developer": ("python engineer", "fastapi developer", "python backend developer", "backend developer"),
}


def _json(value):
    return value if isinstance(value, dict) else {}


def _text(job):
    return " ".join(str(job.get(k) or "") for k in ("title", "description", "employment_type", "remote_mode", "salary_currency")) + " " + str(job.get("location_json") or "")


def _contains(text, needle):
    return str(needle).casefold() in text.casefold()


def matches_filters(job, filters: dict, profile: dict | None = None) -> tuple[bool, dict]:
    """Apply supplied filters; unavailable evidence is reported as unknown and never inferred."""
    profile = profile or {}
    location = _json(job.get("location_json"))
    text = _text(job)
    unknown = []
    rejected = []

    title = filters.get("title")
    alternatives = list(filters.get("title_alternatives", []))
    if title:
        alternatives += TITLE_ALIASES.get(str(title).casefold(), ())
        if not any(_contains(str(job.get("title") or ""), term) for term in [title, *alternatives]):
            rejected.append("title")
    for key, field in (("country", "country"), ("state", "state"), ("city", "city"), ("timezone", "timezone")):
        wanted = filters.get(key)
        if wanted:
            actual = location.get(field)
            if actual is None:
                unknown.append(key)
            elif not _contains(actual, wanted):
                rejected.append(key)
    for key, field in (("remote_mode", "remote_mode"), ("employment_type", "employment_type")):
        wanted = filters.get(key)
        if wanted:
            actual = job.get(field)
            if actual is None:
                unknown.append(key)
            elif str(actual).casefold() != str(wanted).casefold():
                rejected.append(key)
    for key in ("required_skills", "preferred_skills", "languages", "education"):
        wanted = filters.get(key, [])
        missing = [item for item in wanted if not _contains(text, item)]
        if missing and key == "required_skills":
            rejected.append("required_skills")
        elif missing:
            unknown.append(key)
    for key in ("experience", "seniority", "visa", "work_authorization", "relocation", "industry", "company_size", "deadline", "source_type", "employer_or_agency", "apply_type", "contract_type"):
        if filters.get(key) is not None:
            unknown.append(key)
    for key, actual_key, bound in (("salary_min", "salary_min", "min"), ("salary_max", "salary_max", "max")):
        requested = filters.get(key)
        actual = job.get(actual_key)
        if requested is not None:
            if actual is None:
                unknown.append("salary")
            elif bound == "min" and actual < requested:
                rejected.append("salary")
            elif bound == "max" and actual > requested:
                rejected.append("salary")
    if filters.get("currency"):
        if not job.get("salary_currency"):
            unknown.append("currency")
        elif str(job["salary_currency"]).casefold() != str(filters["currency"]).casefold():
            rejected.append("currency")
    # Explicit eligibility is answerable only when both sides are known.
    required_country = filters.get("eligible_country")
    authorized = profile.get("work_authorized_countries")
    if required_country:
        if authorized is None:
            unknown.append("work_authorization")
        elif required_country not in authorized:
            rejected.append("work_authorization")
    return not rejected, {"matched": not rejected, "unknown": sorted(set(unknown)), "rejected": sorted(set(rejected))}


def _terms(query: str):
    # Supports quoted phrases, AND/OR/NOT, and a conservative all-terms default.
    tokens = re.findall(r'"[^"]+"|\bAND\b|\bOR\b|\bNOT\b|[^\s]+', query, flags=re.I)
    groups, current, negate = [], [], False
    for token in tokens:
        upper = token.upper()
        if upper == "OR":
            if current:
                groups.append(current); current = []
        elif upper == "AND":
            continue
        elif upper == "NOT":
            negate = True
        else:
            value = token.strip('"')
            current.append((value, negate)); negate = False
    if current:
        groups.append(current)
    return groups


def matches_query(job, query: str) -> bool:
    haystack = _text(job).casefold()
    groups = _terms(query)
    if not groups:
        return True
    results = []
    for terms in groups:
        results.append(all((term.casefold() not in haystack if neg else term.casefold() in haystack) for term, neg in terms))
    return any(results)


def search_jobs(query="", filters=None, *, profile=None, limit=100, engine=None):
    jobs = metadata.tables["jobs"]
    engine = engine or make_engine()
    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(select(jobs).order_by(jobs.c.id.desc())).mappings()]
    found = []
    for row in rows:
        ok, assessment = matches_filters(row, filters or {}, profile)
        if ok and matches_query(row, query):
            row["filter_assessment"] = assessment
            found.append(row)
            if len(found) >= limit:
                break
    return found


def save_search(name, query, filters=None, *, career_path=None, schedule=None, enabled=False, engine=None):
    table = metadata.tables["saved_searches"]
    engine = engine or make_engine()
    with engine.begin() as conn:
        search_id = conn.execute(insert(table).values(name=name.strip(), query_json={"query": query, "filters": filters or {}}, career_path=career_path, schedule=schedule, enabled=enabled)).inserted_primary_key[0]
    return search_id


def run_saved_search(search_id: int, *, profile=None, engine=None):
    engine = engine or make_engine()
    table = metadata.tables["saved_searches"]
    with engine.connect() as conn:
        row = conn.execute(select(table).where(table.c.id == search_id)).mappings().first()
    if not row:
        raise ValueError("Saved search not found")
    spec = _json(row["query_json"])
    query = str(spec.get("query") or "")
    if row["career_path"]:
        query = (query + " " + str(row["career_path"])).strip()
    results = search_jobs(query, spec.get("filters") or {}, profile=profile, engine=engine)
    with engine.begin() as conn:
        conn.execute(update(table).where(table.c.id == search_id).values(last_run_at=datetime.now(timezone.utc)))
    return results


def assess_eligibility(job: dict, profile: dict | None = None):
    profile = profile or {}
    location = _json(job.get("location_json"))
    result = {"status": "unknown", "reasons": []}
    work_countries = profile.get("work_authorized_countries")
    job_country = location.get("country")
    if work_countries is None or job_country is None:
        result["reasons"].append("Work authorization or job country is not confirmed")
    elif job_country in work_countries:
        result["status"] = "eligible"
        result["reasons"].append("Confirmed work authorization country matches job country")
    else:
        result["status"] = "not established"
        result["reasons"].append("No confirmed work authorization for the job country")
    return result


def snapshot_job(job_id: int, *, engine=None):
    engine = engine or make_engine()
    jobs, snapshots = metadata.tables["jobs"], metadata.tables["job_snapshots"]
    with engine.begin() as conn:
        job = conn.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first()
        if not job:
            raise ValueError("Job not found")
        snapshot = {key: job[key] for key in ("title", "canonical_url", "location_json", "salary_min", "salary_max", "salary_currency", "salary_period", "employment_type", "remote_mode", "description", "posted_at", "status", "content_hash")}
        previous = conn.execute(select(snapshots).where(snapshots.c.job_id == job_id).order_by(snapshots.c.captured_at.desc(), snapshots.c.id.desc()).limit(1)).mappings().first()
        old = previous["snapshot_json"] if previous else {}
        changed = sorted(key for key, value in snapshot.items() if old.get(key) != value) if previous else []
        result_id = conn.execute(insert(snapshots).values(job_id=job_id, captured_at=datetime.now(timezone.utc), content_hash=job["content_hash"], changed_fields_json=changed, snapshot_json=snapshot)).inserted_primary_key[0]
    return {"snapshot_id": result_id, "changed_fields": changed, "first_snapshot": previous is None}


def record_company_evidence(company_id: int, source_url: str, claim: str, evidence_excerpt: str, *, confidence="unreviewed", engine=None):
    table = metadata.tables["company_research"]
    if not source_url or not claim or not evidence_excerpt:
        raise ValueError("Evidence URL, claim, and excerpt are required")
    with (engine or make_engine()).begin() as conn:
        return conn.execute(insert(table).values(company_id=company_id, source_url=source_url, claim=claim, evidence_excerpt=evidence_excerpt, confidence=confidence, checked_at=datetime.now(timezone.utc))).inserted_primary_key[0]


def company_evidence(company_id: int, *, engine=None):
    table = metadata.tables["company_research"]
    with (engine or make_engine()).connect() as conn:
        return [dict(row) for row in conn.execute(select(table).where(table.c.company_id == company_id).order_by(table.c.checked_at.desc(), table.c.id.desc())).mappings()]
