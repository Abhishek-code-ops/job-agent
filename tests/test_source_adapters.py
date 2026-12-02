import json
import urllib.error
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, insert, select

from job_agent import sources
from job_agent.db import metadata
from job_agent.source_adapters import base, himalayas, remoteok, remotive, weworkremotely

FIXTURES = Path(__file__).parent / "fixtures" / "sources"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fake_request(body: bytes, *, url: str, content_type: str = "application/json"):
    def _fake(request_url, **kwargs):
        return 200, content_type, body, url

    return _fake


def test_remoteok_parses_real_fixture(monkeypatch):
    monkeypatch.setattr(
        base,
        "request",
        fake_request(fixture_bytes("remoteok.json"), url="https://remoteok.com/api"),
    )
    jobs = sources.fetch_aggregator("RemoteOK")

    assert len(jobs) == 2
    assert jobs[0]["title"] == "Staff Data Scientist - Core Revenue Retention"
    assert jobs[0]["company"] == "HighLevel"
    assert jobs[0]["url"].startswith("https://remoteOK.com/remote-jobs/")
    assert jobs[0]["date_posted"] == "2026-12-01T08:20:40+00:00"
    assert jobs[0]["source"] == "https://remoteok.com/api"
    assert jobs[0]["salary_min"] == 190000
    assert "legal" not in jobs[0]


def test_remoteok_filters_without_inventing_fields(monkeypatch):
    monkeypatch.setattr(
        base,
        "request",
        fake_request(fixture_bytes("remoteok.json"), url="https://remoteok.com/api"),
    )

    compliance = remoteok.fetch(category="compliance")
    assert [job["title"] for job in compliance] == ["Compliance Engineer"]
    assert compliance[0]["company"] == "TRM Labs"

    assert remoteok.fetch(country="India") == []


def test_weworkremotely_parses_real_fixture(monkeypatch):
    monkeypatch.setattr(
        base,
        "request",
        fake_request(
            fixture_bytes("weworkremotely.xml"),
            url="https://weworkremotely.com/remote-jobs.rss",
            content_type="application/rss+xml",
        ),
    )
    jobs = sources.fetch_aggregator("WeWorkRemotely")

    assert len(jobs) == 2
    assert jobs[0]["title"] == "Process Trainer ( Service Desk)"
    assert jobs[0]["company"] == "Anovia"
    assert jobs[0]["location"] == "Asia Only"
    assert jobs[0]["employment_type"] == "Full-Time"
    assert jobs[0]["date_posted"].startswith("Wed, 02 Dec 2026")
    assert jobs[0]["url"] == "https://weworkremotely.com/remote-jobs/anovia-process-trainer-service-desk"


def test_remotive_parses_real_fixture(monkeypatch):
    monkeypatch.setattr(
        base,
        "request",
        fake_request(
            fixture_bytes("remotive.json"),
            url="https://remotive.com/api/remote-jobs?limit=100",
        ),
    )
    jobs = sources.fetch_aggregator("Remotive")

    assert len(jobs) == 2
    assert jobs[0]["title"] == "Full-Stack Developer"
    assert jobs[0]["company"] == "Fluence International, Inc."
    assert jobs[0]["location"] == "Worldwide"
    assert jobs[0]["employment_type"] == "contract"
    assert jobs[0]["date_posted"] == "2026-11-29T18:56:57"
    assert jobs[0]["source_id"] == "2091165"


def test_himalayas_parses_real_fixture(monkeypatch):
    monkeypatch.setattr(
        base,
        "request",
        fake_request(
            fixture_bytes("himalayas.json"),
            url="https://himalayas.app/jobs/api?limit=20",
        ),
    )
    jobs = sources.fetch_aggregator("Himalayas")

    assert len(jobs) == 2
    assert jobs[0]["title"] == "Senior Software Development Engineer - Verity Solutions - Remote"
    assert jobs[0]["company"] == "The Cigna Group"
    assert jobs[0]["url"].startswith("https://himalayas.app/companies/the-cigna-group/jobs/")
    assert jobs[0]["apply_url"].endswith("?utm_source=api")
    assert jobs[0]["date_posted_epoch"] == 1796200059
    assert jobs[0]["date_posted"].endswith("+00:00")
    assert jobs[0]["employment_type"] == "Full Time"


