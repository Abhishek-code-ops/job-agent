from datetime import datetime, timezone
import io
import zipfile

import pytest
from pypdf import PdfReader
from sqlalchemy import create_engine, insert, select

from job_agent.db import metadata
from job_agent import tier2, tier5


@pytest.fixture
def engine(tmp_path):
    db = create_engine(f"sqlite:///{tmp_path / 'tier5.db'}", future=True)
    metadata.create_all(db)
    return db


def test_analytics_uses_denominator_and_suppresses_small_samples(engine):
    jobs, apps = metadata.tables["jobs"], metadata.tables["applications"]
    with engine.begin() as conn:
        for i in range(4):
            job = conn.execute(insert(jobs).values(title=f"Role {i}", source_id=1, status="open")).inserted_primary_key[0]
            if i < 2: conn.execute(insert(apps).values(job_id=job, status="draft"))
    result = tier5.analytics_report(engine, minimum_sample=5)
    assert result["jobs_discovered"] == 4 and result["applications"] == 2
    assert result["application_rate"] is None and result["rate_status"] == "below minimum sample"
    assert result["definitions"]["denominator"] == "stored job records"


def test_calendar_timezone_conflicts_and_ics(engine):
    one = tier5.add_calendar_event("Interview", "2026-12-03T10:00:00+05:30", "2026-12-03T11:00:00+05:30", "Asia/Kolkata", engine=engine)
    two = tier5.add_calendar_event("Exam", "2026-12-03T04:45:00Z", "2026-12-03T05:15:00Z", "UTC", engine=engine)
    assert one["conflicts"] == [] and one["reminder_id"] is not None
    assert [x["title"] for x in two["conflicts"]] == ["Interview"]
    ics = tier5.export_ics(tier5.calendar_events(engine))
    assert "BEGIN:VCALENDAR" in ics and "DTSTART:20261203T043000Z" in ics and "SUMMARY:Interview" in ics
    with pytest.raises(ValueError): tier5.add_calendar_event("Bad", "2026-12-03T10:00:00", "2026-12-03T11:00:00", "UTC", engine=engine)


def test_quiet_hours_notifications_deduplicate_and_followup_defer(engine):
    tier5.set_notification_preferences({"quiet_hours": {"start": "22:00", "end": "07:00", "timezone": "Asia/Kolkata"}}, engine)
    when = datetime.fromisoformat("2026-12-03T23:15:00+05:30")
    first = tier5.add_notification("interview", "job", "9", "n:1", {"title": "Interview"}, when, engine)
    assert tier5.add_notification("interview", "job", "9", "n:1", {}, when, engine) == first
    summary = tier5.notification_summary(engine)
    assert summary == [{"kind": "interview", "status": "pending", "count": 1}]
    with engine.begin() as conn: app_id = conn.execute(insert(metadata.tables["applications"]).values(status="interview")).inserted_primary_key[0]
    event_id = tier2.schedule_followup("application", app_id, due_at=when, engine=engine)
    table = metadata.tables["notifications"]
    with engine.connect() as conn:
        due = conn.execute(select(table.c.scheduled_at).where(table.c.id == event_id)).scalar_one()
    assert str(due).startswith("2026-12-04 01:30") or str(due).startswith("2026-12-04T01:30")


def test_exports_csv_xlsx_and_pdf_parse(engine):
    jobs = metadata.tables["jobs"]
    with engine.begin() as conn: conn.execute(insert(jobs).values(title="Data Analyst", canonical_url="https://example.test/j/1", status="open"))
    headers, rows = tier5.export_dataset("jobs", engine)
    assert "Data Analyst" in tier5.csv_text(headers, rows)
    xlsx = tier5.xlsx_bytes("jobs", headers, rows)
    with zipfile.ZipFile(io.BytesIO(xlsx)) as book:
        assert "Data Analyst" in book.read("xl/worksheets/sheet1.xml").decode()
    pdf = PdfReader(io.BytesIO(tier5.pdf_bytes("Jobs", headers, rows)))
    assert "Data Analyst" in pdf.pages[0].extract_text()


def test_settings_are_independent_and_bulk_requires_exact_selection(engine):
    assert tier5.automation_settings(engine)["auto_submit"] is False
    assert tier5.set_automation("fetch", False, engine) is False
    assert tier5.automation_settings(engine)["fetch"] is False
    with pytest.raises(ValueError): tier5.set_automation("auto_submit", True, engine)
    apps = metadata.tables["applications"]
    with engine.begin() as conn:
        a = conn.execute(insert(apps).values(status="draft")).inserted_primary_key[0]
        b = conn.execute(insert(apps).values(status="draft")).inserted_primary_key[0]
    with pytest.raises(ValueError, match="type APPROVE SELECTED"):
        tier5.bulk_application_action([a], "approve", "", engine)
    result = tier5.bulk_application_action([a], "approve", "APPROVE SELECTED", engine)
    assert result["updated"] == 1 and result["external_action"] is False
    with engine.connect() as conn:
        rows = conn.execute(select(apps.c.id, apps.c.status).order_by(apps.c.id)).all()
    assert rows[0].status == "ready" and rows[1].status == "draft"


