"""Local analytics, calendar, notification, export and automation controls."""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import insert, select, update, func

from .db import make_engine, metadata
from .tier2 import _audit


def _get_setting(conn, key, default=None):
    table = metadata.tables["settings"]
    row = conn.execute(select(table.c.value_json).where(table.c.key == key).order_by(table.c.id.desc())).first()
    if not row or row[0] is None:
        return default
    value = row[0]
    return json.loads(value) if isinstance(value, str) else value


def analytics_report(engine=None, minimum_sample: int = 5):
    if minimum_sample < 1:
        raise ValueError("minimum_sample must be positive")
    engine = engine or make_engine(); jobs, apps = metadata.tables["jobs"], metadata.tables["applications"]
    with engine.connect() as conn:
        source_rows = conn.execute(select(jobs.c.source_id, func.count(jobs.c.id).label("jobs"), func.count(apps.c.id).label("applications"))
            .select_from(jobs.outerjoin(apps, apps.c.job_id == jobs.c.id)).group_by(jobs.c.source_id).order_by(jobs.c.source_id)).all()
        totals = conn.execute(select(func.count(jobs.c.id), func.count(apps.c.id)).select_from(jobs.outerjoin(apps, apps.c.job_id == jobs.c.id))).one()
        statuses = conn.execute(select(apps.c.status, func.count(apps.c.id)).group_by(apps.c.status)).all()
    sources = []
    for row in source_rows:
        denominator = int(row.jobs or 0); count = int(row.applications or 0)
        sources.append({"source_id": row.source_id, "jobs_discovered": denominator, "applications": count,
            "application_rate": count / denominator if denominator >= minimum_sample else None,
            "rate_status": "reported" if denominator >= minimum_sample else "below minimum sample"})
    denominator = int(totals[0] or 0); applications = int(totals[1] or 0)
    report = {"minimum_sample": minimum_sample, "jobs_discovered": denominator, "applications": applications,
        "application_rate": applications / denominator if denominator >= minimum_sample else None,
        "rate_status": "reported" if denominator >= minimum_sample else "below minimum sample",
        "source_breakdown": sources, "application_status_counts": {k or "unknown": v for k, v in statuses},
        "definitions": {"denominator": "stored job records", "numerator": "applications linked to stored jobs", "conversion": "applications / stored jobs; not hiring success"}}
    _audit(engine, "analytics_report_generated", "analytics", None, details={"jobs": denominator, "applications": applications, "minimum_sample": minimum_sample})
    return report