def test_himalayas_search_uses_country_and_header_key(monkeypatch):
    captured = {}

    def _fake(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        return 200, "application/json", fixture_bytes("himalayas.json"), url

    monkeypatch.setattr(base, "request", _fake)
    himalayas.fetch(country="India", category="software", api_key="test-key")

    assert "country=India" in captured["url"]
    assert "q=software" in captured["url"]
    assert "page=1" in captured["url"]
    assert captured["headers"] == {"Authorization": "Bearer test-key"}
    assert "test-key" not in captured["url"]


def test_missing_required_fields_are_skipped_not_guessed(monkeypatch):
    payload = json.dumps(
        [
            {"position": "Valid Role", "url": "https://example.com/valid"},
            {"position": "Missing URL"},
            {"url": "https://example.com/missing-title"},
            "not-a-dict",
        ]
    ).encode()
    monkeypatch.setattr(base, "request", fake_request(payload, url="https://remoteok.com/api"))

    jobs = remoteok.fetch()

    assert len(jobs) == 1
    assert jobs[0]["title"] == "Valid Role"
    assert jobs[0]["company"] is None
    assert jobs[0]["location"] is None
    assert jobs[0]["description"] is None
    assert jobs[0]["date_posted"] is None


def test_malformed_json_raises_source_error(monkeypatch):
    monkeypatch.setattr(
        base,
        "request",
        fake_request(b"{not-json", url="https://remoteok.com/api"),
    )

    with pytest.raises(base.SourceError, match="invalid JSON response"):
        remoteok.fetch()


def test_malformed_xml_raises_source_error(monkeypatch):
    monkeypatch.setattr(
        base,
        "request",
        fake_request(b"<rss><channel>", url="https://weworkremotely.com/remote-jobs.rss"),
    )

    with pytest.raises(base.SourceError, match="invalid XML response"):
        weworkremotely.fetch()


def test_adapter_reports_http_error(monkeypatch):
    def _urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(base.urllib.request, "urlopen", _urlopen)
    base.reset_rate_limiter()
    with pytest.raises(base.SourceError) as excinfo:
        remotive.fetch()

    assert excinfo.value.status == 403
    assert "Remotive" in str(excinfo.value)


def test_request_retries_transient_status_with_backoff(monkeypatch):
    attempts = []
    delays = []

    class Response:
        status = 200
        headers = {"Content-Type": "application/json"}

        def read(self, limit):
            return b'{"ok": true}'

        def geturl(self):
            return "https://example.com/api"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _urlopen(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) < 3:
            raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)
        return Response()

    monkeypatch.setattr(base.urllib.request, "urlopen", _urlopen)
    base.reset_rate_limiter()

    status, _ctype, body, final = base.request(
        "https://example.com/api",
        source="Example",
        min_interval=0,
        retries=3,
        sleep=delays.append,
    )

    assert status == 200
    assert body == b'{"ok": true}'
    assert final == "https://example.com/api"
    assert len(attempts) == 3
    assert delays == [0.5, 1.0]


def test_request_does_not_retry_permanent_status(monkeypatch):
    attempts = []

    def _urlopen(request, timeout):
        attempts.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    monkeypatch.setattr(base.urllib.request, "urlopen", _urlopen)
    base.reset_rate_limiter()

    with pytest.raises(base.SourceError) as excinfo:
        base.request("https://example.com/api", source="Example", min_interval=0, sleep=lambda _: None)

    assert excinfo.value.status == 403
    assert len(attempts) == 1


def test_rate_limiter_waits_between_same_host_requests():
    base.reset_rate_limiter()
    delays = []
    try:
        base._throttle("https://example.com/one", 1.0, clock=lambda: 0.0, sleep=delays.append)
        base._throttle("https://example.com/two", 1.0, clock=lambda: 0.0, sleep=delays.append)
    finally:
        base.reset_rate_limiter()

    assert delays == [1.0]


def test_country_filter_expands_codes_and_keeps_unknown_locations():
    assert base.location_matches("India", "in") is True
    assert base.location_matches("Singapore", "in") is False
    assert base.location_matches("Anywhere in the World", "in") is True
    assert base.location_matches(None, "in") is True


def test_the_muse_is_reported_as_unsupported():
    with pytest.raises(ValueError, match="November 2026"):
        sources.fetch_aggregator("TheMuse")