def test_tier5_dashboard_empty_pages(tmp_path, monkeypatch):
    import importlib
    import job_agent.config as cfg
    import job_agent.db as db
    import job_agent.dashboard as dashboard
    file = tmp_path / "dashboard.db"
    test_engine = create_engine(f"sqlite:///{file.as_posix()}", future=True); metadata.create_all(test_engine)
    test_config = cfg.Config(database_url=f"sqlite:///{file.as_posix()}")
    monkeypatch.setattr(db, "config", test_config)
    dashboard = importlib.reload(dashboard)
    monkeypatch.setattr(dashboard, "config", test_config)
    with test_engine.begin() as conn:
        job_id = conn.execute(insert(metadata.tables["jobs"]).values(title="Test role", status="open")).inserted_primary_key[0]
        app_id = conn.execute(insert(metadata.tables["applications"]).values(job_id=job_id, status="draft")).inserted_primary_key[0]
    assert "Analytics" in dashboard.page_analytics().body.decode()
    assert "Local Calendar" in dashboard.page_calendar().body.decode()
    assert "Local Notifications" in dashboard.page_notifications().body.decode()
    page = dashboard.page_settings()
    assert "quiet hours" in page.body.decode().lower() and "Integrations" in page.body.decode()
    approvals = dashboard.page_approvals().body.decode()
    assert "APPROVE SELECTED" in approvals and f"value='{app_id}'" in approvals
    assert dashboard.export_tier5("jobs", "xlsx").media_type.startswith("application/vnd.openxmlformats")
    assert dashboard.calendar_ics().media_type.startswith("text/calendar")


def test_daily_runner_skips_individually_paused_workflows(engine, tmp_path, monkeypatch):
    from job_agent import daily
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "initialize", lambda: engine)
    for name in tier5.AUTOMATIONS:
        if name != "auto_submit": tier5.set_automation(name, False, engine)
    monkeypatch.setattr(daily.DailyRun, "count_open_jobs", staticmethod(lambda: 0))
    monkeypatch.setattr(daily.DailyRun, "write_summary", lambda self: {"summary": "test-only"})
    monkeypatch.setattr(daily.email_agent, "daily_email_report", lambda *_a, **_k: {"status": "local"})
    run = daily.DailyRun(dry_run=True)
    run.run()
    statuses = {row["step"]: row["status"] for row in run.results}
    assert statuses["fetch"] == "skipped"
    assert statuses["draft cold emails"] == "skipped"
    assert statuses["process inbox"] == "skipped"
    assert statuses["draft follow-ups"] == "skipped"
    assert statuses["analytics"] == "skipped"


def test_daily_dry_run_fetches_public_sources_but_suppresses_gmail_actions(engine, tmp_path, monkeypatch):
    from job_agent import daily
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "initialize", lambda: engine)
    monkeypatch.setattr(daily.DailyRun, "count_open_jobs", staticmethod(lambda: 0))
    fetched = []
    monkeypatch.setattr(daily.DailyRun, "fetch", lambda _self: (fetched.append(True) or {"sources_enabled": 1, "jobs_found": 0}))
    monkeypatch.setattr(daily.DailyRun, "draft_cold_emails", lambda _self: pytest.fail("dry run called Gmail draft API"))
    monkeypatch.setattr(daily.email_agent, "sync_inbox", lambda *_a, **_k: pytest.fail("dry run read Gmail"))
    monkeypatch.setattr(daily.email_agent, "create_due_followup_drafts", lambda *_a, **_k: pytest.fail("dry run created Gmail drafts"))
    monkeypatch.setattr(daily.email_agent, "daily_email_report", lambda *_a, **_k: {"status": "local"})
    monkeypatch.setattr(daily.tier5, "analytics_report", lambda *_a, **_k: {"status": "local"})
    monkeypatch.setattr(daily.tier5, "notification_summary", lambda *_a, **_k: [])
    monkeypatch.setattr(daily.DailyRun, "write_summary", lambda _self: {"summary": "test-only"})

    run = daily.DailyRun(dry_run=True)
    run.run()
    statuses = {row["step"]: row["status"] for row in run.results}
    assert statuses["fetch"] == "completed"
    assert fetched == [True]
    assert statuses["draft cold emails"] == "skipped"
    assert statuses["process inbox"] == "skipped"
    assert statuses["draft follow-ups"] == "skipped"
    assert statuses["analytics"] == "completed"


def test_daily_runner_rechecks_pause_settings_between_stages(engine, tmp_path, monkeypatch):
    from job_agent import daily
    monkeypatch.setattr(daily, "ROOT", tmp_path)
    monkeypatch.setattr(daily, "initialize", lambda: engine)
    monkeypatch.setattr(daily.DailyRun, "count_open_jobs", staticmethod(lambda: 0))

    def pause_outreach(_self):
        tier5.set_automation("email_drafts", False, engine)
        return {"status": "finished_test_fetch"}

    monkeypatch.setattr(daily.DailyRun, "fetch", pause_outreach)
    monkeypatch.setattr(daily.DailyRun, "draft_cold_emails", lambda _self: pytest.fail("paused outreach ran"))
    monkeypatch.setattr(daily.email_agent, "daily_email_report", lambda *_a, **_k: {"status": "local"})
    monkeypatch.setattr(daily.tier5, "analytics_report", lambda *_a, **_k: {"status": "local"})
    monkeypatch.setattr(daily.tier5, "notification_summary", lambda *_a, **_k: [])
    monkeypatch.setattr(daily.DailyRun, "write_summary", lambda _self: {"summary": "test-only"})

    run = daily.DailyRun(dry_run=False)
    run.run()
    statuses = {row["step"]: row["status"] for row in run.results}
    assert statuses["fetch"] == "completed"
    assert statuses["draft cold emails"] == "skipped"


def test_daily_command_returns_failure_when_a_stage_fails(monkeypatch):
    from argparse import Namespace
    from job_agent import daily

    class FailedRun:
        def __init__(self, *, dry_run):
            self.results = [{"step": "fetch", "status": "failed"}]

        def run(self):
            return {"summary": "test-only"}

    monkeypatch.setattr(daily, "DailyRun", FailedRun)
    assert daily.daily_command(Namespace(dry_run=False)) == 1