def _parse_iso(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("timestamp must include a timezone offset")
    return dt.astimezone(timezone.utc)


def add_calendar_event(title: str, starts_at: str, ends_at: str, timezone_name: str, kind="personal", application_id=None, engine=None):
    if not title.strip(): raise ValueError("title is required")
    try: ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc: raise ValueError("unknown timezone") from exc
    start, end = _parse_iso(starts_at), _parse_iso(ends_at)
    if end <= start: raise ValueError("end must be after start")
    engine = engine or make_engine(); table = metadata.tables["calendar_events"]
    with engine.connect() as conn:
        overlaps = conn.execute(select(table.c.id, table.c.title, table.c.starts_at, table.c.ends_at).where(
            table.c.starts_at < end, table.c.ends_at > start)).mappings().all()
    with engine.begin() as conn:
        event_id = conn.execute(insert(table).values(kind=kind, application_id=application_id, starts_at=start, ends_at=end,
            timezone=timezone_name, title=title.strip(), reminder_json={"status": "local"})).inserted_primary_key[0]
    reminder_id = None
    if automation_settings(engine).get("notifications", True):
        reminder_id = add_notification("calendar_reminder", "calendar_event", str(event_id), f"calendar-reminder:{event_id}",
            {"title": title.strip()}, start - timedelta(minutes=15), engine)
    _audit(engine, "calendar_event_added", "calendar_event", event_id, details={"kind": kind, "conflict_count": len(overlaps)})
    return {"id": event_id, "reminder_id": reminder_id, "conflicts": [dict(x) for x in overlaps]}


def calendar_events(engine=None, start=None, end=None):
    engine = engine or make_engine(); table = metadata.tables["calendar_events"]
    query = select(table).order_by(table.c.starts_at)
    if start: query = query.where(table.c.starts_at >= _parse_iso(start))
    if end: query = query.where(table.c.starts_at < _parse_iso(end))
    with engine.connect() as conn: rows = [dict(x) for x in conn.execute(query).mappings()]
    for row in rows:
        for key in ("starts_at", "ends_at"):
            if row[key] is not None and row[key].tzinfo is None: row[key] = row[key].replace(tzinfo=timezone.utc)
    return rows


def export_ics(events: list[dict]):
    def esc(value): return str(value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Local Job Agent//Calendar//EN"]
    for event in events:
        start = event["starts_at"]; end = event["ends_at"]
        if isinstance(start, str): start = datetime.fromisoformat(start)
        if isinstance(end, str): end = datetime.fromisoformat(end)
        if start.tzinfo is None or end.tzinfo is None: raise ValueError("calendar export requires timezone-aware event times")
        uid = event.get("id") or event.get("external_id") or f"{abs(hash((event['title'], start.isoformat())))}@local-job-agent"
        lines.extend(["BEGIN:VEVENT", f"UID:{esc(uid)}", f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
            f"DTSTART:{start.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}", f"DTEND:{end.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
            f"SUMMARY:{esc(event['title'])}", "END:VEVENT"])
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def calendar_ics_export(engine=None):
    engine = engine or make_engine(); events = calendar_events(engine); body = export_ics(events)
    _audit(engine, "calendar_ics_exported", "calendar", None, details={"event_count": len(events)})
    return body


def allowed_notification_time(when: datetime, settings: dict):
    if when.tzinfo is None: raise ValueError("notification time must be timezone-aware")
    quiet = settings.get("quiet_hours")
    if not quiet: return when
    zone = ZoneInfo(quiet["timezone"]); local = when.astimezone(zone)
    start = datetime.strptime(quiet["start"], "%H:%M").time(); end = datetime.strptime(quiet["end"], "%H:%M").time()
    if start == end: return when
    t = local.timetz().replace(tzinfo=None)
    is_quiet = start <= t < end if start < end else t >= start or t < end
    if not is_quiet: return when
    release = local.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if start >= end and t >= start: release += timedelta(days=1)
    return release.astimezone(when.tzinfo)


def add_notification(kind: str, subject_type: str, subject_id: str, dedupe_key: str, payload: dict, when=None, engine=None):
    engine = engine or make_engine(); when = when or datetime.now(timezone.utc)
    if when.tzinfo is None: raise ValueError("notification time must be timezone-aware")
    with engine.connect() as conn:
        settings = _get_setting(conn, "notifications.preferences", {}) or {}
        existing = conn.execute(select(metadata.tables["notifications"].c.id).where(metadata.tables["notifications"].c.dedupe_key == dedupe_key)).scalar_one_or_none()
    if existing: return existing
    when = allowed_notification_time(when, settings)
    table = metadata.tables["notifications"]
    with engine.begin() as conn:
        ident = conn.execute(insert(table).values(kind=kind, subject_type=subject_type, subject_id=str(subject_id), scheduled_at=when,
            channel="local", dedupe_key=dedupe_key, status="pending", payload_json=payload)).inserted_primary_key[0]
    _audit(engine, "local_notification_scheduled", "notification", ident, details={"kind": kind})
    return ident


def notification_summary(engine=None):
    engine = engine or make_engine(); t = metadata.tables["notifications"]
    with engine.connect() as conn:
        rows = conn.execute(select(t.c.kind, t.c.status, func.count(t.c.id)).group_by(t.c.kind, t.c.status)).all()
    return [{"kind": kind, "status": status, "count": count} for kind, status, count in rows]


def set_notification_preferences(preferences: dict, engine=None):
    quiet = preferences.get("quiet_hours")
    if quiet:
        try:
            ZoneInfo(quiet["timezone"]); datetime.strptime(quiet["start"], "%H:%M"); datetime.strptime(quiet["end"], "%H:%M")
        except (KeyError, ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("quiet_hours requires valid start/end HH:MM and an IANA timezone") from exc
    engine = engine or make_engine(); table = metadata.tables["settings"]; key = "notifications.preferences"
    with engine.begin() as conn:
        row = conn.execute(select(table.c.id).where(table.c.key == key, table.c.scope == "local")).scalar_one_or_none()
        if row: conn.execute(update(table).where(table.c.id == row).values(value_json=preferences))
        else: conn.execute(insert(table).values(key=key, scope="local", value_json=preferences))
    _audit(engine, "notification_preferences_changed", "setting", key, details={"quiet_hours_enabled": bool(quiet)})
    return preferences


AUTOMATIONS = ("fetch", "scoring", "tailoring", "application_preparation", "linkedin_drafts",
               "email_drafts", "inbox_processing", "followups", "analytics", "notifications", "auto_submit")


def automation_settings(engine=None):
    engine = engine or make_engine()
    with engine.connect() as conn:
        return {name: (False if name == "auto_submit" else bool(_get_setting(conn, f"automation.{name}.enabled", True))) for name in AUTOMATIONS}


def integration_registry(engine=None):
    engine = engine or make_engine(); table = metadata.tables["integrations"]
    with engine.connect() as conn:
        rows = conn.execute(select(table.c.provider, table.c.status, table.c.scopes_json).order_by(table.c.provider)).mappings().all()
    configured = {row["provider"].lower(): {"provider": row["provider"], "status": row["status"], "scopes": row["scopes_json"] or []} for row in rows}
    return [configured.get("google_calendar", {"provider": "Google Calendar", "status": "not configured", "scopes": []}),
            configured.get("gmail", {"provider": "Gmail", "status": "OAuth not verified", "scopes": []})]


def set_automation(name: str, enabled: bool, engine=None):
    if name not in AUTOMATIONS: raise ValueError("unknown independent workflow")
    if name == "auto_submit" and enabled: raise ValueError("auto-submit is unsupported and cannot be enabled from Tier 5 settings")
    engine = engine or make_engine(); table = metadata.tables["settings"]; key = f"automation.{name}.enabled"
    with engine.begin() as conn:
        row = conn.execute(select(table.c.id).where(table.c.key == key, table.c.scope == "local")).scalar_one_or_none()
        if row: conn.execute(update(table).where(table.c.id == row).values(value_json=bool(enabled)))
        else: conn.execute(insert(table).values(key=key, scope="local", value_json=bool(enabled)))
    _audit(engine, "automation_setting_changed", "setting", name, details={"enabled": bool(enabled)})
    _audit(engine, "automation_resumed" if enabled else "automation_paused", "automation", name,
           outcome="enabled" if enabled else "paused", details={"source": "settings"})
    return bool(enabled)


def bulk_application_action(ids: list[int], decision: str, confirmation: str, engine=None):
    if decision not in {"approve", "reject"}: raise ValueError("decision must be approve or reject")
    if not ids or len(set(ids)) != len(ids): raise ValueError("select unique application IDs")
    phrase = "APPROVE SELECTED" if decision == "approve" else "REJECT SELECTED"
    if confirmation != phrase: raise ValueError(f"type {phrase} to confirm this bulk action")
    engine = engine or make_engine(); t = metadata.tables["applications"]
    status = "ready" if decision == "approve" else "rejected"
    with engine.begin() as conn:
        rows = conn.execute(select(t.c.id).where(t.c.id.in_(ids), t.c.status.in_(("draft", "ready")))).scalars().all()
        if set(rows) != set(ids): raise ValueError("one or more selected applications are missing or no longer pending")
        conn.execute(update(t).where(t.c.id.in_(ids)).values(status=status))
    _audit(engine, "applications_bulk_reviewed", "application", None, details={"ids": ids, "decision": decision})
    return {"updated": len(ids), "status": status, "external_action": False}


def csv_text(headers: list[str], rows: list[list]):
    buffer = io.StringIO(newline=""); writer = csv.writer(buffer); writer.writerow(headers); writer.writerows(rows); return buffer.getvalue()


def export_dataset(name: str, engine=None):
    engine = engine or make_engine(); t = metadata.tables
    if name == "jobs":
        headers = ["id", "title", "canonical_url", "remote_mode", "status", "posted_at"]
        with engine.connect() as conn: records = conn.execute(select(*(t["jobs"].c[k] for k in headers))).all()
    elif name == "applications":
        headers = ["id", "job_title", "status", "submission_mode", "applied_at", "external_reference"]
        q = select(t["applications"].c.id, t["jobs"].c.title, t["applications"].c.status, t["applications"].c.submission_mode, t["applications"].c.applied_at, t["applications"].c.external_reference).select_from(t["applications"].outerjoin(t["jobs"], t["applications"].c.job_id == t["jobs"].c.id))
        with engine.connect() as conn: records = conn.execute(q).all()
    else:
        raise ValueError("export supports jobs or applications")
    return headers, [[v.isoformat() if hasattr(v, "isoformat") else v for v in record] for record in records]


def xlsx_bytes(sheet_name: str, headers: list[str], rows: list[list]):
    """Write a minimal dependency-free XLSX workbook with inline string cells."""
    def col_name(n):
        result = ""
        while n:
            n, rem = divmod(n - 1, 26); result = chr(65 + rem) + result
        return result
    values = [headers, *rows]
    xml_rows = []
    for ri, row in enumerate(values, 1):
        cells = []
        for ci, value in enumerate(row, 1):
            v = "" if value is None else str(value)
            v = (v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))
            cells.append(f'<c r="{col_name(ci)}{ri}" t="inlineStr"><is><t>{v}</t></is></c>')
        xml_rows.append(f'<row r="{ri}">' + "".join(cells) + "</row>")
    sheet = f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>'
    book = '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="' + re.sub(r"[^A-Za-z0-9 _-]", "", sheet_name)[:31] + '" sheetId="1" r:id="rId1"/></sheets></workbook>'
    rels = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    bookrels = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    types = '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types); z.writestr("_rels/.rels", rels); z.writestr("xl/workbook.xml", book); z.writestr("xl/_rels/workbook.xml.rels", bookrels); z.writestr("xl/worksheets/sheet1.xml", sheet)
    return out.getvalue()


def pdf_bytes(title: str, headers: list[str], rows: list[list]):
    """Small one-page text PDF; long tables are capped and visibly marked."""
    lines = [title, " | ".join(headers)]
    lines.extend(" | ".join("" if v is None else str(v) for v in row) for row in rows[:44])
    if len(rows) > 44: lines.append(f"... {len(rows)-44} additional rows omitted; export CSV/XLSX for the complete data")
    def pdf_escape(s):
        b = str(s).encode("cp1252", errors="replace").decode("cp1252")[:150]
        return b.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    commands = ["BT", "/F1 8 Tf", "40 800 Td"]
    for i, line in enumerate(lines):
        if i: commands.append("0 -16 Td")
        commands.append(f"({pdf_escape(line)}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("cp1252", errors="replace")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    out = bytearray(b"%PDF-1.4\n"); offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out)); out.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(out); out.extend(f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]: out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return bytes(out)