def test_registry_seed_contains_tested_adapters():
    by_name = {source["name"]: source for source in sources.KNOWN_PUBLIC_SOURCES}

    for name in ("Remote OK", "We Work Remotely", "Remotive", "Himalayas"):
        assert by_name[name]["enabled"] is True
        assert by_name[name]["login_needed"] is False
    assert by_name["The Muse"]["enabled"] is False
    assert by_name["The Muse"]["health"] == "unsupported"


def test_public_source_seeding_is_idempotent_by_unique_url():
    engine = create_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    table = metadata.tables["sources"]
    remote_ok = next(source for source in sources.KNOWN_PUBLIC_SOURCES if source["name"] == "Remote OK")
    with engine.begin() as conn:
        conn.execute(insert(table).values(name="remoteok.com", base_url=remote_ok["base_url"], enabled=False))

    sources.seed_public_sources(engine)
    sources.seed_public_sources(engine)

    with engine.connect() as conn:
        count = conn.execute(select(func.count()).select_from(table).where(table.c.base_url == remote_ok["base_url"])).scalar_one()
        existing = conn.execute(select(table.c.name, table.c.enabled).where(table.c.base_url == remote_ok["base_url"])).one()
    assert count == 1
    assert existing.name == "remoteok.com"
    assert existing.enabled is False


def test_aggregator_fetch_reuses_alias_source_row_and_deduplicates_jobs():
    engine = create_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    source_table = metadata.tables["sources"]
    job_table = metadata.tables["jobs"]
    remote_ok = next(source for source in sources.KNOWN_PUBLIC_SOURCES if source["name"] == "Remote OK")
    with engine.begin() as conn:
        conn.execute(insert(source_table).values(name="remoteok.com", base_url=remote_ok["base_url"], enabled=False))
    job = {"title": "Junior ML Engineer", "url": "https://remoteok.com/remote-jobs/123"}

    first = sources.save_aggregator_run(engine, "RemoteOK", [job])
    second = sources.save_aggregator_run(engine, "RemoteOK", [job])

    with engine.connect() as conn:
        source_count = conn.execute(select(func.count()).select_from(source_table).where(source_table.c.base_url == remote_ok["base_url"])).scalar_one()
        job_count = conn.execute(select(func.count()).select_from(job_table)).scalar_one()
    assert first["jobs_found"] == 1 and first["duplicates"] == 0
    assert second["jobs_found"] == 1 and second["duplicates"] == 1
    assert source_count == 1 and job_count == 1


def test_save_aggregator_run_accepts_cli_aliases():
    engine = create_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    result = sources.save_aggregator_run(
        engine,
        "RemoteOK",
        [{"title": "ML Engineer", "url": "https://example.com/jobs/1"}],
    )

    assert result["source"] == "Remote OK"
    assert result["jobs_found"] == 1
    with engine.connect() as conn:
        assert conn.exec_driver_sql("select name from sources").scalar_one() == "Remote OK"
    engine.dispose()


def test_save_aggregator_run_persists_post_date_location_and_salary():
    engine = create_engine("sqlite:///:memory:")
    metadata.create_all(engine)
    sources.save_aggregator_run(
        engine,
        "RemoteOK",
        [
            {
                "title": "ML Engineer",
                "url": "https://example.com/jobs/2",
                "date_posted": "2026-12-01T08:20:40+00:00",
                "location": "US Only",
                "employment_type": "Full-Time",
                "salary_min": 190000,
                "salary_max": 230000,
            }
        ],
    )

    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            "select posted_at, location_json, employment_type, salary_min, salary_max from jobs"
        ).mappings().one()
    location = row["location_json"]
    if isinstance(location, str):
        location = json.loads(location)
    assert "2026-12-01" in str(row["posted_at"])
    assert location == {"display": "US Only"}
    assert row["employment_type"] == "Full-Time"
    assert row["salary_min"] == 190000
    assert row["salary_max"] == 230000
    engine.dispose()


def test_fetch_source_cli_reports_unsupported_cleanly(monkeypatch, capsys):
    from types import SimpleNamespace

    from job_agent import cli

    def _raise(*args, **kwargs):
        raise ValueError("The Muse public jobs API closed in November 2026")

    monkeypatch.setattr(cli, "fetch_aggregator", _raise)
    code = cli.fetch_source(SimpleNamespace(name="TheMuse", country="", category=""))

    captured = capsys.readouterr()
    assert code == 2
    assert "Source not fetched" in captured.out
    assert "closed in November 2026" in captured.out
    assert "Traceback" not in captured.out
