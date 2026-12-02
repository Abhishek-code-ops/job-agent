import json
from sqlalchemy import create_engine

from job_agent.db import metadata
from job_agent import sources
from job_agent.sources import detect_ats, extract_jsonld_jobs, fetch_aggregator, parse_alert_email, save_gmail_alerts, save_inspection


def test_detect_ats_on_real_career_url_shapes():
    urls = {
        "https://boards.greenhouse.io/acme": "Greenhouse",
        "https://jobs.lever.co/acme": "Lever",
        "https://jobs.ashbyhq.com/acme": "Ashby",
        "https://apply.workable.com/acme/": "Workable",
        "https://careers.smartrecruiters.com/acme": "SmartRecruiters",
        "https://acme.recruitee.com/": "Recruitee",
        "https://acme.breezy.hr/": "Breezy",
        "https://acme.applytojob.com/": "JazzHR",
        "https://jobs.jobvite.com/acme": "Jobvite",
        "https://jobs.pinpointhq.com/acme": "Pinpoint",
        "https://ats.rippling.com/acme/jobs": "Rippling",
        "https://acme.wd5.myworkdayjobs.com/en-US/jobs": "Workday",
        "https://careers.acme.icims.com/jobs": "iCIMS",
        "https://acme.taleo.net/careersection": "Taleo",
        "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience": "Oracle Recruiting",
        "https://career5.successfactors.eu/acme": "SuccessFactors",
    }
    for url, expected in urls.items():
        assert detect_ats(url) == expected
    assert detect_ats("https://careers.example.org/openings", '<div data-automation-id="wd-jobTitle">') == "Workday"


def test_extract_schema_jobposting_jsonld_graph():
    document = {"@context": "https://schema.org", "@graph": [{"@type": "JobPosting", "title": "Junior ML Engineer", "url": "/jobs/42", "hiringOrganization": {"@type": "Organization", "name": "Example"}, "jobLocation": {"address": {"addressLocality": "Delhi"}}}]}
    html = f'<html><script type="application/ld+json">{json.dumps(document)}</script></html>'
    jobs = extract_jsonld_jobs(html, "https://example.com/careers")
    assert len(jobs) == 1
    assert jobs[0]["title"] == "Junior ML Engineer"
    assert jobs[0]["url"] == "https://example.com/jobs/42"
    assert jobs[0]["company"] == "Example"


def test_parse_sample_alert_email():
    items = parse_alert_email("Jobs for you", "AI Engineer at Acme\nhttps://jobs.example.com/ai\n\nPython Developer at Beta\nhttps://jobs.example.com/python", "alerts@example.net")
    assert [x["title"] for x in items] == ["AI Engineer at Acme", "Python Developer at Beta"]
    assert len({x["url"] for x in items}) == 2


def test_parse_html_alert_anchor_title():
    items = parse_alert_email("Acme jobs", '<a href="https://jobs.example.com/ml">Junior ML Engineer</a>')
    assert items == [{"title": "Junior ML Engineer", "url": "https://jobs.example.com/ml", "source": None}]


def test_jobicy_fetcher_maps_documented_api_shape(monkeypatch):
    payload = json.dumps({"jobs": [{"jobTitle": "ML Engineer", "companyName": "Example", "url": "https://example.com/job/1", "jobGeo": "Remote"}]}).encode()
    monkeypatch.setattr(sources, "_fetch", lambda url: (200, "application/json", payload, url))
    jobs = fetch_aggregator("Jobicy", country="in")
    assert jobs[0]["title"] == "ML Engineer"
    assert jobs[0]["company"] == "Example"


def test_duplicate_source_is_updated_not_inserted():
    engine = create_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    inspection = {"name": "example.com", "url": "https://example.com/careers", "terms_url": "https://example.com/terms", "method": "JSON-LD", "ats": None, "status": "active", "enabled": True, "jobs": [], "job_count": 1, "evidence": [], "errors": []}
    save_inspection(engine, inspection)
    save_inspection(engine, inspection)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("select count(*) from sources").scalar_one() == 1
    engine.dispose()


def test_gmail_alert_job_import_is_idempotent():
    engine = create_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    jobs = [{"title": "ML Engineer", "url": "https://example.com/jobs/1"}]
    assert save_gmail_alerts(engine, jobs)["duplicates"] == 0
    assert save_gmail_alerts(engine, jobs)["duplicates"] == 1
    with engine.connect() as conn:
        assert conn.exec_driver_sql("select count(*) from jobs").scalar_one() == 1
    engine.dispose()
