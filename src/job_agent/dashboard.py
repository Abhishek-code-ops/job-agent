from __future__ import annotations

import csv
import difflib
from datetime import datetime, timezone
import html
import io
import json
from pathlib import Path
import sqlite3
from typing import Any

from fastapi import FastAPI, Form, Query, Request, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.responses import JSONResponse
from sqlalchemy import select

from .ats.profile import _resolve_db_path
from .config import ROOT, config
from . import tier5
from . import security
from . import tier6

app = FastAPI(title="Local Job Assistant Dashboard")


def _security_audit(action, outcome, details):
    try:
        security.record_security_event(action, outcome, details)
        return True
    except Exception:
        return False


@app.middleware("http")
async def local_security_boundary(request: Request, call_next):
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "testclient", "localhost"}:
        _security_audit("dashboard_remote_request_blocked", "denied", {"method": request.method})
        return JSONResponse({"detail": "Dashboard is local-only."}, status_code=403)
    if security.auth_required() and request.url.path != "/healthz":
        if not security.rate_limit_allowed(f"client:{host}", limit=120):
            _security_audit("dashboard_rate_limited", "denied", {"scope": "client"})
            return JSONResponse({"detail": "Rate limit exceeded."}, status_code=429)
        header = request.headers.get("authorization", "")
        try:
            scheme, encoded = header.split(" ", 1)
            if scheme.lower() != "basic": raise ValueError("unsupported auth scheme")
            token_id, token = __import__("base64").b64decode(encoded).decode("utf-8").split(":", 1)
        except Exception:
            _security_audit("dashboard_auth_failed", "denied", {"reason": "missing_or_invalid_header"})
            return JSONResponse({"detail": "Authentication required."}, status_code=401, headers={"WWW-Authenticate": "Basic realm=Local Job Agent"})
        role = security.authenticate(token_id, token, method=request.method, route_path=request.url.path)
        if not role:
            _security_audit("dashboard_auth_failed", "denied", {"token_id": token_id[:16]})
            return JSONResponse({"detail": "Token invalid, expired, revoked, or insufficient for this action."}, status_code=403)
        if not security.rate_limit_allowed(f"token:{token_id}"):
            _security_audit("dashboard_rate_limited", "denied", {"token_id": token_id[:16]})
            return JSONResponse({"detail": "Rate limit exceeded."}, status_code=429)
        request.state.role = role
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if not _security_audit("dashboard_mutation_authorized", "success", {"role": role, "path": request.url.path}):
                return JSONResponse({"detail": "Security audit storage is unavailable; mutation blocked."}, status_code=503)
    return await call_next(request)


@app.get("/healthz")
def healthz():
    from .db import make_engine
    engine = make_engine(config.database_url)
    try:
        report = tier6.health_report(engine, audit=False)
    finally:
        engine.dispose()
    if report["status"] != "healthy":
        raise HTTPException(status_code=503, detail=report)
    return report


def _get_conn() -> sqlite3.Connection:
    db_path = _resolve_db_path(config.database_url)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val))


def _layout(title: str, active: str, body: str, *, state: str = "ready", error_msg: str | None = None) -> HTMLResponse:
    nav_items = [
        ("/", "Today", "today"),
        ("/jobs", "Jobs", "jobs"),
        ("/sources", "Sources", "sources"),
        ("/companies", "Companies", "companies"),
        ("/applications", "Applications", "applications"),
        ("/cvs", "CVs", "cvs"),
        ("/inbox", "Inbox", "inbox"),
        ("/networking", "Networking", "networking"),
        ("/freelance", "Freelance", "freelance"),
        ("/interviews", "Interviews", "interviews"),
        ("/career", "Career", "career"),
        ("/offers", "Offers", "offers"),
        ("/analytics", "Analytics", "analytics"),
        ("/calendar", "Calendar", "calendar"),
        ("/approvals", "Approvals", "approvals"),
        ("/settings", "Settings", "settings"),
    ]
    nav_html = "".join(
        f'<a href="{href}" class="nav-link {"active" if key == active else ""}">{label}</a>'
        for href, label, key in nav_items
    )
    loading_hidden = "" if state == "loading" else "hidden"
    error_banner = (
        f'<div class="error-state" role="alert"><strong>Error:</strong> {_esc(error_msg)}</div>'
        if error_msg or state == "error"
        else ""
    )
    if state == "error" and not error_msg:
        error_banner = '<div class="error-state" role="alert"><strong>Error:</strong> Unable to load requested database records.</div>'
    page_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_esc(title)} — Job Agent</title>
  <style>
    :root {{ --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f1f5f9; --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e; --warn: #f59e0b; --err: #ef4444; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); }}
    header {{ background: var(--card); border-bottom: 1px solid var(--border); padding: 12px 24px; display: flex; align-items: center; gap: 24px; flex-wrap: wrap; }}
    header h1 {{ margin: 0; font-size: 18px; color: var(--accent); }}
    nav {{ display: flex; gap: 8px; flex-wrap: wrap; }}
    .nav-link {{ color: var(--muted); text-decoration: none; padding: 6px 12px; border-radius: 6px; font-size: 14px; }}
    .nav-link:hover, .nav-link.active {{ background: #334155; color: var(--text); }}
    main {{ max-width: 1240px; margin: 24px auto; padding: 0 20px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 24px; }}
    .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px; }}
    .stat-num {{ font-size: 28px; font-weight: 700; margin-top: 6px; }}
    .muted {{ color: var(--muted); font-size: 13px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    th, td {{ text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ color: var(--muted); font-weight: 600; }}
    input, select, textarea, button {{ background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 7px 10px; font-size: 13px; }}
    button {{ background: var(--accent); color: #0f172a; font-weight: 600; cursor: pointer; border: none; }}
    button.secondary {{ background: #334155; color: var(--text); }}
    button.danger {{ background: var(--err); color: #fff; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #334155; }}
    .badge.ok {{ background: rgba(34, 197, 94, 0.2); color: #86efac; }}
    .badge.warn {{ background: rgba(245, 158, 11, 0.2); color: #fcd34d; }}
    .badge.err {{ background: rgba(239, 68, 68, 0.2); color: #fca5a5; }}
    .empty {{ padding: 28px; text-align: center; color: var(--muted); border: 1px dashed var(--border); border-radius: 10px; }}
    .loading-state {{ padding: 12px 16px; margin-bottom: 16px; border-radius: 8px; background: rgba(56, 189, 248, 0.12); border: 1px solid var(--accent); color: var(--accent); font-size: 14px; }}
    .error-state {{ padding: 12px 16px; margin-bottom: 16px; border-radius: 8px; background: rgba(239, 68, 68, 0.14); border: 1px solid var(--err); color: #fecaca; font-size: 14px; }}
    .tabs {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }}
    .tab-btn {{ background: transparent; color: var(--muted); border: 1px solid var(--border); padding: 6px 14px; border-radius: 6px; cursor: pointer; font-weight: 500; }}
    .tab-btn.active {{ background: var(--accent); color: #0f172a; border-color: var(--accent); font-weight: 600; }}
    .tab-panel {{ display: none; }}
    .tab-panel.active {{ display: block; }}
    .compare-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
    a {{ color: var(--accent); }}
  </style>
</head>
<body>
  <header>
    <h1>Local Job Agent</h1>
    <nav>{nav_html}</nav>
  </header>
  <main>
    <div id="loading-banner" class="loading-state" role="status" {loading_hidden}>Loading data from local database...</div>
    {error_banner}
    {body}
  </main>
  <script>
    function selectTab(group, name) {{
      document.querySelectorAll('[data-tab-group="' + group + '"]').forEach(function(btn) {{
        btn.classList.toggle('active', btn.dataset.tab === name);
      }});
      document.querySelectorAll('[data-panel-group="' + group + '"]').forEach(function(panel) {{
        panel.classList.toggle('active', panel.dataset.panel === name);
      }});
    }}
    document.querySelectorAll('form').forEach(function(form) {{
      form.addEventListener('submit', function() {{
        var banner = document.getElementById('loading-banner');
        if (banner) banner.removeAttribute('hidden');
      }});
    }});
  </script>
</body>
</html>"""
    return HTMLResponse(content=page_html)


def _tab_bar(group: str, tabs: list[tuple[str, str]], active_tab: str) -> str:
    btns = "".join(
        f'<button type="button" class="tab-btn {"active" if key == active_tab else ""}" '
        f'data-tab-group="{_esc(group)}" data-tab="{_esc(key)}" '
        f'onclick="selectTab(\'{_esc(group)}\', \'{_esc(key)}\')">{_esc(label)}</button>'
        for key, label in tabs
    )
    return f'<div class="tabs" role="tablist">{btns}</div>'


def _tab_panel(group: str, key: str, active_tab: str, inner_html: str) -> str:
    cls = "tab-panel active" if key == active_tab else "tab-panel"
    return f'<section class="{cls}" data-panel-group="{_esc(group)}" data-panel="{_esc(key)}">{inner_html}</section>'


@app.get("/", response_class=HTMLResponse)
def page_today(tab: str = "summary", state: str = "ready"):
    error_msg = None
    interviews = []
    pending_apps = []
    pending_emails = []
    jobs_count = apps_count = sources_count = companies_count = pending_approvals = confirmed_profile = 0
    try:
        conn = _get_conn()
        try:
            interviews = conn.execute(
                "SELECT id, application_id, starts_at, format, meeting_url, status FROM interviews ORDER BY starts_at ASC LIMIT 20"
            ).fetchall()
            pending_apps = conn.execute(
                "SELECT a.id, a.status, j.title FROM applications a LEFT JOIN jobs j ON a.job_id = j.id WHERE a.status IN ('draft', 'ready') ORDER BY a.id DESC LIMIT 20"
            ).fetchall()
            pending_emails = conn.execute(
                "SELECT id, sender, subject, classification FROM emails WHERE classification IN ('cold_draft', 'reply_draft') ORDER BY id DESC LIMIT 20"
            ).fetchall()
            jobs_count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            apps_count = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
            sources_count = conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
            companies_count = conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            pending_approvals = len(pending_apps) + len(pending_emails)
            confirmed_profile = conn.execute(
                "SELECT COUNT(*) FROM profile_fields WHERE verification_state = 'confirmed'"
            ).fetchone()[0]
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    if interviews:
        i_rows = "".join(
            f"<tr><td>{_esc(r['starts_at'])}</td><td>{_esc(r['format'])}</td><td>{_esc(r['status'])}</td>"
            f"<td>{f'<a href=\"{_esc(r['meeting_url'])}\">Join</a>' if r['meeting_url'] else '-'}</td></tr>"
            for r in interviews
        )
        interview_html = f"<table><tr><th>Starts</th><th>Format</th><th>Status</th><th>Link</th></tr>{i_rows}</table>"
    else:
        interview_html = '<div class="empty">No interview invites recorded in the database yet.</div>'

    if pending_apps or pending_emails:
        a_rows = "".join(
            f"<tr><td>Application #{a['id']}</td><td>{_esc(a['title'] or 'Untitled')}</td><td><span class='badge'>{_esc(a['status'])}</span></td></tr>"
            for a in pending_apps
        ) + "".join(
            f"<tr><td>{_esc(e['classification'])}</td><td>{_esc(e['subject'] or '-')}</td><td><span class='badge'>pending</span></td></tr>"
            for e in pending_emails
        )
        approvals_html = f"<table><tr><th>Type</th><th>Title / Subject</th><th>Status</th></tr>{a_rows}</table><p><a href='/approvals'>Open Approvals</a></p>"
    else:
        approvals_html = '<div class="empty">No approvals waiting right now.</div>'

    summary_html = f"""
    <div class="grid">
      <div class="card"><div class="muted">Saved Jobs</div><div class="stat-num">{jobs_count}</div></div>
      <div class="card"><div class="muted">Sources</div><div class="stat-num">{sources_count}</div></div>
      <div class="card"><div class="muted">Companies</div><div class="stat-num">{companies_count}</div></div>
      <div class="card"><div class="muted">Applications</div><div class="stat-num">{apps_count}</div></div>
      <div class="card"><div class="muted">Approvals Waiting</div><div class="stat-num">{pending_approvals}</div></div>
      <div class="card"><div class="muted">Confirmed Profile Fields</div><div class="stat-num">{confirmed_profile}</div></div>
    </div>
    <div class="card"><h3>Interview Invites</h3>{interview_html}</div>
    """

    tabs = [("summary", "Summary"), ("interviews", "Interview Invites"), ("approvals", "Approvals Waiting")]
    active_tab = tab if tab in {k for k, _ in tabs} else "summary"
    body = (
        "<h2>Today</h2>"
        + _tab_bar("today", tabs, active_tab)
        + _tab_panel("today", "summary", active_tab, summary_html)
        + _tab_panel("today", "interviews", active_tab, f"<div class='card'><h3>Interview Invites</h3>{interview_html}</div>")
        + _tab_panel("today", "approvals", active_tab, f"<div class='card'><h3>Approvals Waiting</h3>{approvals_html}</div>")
    )
    return _layout("Today", "today", body, state=state, error_msg=error_msg)


@app.get("/jobs", response_class=HTMLResponse)
def page_jobs(
    q: str = Query(""),
    status: str = Query(""),
    remote_mode: str = Query(""),
    filters: str = Query("{}"),
    tab: str = Query("discovery"),
    compare_a: str = Query(""),
    compare_b: str = Query(""),
    state: str = Query("ready"),
):
    from . import tier1

    error_msg = None
    rows: list[dict[str, Any]] = []
    saved_searches: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    profile_dict: dict[str, Any] = {}
    try:
        conn = _get_conn()
        try:
            sql = """
            SELECT j.id, j.title, j.canonical_url, j.remote_mode, j.status, j.posted_at, j.description,
                   j.location_json, j.employment_type, j.salary_min, j.salary_max, j.salary_currency,
                   s.name AS source_name, c.name AS company_name
            FROM jobs j
            LEFT JOIN sources s ON j.source_id = s.id
            LEFT JOIN companies c ON j.company_id = c.id
            ORDER BY j.posted_at DESC, j.id DESC
            """
            rows = [dict(row) for row in conn.execute(sql).fetchall()]
            saved_searches = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name, query_json, career_path, schedule, enabled, last_run_at FROM saved_searches ORDER BY id DESC"
                ).fetchall()
            ]
            snapshots = [
                dict(r)
                for r in conn.execute(
                    "SELECT js.id, js.job_id, js.captured_at, js.changed_fields_json, j.title FROM job_snapshots js LEFT JOIN jobs j ON js.job_id = j.id ORDER BY js.id DESC LIMIT 20"
                ).fetchall()
            ]
            pf_rows = conn.execute(
                "SELECT field_key, value_json FROM profile_fields WHERE verification_state = 'confirmed'"
            ).fetchall()
            for pf in pf_rows:
                try:
                    profile_dict[pf["field_key"]] = json.loads(pf["value_json"]) if pf["value_json"] is not None else None
                except (ValueError, TypeError):
                    profile_dict[pf["field_key"]] = pf["value_json"]
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    for row in rows:
        if isinstance(row.get("location_json"), str):
            try:
                row["location_json"] = json.loads(row["location_json"])
            except (ValueError, TypeError):
                row["location_json"] = {}

    filter_parse_error = None
    try:
        structured = json.loads(filters or "{}")
        if not isinstance(structured, dict):
            raise ValueError("filters must be a JSON object")
    except (ValueError, TypeError) as exc:
        structured = {}
        filter_parse_error = f"Invalid filters JSON: {exc}"
    if status:
        structured["status"] = status
    if remote_mode:
        structured["remote_mode"] = remote_mode

    filtered = []
    for row in rows:
        if status and row["status"] != status:
            continue
        ok, assessment = tier1.matches_filters(row, structured, profile_dict)
        if ok and tier1.matches_query(row, q):
            row["_assessment"] = assessment
            row["_eligibility"] = tier1.assess_eligibility(row, profile_dict)
            filtered.append(row)
        if len(filtered) >= 100:
            break

    filter_form = f"""
    <form method="get" class="card" style="display:flex; gap:10px; flex-wrap:wrap; align-items:center;">
      <input type="text" name="q" value="{_esc(q)}" placeholder="Boolean / phrase search (AND/OR/NOT)...">
      <input type="text" name="status" value="{_esc(status)}" placeholder="Status">
      <input type="text" name="remote_mode" value="{_esc(remote_mode)}" placeholder="Remote mode">
      <input type="text" name="filters" value="{_esc(filters)}" placeholder='Structured filters JSON' style="min-width:220px;">
      <button type="submit">Search & Filter</button>
      <a href="/export/jobs.csv" class="nav-link" style="border:1px solid var(--border);">Export CSV</a>
    </form>
    """
    if filter_parse_error and not error_msg:
        error_msg = filter_parse_error

    if filtered:
        trs = "".join(
            f"<tr><td>{_esc(r['title'])}<div class='muted'>{_esc(r['company_name'] or '')}</div></td>"
            f"<td><span class='badge'>{_esc(r['_eligibility']['status'])}</span></td>"
            f"<td>{_esc(', '.join(r['_assessment']['unknown']) or 'all matched')}</td>"
            f"<td>{_esc(r['source_name'] or '-')}</td>"
            f"<td>{_esc(r['posted_at'] or '-')}</td>"
            f"<td>{f'<a href=\"{_esc(r['canonical_url'])}\" target=\"_blank\">Open</a>' if r['canonical_url'] else '-'}</td>"
            f"<td><form method='post' action='/jobs/{r['id']}/snapshot'><button type='submit' class='secondary'>Snapshot</button></form></td></tr>"
            for r in filtered
        )
        discovery_html = f"<div class='card'><table><tr><th>Job</th><th>Eligibility</th><th>Unknown Fields</th><th>Source</th><th>Posted</th><th>Link</th><th>Track</th></tr>{trs}</table></div>"
    else:
        discovery_html = '<div class="empty">No jobs found in the database.</div>'

    # Saved searches tab
    save_search_form = """
    <form method="post" action="/jobs/saved-searches/add" class="card" style="display:flex; gap:10px; flex-wrap:wrap; align-items:center;">
      <input type="text" name="name" placeholder="Saved search name" required>
      <input type="text" name="query" placeholder="Query (e.g. FastAPI AND Python)">
      <input type="text" name="career_path" placeholder="Career path">
      <input type="text" name="schedule" placeholder="Schedule preference (manual only)">
      <button type="submit">Save Search</button>
    </form>
    """
    if saved_searches:
        ss_rows = "".join(
            f"<tr><td>{_esc(s['name'])}</td><td><code>{_esc(s['query_json'])}</code></td><td>{_esc(s['career_path'] or '-')}</td>"
            f"<td>{_esc(s['last_run_at'] or 'Never')}</td>"
            f"<td><form method='post' action='/jobs/saved-searches/{s['id']}/run'><button type='submit' class='secondary'>Run Now</button></form></td></tr>"
            for s in saved_searches
        )
        saved_html = save_search_form + f"<div class='card'><table><tr><th>Name</th><th>Query & Filters</th><th>Career Path</th><th>Last Run</th><th>Action</th></tr>{ss_rows}</table></div>"
    else:
        saved_html = save_search_form + '<div class="empty">No saved searches in the database yet.</div>'

    # Matching & Eligibility tab
    if filtered:
        m_rows = "".join(
            f"<tr><td>{_esc(r['title'])}</td><td><span class='badge'>{_esc(r['_eligibility']['status'])}</span></td>"
            f"<td>{_esc('; '.join(r['_eligibility']['reasons']))}</td></tr>"
            for r in filtered
        )
        matching_html = f"<div class='card'><table><tr><th>Job</th><th>Eligibility</th><th>Deterministic Reasons</th></tr>{m_rows}</table></div>"
    else:
        matching_html = '<div class="empty">No jobs available to evaluate eligibility.</div>'

    # Side-by-side compare + snapshots tab
    by_id = {str(r["id"]): r for r in rows}
    job_a = by_id.get(compare_a) or (rows[0] if len(rows) > 0 else None)
    job_b = by_id.get(compare_b) or (rows[1] if len(rows) > 1 else None)
    if job_a and job_b:
        options_a = "".join(f"<option value='{r['id']}' {'selected' if str(r['id']) == str(job_a['id']) else ''}>{_esc(r['title'])}</option>" for r in rows)
        options_b = "".join(f"<option value='{r['id']}' {'selected' if str(r['id']) == str(job_b['id']) else ''}>{_esc(r['title'])}</option>" for r in rows)
        compare_picker = (
            f"<form method='get' class='card' style='display:flex; gap:10px; align-items:center;'>"
            f"<input type='hidden' name='tab' value='compare'>"
            f"<select name='compare_a'>{options_a}</select> vs <select name='compare_b'>{options_b}</select>"
            f"<button type='submit'>Compare</button></form>"
        )
        def _job_card(j: dict[str, Any]) -> str:
            return (
                f"<div class='card'><h3>{_esc(j['title'])}</h3>"
                f"<p class='muted'>{_esc(j['company_name'] or 'Unknown company')} — {_esc(j['remote_mode'] or 'unknown remote')}</p>"
                f"<p>Employment: {_esc(j['employment_type'] or 'unknown')} | Salary: {_esc(j['salary_min'] or '?')} - {_esc(j['salary_max'] or '?')} {_esc(j['salary_currency'] or '')}</p>"
                f"<p>Posted: {_esc(j['posted_at'] or '-')}</p></div>"
            )
        compare_html = compare_picker + f"<div class='compare-grid'>{_job_card(job_a)}{_job_card(job_b)}</div>"
    else:
        compare_html = '<div class="empty">At least two saved jobs are needed for side-by-side comparison.</div>'

    if snapshots:
        sn_rows = "".join(
            f"<tr><td>{_esc(sn['title'] or sn['job_id'])}</td><td>{_esc(sn['captured_at'])}</td><td>{_esc(sn['changed_fields_json'])}</td></tr>"
            for sn in snapshots
        )
        compare_html += f"<div class='card'><h3>Change Snapshots</h3><table><tr><th>Job</th><th>Captured</th><th>Changed Fields</th></tr>{sn_rows}</table></div>"

    tabs = [
        ("discovery", "Discovery"),
        ("search", "Advanced Search"),
        ("saved", "Saved Searches"),
        ("matching", "Matching & Eligibility"),
        ("compare", "Side-by-Side Compare"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "discovery"
    body = (
        "<h2>Jobs</h2>"
        + _tab_bar("jobs", tabs, active_tab)
        + _tab_panel("jobs", "discovery", active_tab, filter_form + discovery_html)
        + _tab_panel("jobs", "search", active_tab, filter_form + discovery_html)
        + _tab_panel("jobs", "saved", active_tab, saved_html)
        + _tab_panel("jobs", "matching", active_tab, matching_html)
        + _tab_panel("jobs", "compare", active_tab, compare_html)
    )
    return _layout("Jobs", "jobs", body, state=state, error_msg=error_msg)


@app.post("/jobs/saved-searches/add")
def add_saved_search(
    name: str = Form(...),
    query: str = Form(""),
    career_path: str = Form(""),
    schedule: str = Form(""),
):
    from . import tier1

    tier1.save_search(name, query, career_path=career_path or None, schedule=schedule or None, enabled=False)
    return RedirectResponse("/jobs?tab=saved", status_code=303)


@app.post("/jobs/saved-searches/{search_id}/run")
def run_saved_search_route(search_id: int):
    from . import tier1

    tier1.run_saved_search(search_id)
    return RedirectResponse("/jobs?tab=saved", status_code=303)


@app.post("/jobs/{job_id}/snapshot")
def snapshot_job_route(job_id: int):
    from . import tier1

    tier1.snapshot_job(job_id)
    return RedirectResponse("/jobs?tab=compare", status_code=303)


@app.get("/sources", response_class=HTMLResponse)
def page_sources(tab: str = "centre", state: str = "ready"):
    error_msg = None
    sources = []
    discoveries = []
    try:
        conn = _get_conn()
        try:
            sources = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM jobs j WHERE j.source_id = s.id) AS live_jobs_found
                FROM sources s ORDER BY s.id ASC
                """
            ).fetchall()
            discoveries = conn.execute(
                "SELECT id, url, domain, discovery_type, approval_status, created_at FROM source_discoveries ORDER BY id DESC LIMIT 50"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    add_box = """
    <form method="post" action="/sources/add" class="card" style="display:flex; gap:10px; flex-wrap:wrap; align-items:center;">
      <strong>Add Website:</strong>
      <input type="text" name="name" placeholder="Site name" required>
      <input type="url" name="base_url" placeholder="https://..." required style="min-width:260px;">
      <input type="text" name="kind" placeholder="Method (e.g. rss, html, ats)" value="html">
      <label style="display:flex; align-items:center; gap:6px;"><input type="checkbox" name="login_needed" value="1"> Login needed</label>
      <button type="submit">Add Source</button>
    </form>
    """
    if sources:
        trs = "".join(
            f"<tr><td>{_esc(s['name'])}</td><td>{_esc(s['base_url'])}</td>"
            f"<td>{_esc(s['method'] or s['adapter_key'] or s['kind'] or '-')}</td>"
            f"<td>{'Yes' if s['login_needed'] else 'No'}</td>"
            f"<td>{_esc(s['last_successful_search'] or s['last_checked_at'] or 'Never')}</td>"
            f"<td>{s['jobs_found'] if s['jobs_found'] is not None else s['live_jobs_found']}</td>"
            f"<td>{s['relevant_jobs'] if s['relevant_jobs'] is not None else 0}</td>"
            f"<td>{s['duplicates'] if s['duplicates'] is not None else 0}</td>"
            f"<td style='max-width:260px; word-break:break-word;'>{_esc(s['last_error'] or '-')}</td>"
            f"<td><span class='badge {'err' if (s['health'] == 'error' or s['last_error']) else ('ok' if s['enabled'] else 'warn')}'>{_esc(s['health'] or ('Healthy' if s['enabled'] else 'Disabled'))}</span></td>"
            f"<td><form method='post' action='/sources/{s['id']}/toggle'><button type='submit' class='secondary'>{'Disable' if s['enabled'] else 'Enable'}</button></form></td></tr>"
            for s in sources
        )
        centre_html = (
            "<div class='card'><table><tr><th>Name</th><th>URL</th><th>Method</th><th>Login</th>"
            "<th>Last Sync</th><th>Jobs</th><th>Relevant</th><th>Dupes</th><th>Last Error</th><th>Health</th><th>Switch</th></tr>"
            f"{trs}</table></div>"
        )
    else:
        centre_html = '<div class="empty">No sources configured in the database yet.</div>'

    if discoveries:
        d_rows = "".join(
            f"<tr><td>{_esc(d['url'])}</td><td>{_esc(d['domain'] or '-')}</td><td>{_esc(d['discovery_type'] or '-')}</td>"
            f"<td><span class='badge'>{_esc(d['approval_status'] or 'pending')}</span></td></tr>"
            for d in discoveries
        )
        disc_html = f"<div class='card'><table><tr><th>URL</th><th>Domain</th><th>Discovery Type</th><th>Approval</th></tr>{d_rows}</table></div>"
    else:
        disc_html = '<div class="empty">No newly discovered sources in the database yet.</div>'

    enabled_cnt = sum(1 for s in sources if s["enabled"])
    err_cnt = sum(1 for s in sources if s["last_error"])
    tools_html = f"""
    <div class="grid">
      <div class="card"><div class="muted">Total Sources</div><div class="stat-num">{len(sources)}</div></div>
      <div class="card"><div class="muted">Enabled Sources</div><div class="stat-num">{enabled_cnt}</div></div>
      <div class="card"><div class="muted">Sources With Errors</div><div class="stat-num">{err_cnt}</div></div>
    </div>
    <div class="card">
      <h3>Free-Tier Tools Panel</h3>
      <table>
        <tr><th>Tool / Adapter</th><th>Cost Tier</th><th>Policy</th></tr>
        <tr><td>Schema.org JobPosting JSON-LD & RSS Feeds</td><td>$0 / Free</td><td>Public pages only, robots-checked</td></tr>
        <tr><td>Greenhouse / Lever / Ashby / SmartRecruiters Public APIs</td><td>$0 / Free</td><td>Rate-limited, no auth bypass</td></tr>
        <tr><td>Local SQLite + Ollama Loopback ({_esc(config.ollama_model)})</td><td>$0 / Local</td><td>No paid LLM API enabled</td></tr>
        <tr><td>Visible Playwright Chromium (Assisted Fill)</td><td>$0 / Local</td><td>No stealth plugins or proxies</td></tr>
      </table>
    </div>
    """

    tabs = [
        ("centre", "Source Centre"),
        ("add", "Add Website"),
        ("discovered", "Newly Discovered"),
        ("tools", "Health & Free-Tier Tools"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "centre"
    body = (
        "<h2>Sources</h2>"
        + _tab_bar("sources", tabs, active_tab)
        + _tab_panel("sources", "centre", active_tab, add_box + centre_html)
        + _tab_panel("sources", "add", active_tab, add_box)
        + _tab_panel("sources", "discovered", active_tab, disc_html)
        + _tab_panel("sources", "tools", active_tab, tools_html)
    )
    return _layout("Sources", "sources", body, state=state, error_msg=error_msg)


@app.post("/sources/add")
def add_source(name: str = Form(...), base_url: str = Form(...), kind: str = Form("html"), login_needed: str | None = Form(None)):
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT INTO sources (name, kind, base_url, method, login_needed, enabled) VALUES (?, ?, ?, ?, ?, 1)",
            (name.strip(), kind.strip(), base_url.strip(), kind.strip(), 1 if login_needed else 0),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/sources", status_code=303)


@app.post("/sources/{source_id}/toggle")
def toggle_source(source_id: int):
    conn = _get_conn()
    try:
        conn.execute("UPDATE sources SET enabled = CASE WHEN enabled = 1 THEN 0 ELSE 1 END WHERE id = ?", (source_id,))
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/sources", status_code=303)


@app.get("/companies", response_class=HTMLResponse)
def page_companies(tab: str = "research", state: str = "ready"):
    error_msg = None
    companies = []
    research = []
    contacts = []
    try:
        conn = _get_conn()
        try:
            companies = conn.execute(
                "SELECT id, name, website, domain, country, verification_status FROM companies ORDER BY id DESC"
            ).fetchall()
            research = conn.execute(
                "SELECT cr.id, cr.company_id, cr.source_url, cr.claim, cr.evidence_excerpt, cr.confidence, cr.checked_at, c.name AS company_name "
                "FROM company_research cr LEFT JOIN companies c ON cr.company_id = c.id ORDER BY cr.id DESC"
            ).fetchall()
            contacts = conn.execute(
                "SELECT ct.id, ct.name, ct.role, ct.public_source_url, ct.public_email, ct.verification_status, c.name AS company_name "
                "FROM contacts ct LEFT JOIN companies c ON ct.company_id = c.id ORDER BY ct.id DESC"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    evidence_form = """
    <form method="post" action="/companies/evidence/add" class="card" style="display:grid; gap:10px; max-width:680px;">
      <strong>Record Company Research Evidence</strong>
      <input type="text" name="company_name" placeholder="Company name" required>
      <input type="url" name="source_url" placeholder="Evidence source URL (https://...)" required>
      <input type="text" name="claim" placeholder="Claim (e.g. Official careers domain)" required>
      <textarea name="evidence_excerpt" rows="2" placeholder="Exact evidence excerpt..." required></textarea>
      <button type="submit">Save Evidence</button>
    </form>
    """
    if research:
        r_rows = "".join(
            f"<tr><td>{_esc(r['company_name'] or r['company_id'])}</td><td>{_esc(r['claim'])}</td>"
            f"<td>{_esc(r['evidence_excerpt'])}</td><td><a href='{_esc(r['source_url'])}' target='_blank'>Source</a></td>"
            f"<td><span class='badge'>{_esc(r['confidence'] or 'unreviewed')}</span></td></tr>"
            for r in research
        )
        research_html = evidence_form + f"<div class='card'><table><tr><th>Company</th><th>Claim</th><th>Excerpt</th><th>URL</th><th>Confidence</th></tr>{r_rows}</table></div>"
    else:
        research_html = evidence_form + '<div class="empty">No company research evidence recorded yet.</div>'

    if companies:
        c_rows = "".join(
            f"<tr><td>{_esc(c['name'])}</td><td>{_esc(c['domain'] or c['website'] or '-')}</td><td>{_esc(c['country'] or '-')}</td>"
            f"<td><span class='badge'>{_esc(c['verification_status'] or 'unverified')}</span></td>"
            f"<td><form method='post' action='/companies/{c['id']}/verify'><button type='submit' class='secondary'>Mark Verified</button></form></td></tr>"
            for c in companies
        )
        verify_html = f"<div class='card'><table><tr><th>Company</th><th>Domain / Site</th><th>Country</th><th>Verification</th><th>Action</th></tr>{c_rows}</table></div>"
    else:
        verify_html = '<div class="empty">No companies stored in the database yet.</div>'

    if contacts:
        ct_rows = "".join(
            f"<tr><td>{_esc(ct['name'] or '-')}</td><td>{_esc(ct['role'] or '-')}</td><td>{_esc(ct['company_name'] or '-')}</td>"
            f"<td>{_esc(ct['public_email'] or '-')}</td><td><span class='badge'>{_esc(ct['verification_status'] or 'pending')}</span></td></tr>"
            for ct in contacts
        )
        contacts_html = f"<div class='card'><table><tr><th>Name</th><th>Role</th><th>Company</th><th>Email</th><th>Status</th></tr>{ct_rows}</table></div>"
    else:
        contacts_html = '<div class="empty">No recruiter contacts recorded in the database yet.</div>'

    tabs = [
        ("research", "Research & Evidence"),
        ("verification", "Employer Verification"),
        ("contacts", "Recruiter Contacts"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "research"
    body = (
        "<h2>Companies</h2>"
        + _tab_bar("companies", tabs, active_tab)
        + _tab_panel("companies", "research", active_tab, research_html)
        + _tab_panel("companies", "verification", active_tab, verify_html)
        + _tab_panel("companies", "contacts", active_tab, contacts_html)
    )
    return _layout("Companies", "companies", body, state=state, error_msg=error_msg)


@app.post("/companies/evidence/add")
def add_company_evidence_route(
    company_name: str = Form(...),
    source_url: str = Form(...),
    claim: str = Form(...),
    evidence_excerpt: str = Form(...),
):
    from . import tier1

    conn = _get_conn()
    try:
        row = conn.execute("SELECT id FROM companies WHERE name = ?", (company_name.strip(),)).fetchone()
        if row:
            company_id = row["id"]
        else:
            cur = conn.execute(
                "INSERT INTO companies (name, verification_status) VALUES (?, 'unverified')",
                (company_name.strip(),),
            )
            company_id = cur.lastrowid
            conn.commit()
    finally:
        conn.close()

    tier1.record_company_evidence(company_id, source_url.strip(), claim.strip(), evidence_excerpt.strip())
    return RedirectResponse("/companies?tab=research", status_code=303)


@app.post("/companies/{company_id}/verify")
def verify_company_route(company_id: int):
    conn = _get_conn()
    try:
        conn.execute("UPDATE companies SET verification_status = 'verified' WHERE id = ?", (company_id,))
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/companies?tab=verification", status_code=303)


@app.get("/approvals", response_class=HTMLResponse)
def page_approvals():
    conn = _get_conn()
    try:
        apps = conn.execute(
            """
            SELECT a.id, a.status, j.title, j.canonical_url
            FROM applications a
            LEFT JOIN jobs j ON a.job_id = j.id
            WHERE a.status IN ('draft', 'ready')
            ORDER BY a.id DESC
            """
        ).fetchall()
        emails = conn.execute(
            "SELECT id, sender, subject, classification FROM emails WHERE classification IN ('cold_draft', 'reply_draft') ORDER BY id DESC"
        ).fetchall()
    finally:
        conn.close()

    bulk_bar = """<p class="muted">Select specific pending applications below to review in bulk. Email rows are not sent by these actions.</p>"""
    if apps:
        trs = "".join(
            f"<tr><td><input type='checkbox' name='app_ids' value='{a['id']}' form='bulk-review'></td><td>Application #{a['id']}</td><td>{_esc(a['title'] or 'Untitled')}</td><td><span class='badge'>{_esc(a['status'])}</span></td>"
            f"<td style='display:flex; gap:6px;'>"
            f"<form method='post' action='/approvals/action'><input type='hidden' name='app_id' value='{a['id']}'><button name='decision' value='approve'>Approve</button></form>"
            f"<form method='post' action='/approvals/action'><input type='hidden' name='app_id' value='{a['id']}'><button name='decision' value='reject' class='danger'>Reject</button></form>"
            f"</td></tr>"
            for a in apps
        )
        app_html = f"<div class='card'><table><tr><th>Select</th><th>Item</th><th>Job</th><th>Status</th><th>Action</th></tr>{trs}</table><form id='bulk-review' method='post' action='/approvals/bulk'><label>Type APPROVE SELECTED or REJECT SELECTED <input name='confirmation' required></label><button name='decision' value='approve'>Approve selected</button> <button name='decision' value='reject' class='danger'>Reject selected</button></form></div>"
    else:
        app_html = '<div class="empty">No pending applications, cold emails, or reply drafts to approve.</div>'

    email_html = ""
    if emails:
        etrs = "".join(
            f"<tr><td>{_esc(e['classification'])}</td><td>{_esc(e['subject'])}</td><td>{_esc(e['sender'])}</td></tr>"
            for e in emails
        )
        email_html = f"<div class='card'><h3>Email Drafts</h3><table><tr><th>Type</th><th>Subject</th><th>To/From</th></tr>{etrs}</table></div>"

    return _layout("Approvals", "approvals", f"<h2>Approvals</h2>{bulk_bar}{app_html}{email_html}")


@app.post("/approvals/action")
def approval_action(app_id: int = Form(...), decision: str = Form(...)):
    new_status = "ready" if decision == "approve" else "rejected"
    conn = _get_conn()
    try:
        conn.execute("UPDATE applications SET status = ? WHERE id = ?", (new_status, app_id))
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/approvals", status_code=303)


@app.post("/approvals/bulk")
def approval_bulk(decision: str = Form(...), confirmation: str = Form(...), app_ids: list[int] = Form(...)):
    tier5.bulk_application_action(app_ids, decision, confirmation)
    return RedirectResponse("/approvals", status_code=303)


@app.get("/manual", response_class=HTMLResponse)
def page_manual():
    conn = _get_conn()
    try:
        jobs = conn.execute(
            """
            SELECT j.id, j.title, j.canonical_url, a.status AS app_status
            FROM jobs j
            LEFT JOIN applications a ON a.job_id = j.id
            WHERE a.status IN ('manual', 'manual action required', 'ready') OR a.id IS NULL
            ORDER BY j.id DESC LIMIT 50
            """
        ).fetchall()
        answers = conn.execute("SELECT question, answer, verification_state FROM answer_bank ORDER BY id ASC").fetchall()
        doc = conn.execute("SELECT id, filename FROM documents WHERE kind = 'resume_source' ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()

    resume_link = f'<a href="/documents/{doc["id"]}/download">Download {_esc(doc["filename"])}</a>' if doc else "No resume uploaded"
    jobs_html = (
        "<table><tr><th>Job</th><th>Status</th><th>Link</th><th>Resume</th></tr>"
        + "".join(
            f"<tr><td>{_esc(j['title'])}</td><td>{_esc(j['app_status'] or 'not started')}</td>"
            f"<td>{f'<a href=\"{_esc(j['canonical_url'])}\" target=\"_blank\">Open Form</a>' if j['canonical_url'] else '-'}</td>"
            f"<td>{resume_link}</td></tr>"
            for j in jobs
        )
        + "</table>"
        if jobs
        else '<div class="empty">No manual-apply jobs in the database yet.</div>'
    )
    ans_html = (
        "<table><tr><th>Question</th><th>Pre-written Answer</th><th>State</th></tr>"
        + "".join(
            f"<tr><td>{_esc(a['question'])}</td><td>{_esc(a['answer'] or '(blank)')}</td><td><span class='badge'>{_esc(a['verification_state'])}</span></td></tr>"
            for a in answers
        )
        + "</table>"
        if answers
        else '<div class="empty">No pre-written answers in answer_bank.</div>'
    )
    return _layout(
        "Apply Manually",
        "manual",
        f"<h2>Apply Manually</h2><div class='card'>{jobs_html}</div><div class='card'><h3>Pre-written Answers</h3>{ans_html}</div>",
    )


@app.get("/documents/{doc_id}/download")
def download_document(doc_id: int):
    conn = _get_conn()
    try:
        row = conn.execute("SELECT filename, storage_path FROM documents WHERE id = ?", (doc_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return HTMLResponse("Document not found", status_code=404)
    path = Path(row["storage_path"])
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        return HTMLResponse("File missing on disk", status_code=404)
    return FileResponse(path, filename=row["filename"])


@app.get("/applications", response_class=HTMLResponse)
def page_applications(status: str = Query(""), tab: str = Query("tracker"), state: str = Query("ready"), err: str = Query(""), fill_msg: str = Query("")):
    error_msg = err or None
    rows: list[Any] = []
    events: list[Any] = []
    pending_apps: list[Any] = []
    manual_jobs: list[Any] = []
    try:
        conn = _get_conn()
        try:
            sql = """
            SELECT a.id, a.job_id, a.status, a.applied_at, a.submission_mode, a.external_reference, j.title, j.canonical_url
            FROM applications a
            LEFT JOIN jobs j ON a.job_id = j.id
            """
            params: list[Any] = []
            if status:
                sql += " WHERE a.status = ?"
                params.append(status)
            sql += " ORDER BY a.id DESC LIMIT 100"
            rows = conn.execute(sql, params).fetchall()
            events = conn.execute(
                "SELECT ae.id, ae.application_id, ae.event_type, ae.occurred_at, ae.source "
                "FROM application_events ae ORDER BY ae.id DESC LIMIT 50"
            ).fetchall()
            pending_apps = conn.execute(
                "SELECT a.id, a.status, j.title FROM applications a LEFT JOIN jobs j ON a.job_id = j.id "
                "WHERE a.status IN ('draft', 'ready') ORDER BY a.id DESC LIMIT 50"
            ).fetchall()
            manual_jobs = conn.execute(
                "SELECT j.id, j.title, j.canonical_url FROM jobs j ORDER BY j.id DESC LIMIT 50"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    status_tabs = " ".join(
        f'<a href="/applications?status={s}&tab=tracker" class="nav-link {"active" if status == s else ""}">{s or "All"}</a>'
        for s in ("", "draft", "ready", "submitted", "confirmed", "failed", "manual")
    )
    if rows:
        trs = "".join(
            f"<tr><td>#{r['id']}</td><td>{_esc(r['title'] or '-')}</td><td><span class='badge'>{_esc(r['status'])}</span></td>"
            f"<td>{_esc(r['submission_mode'] or '-')}</td><td>{_esc(r['applied_at'] or '-')}</td><td>{_esc(r['external_reference'] or '-')}</td>"
            f"<td style='display:flex; gap:6px; flex-wrap:wrap;'>"
            f"<form method='post' action='/applications/{r['id']}/open-and-fill' style='display:inline;'><button type='submit'>Open &amp; Fill</button></form>"
            f"<form method='post' action='/applications/{r['id']}/mark-submitted' style='display:inline;'><button type='submit' class='secondary'>Mark submitted</button></form>"
            f"</td></tr>"
            for r in rows
        )
        tracker_table = f"<div class='card'><table><tr><th>ID</th><th>Job</th><th>Status</th><th>Mode</th><th>Applied At</th><th>Ref</th><th>Action</th></tr>{trs}</table></div>"
    else:
        tracker_table = '<div class="empty">No applications recorded in the database yet.</div>'

    if events:
        e_rows = "".join(
            f"<tr><td>App #{e['application_id']}</td><td>{_esc(e['event_type'])}</td><td>{_esc(e['occurred_at'])}</td><td>{_esc(e['source'] or '-')}</td></tr>"
            for e in events
        )
        timelines_html = f"<div class='card'><h3>Timelines</h3><table><tr><th>App</th><th>Event</th><th>Time</th><th>Source</th></tr>{e_rows}</table></div>"
    else:
        timelines_html = '<div class="empty">No application timeline events recorded yet.</div>'
    tracker_html = f"<div class='card'>{status_tabs}</div>{tracker_table}{timelines_html}"

    prep_html = (
        "<div class='card'><p class='muted'>Prepare tailored CVs and answers before submitting. Review in <a href='/cvs'>CVs</a> or <a href='/manual'>Apply Manually</a>.</p></div>"
        + (
            "<div class='card'><table><tr><th>Job</th><th>Form</th></tr>"
            + "".join(
                f"<tr><td>{_esc(j['title'])}</td><td>{f'<a href=\"{_esc(j['canonical_url'])}\" target=\"_blank\">Open Form</a>' if j['canonical_url'] else '-'}</td></tr>"
                for j in manual_jobs
            )
            + "</table></div>"
            if manual_jobs
            else '<div class="empty">No jobs prepared for application yet.</div>'
        )
    )

    if pending_apps:
        p_rows = "".join(
            f"<tr><td>App #{a['id']}</td><td>{_esc(a['title'] or '-')}</td><td><span class='badge'>{_esc(a['status'])}</span></td>"
            f"<td><form method='post' action='/approvals/action' style='display:inline'><input type='hidden' name='app_id' value='{a['id']}'><button name='decision' value='approve'>Approve</button></form> "
            f"<form method='post' action='/approvals/action' style='display:inline'><input type='hidden' name='app_id' value='{a['id']}'><button name='decision' value='reject' class='danger'>Reject</button></form></td></tr>"
            for a in pending_apps
        )
        approvals_html = f"<div class='card'><table><tr><th>ID</th><th>Job</th><th>Status</th><th>Decision</th></tr>{p_rows}</table><p><a href='/approvals'>Open Bulk Approvals</a></p></div>"
    else:
        approvals_html = '<div class="empty">No pending applications awaiting approval.</div>'

    fill_notice = f"<div class='card'><strong>Result:</strong> {_esc(fill_msg)}</div>" if fill_msg else ""
    assisted_html = f"""
    {fill_notice}
    <div class="card">
      <h3>Assisted Fill (Local Chrome CDP 127.0.0.1:9333)</h3>
      <p class="muted">1. Approve your verified tailored CVs so PDFs are exported. 2. Click <strong>Open &amp; Fill Next Application</strong> to launch Assisted Chrome, open the job URL, fill your verified profile, and attach your tailored CV PDF (stops before Submit so you review &amp; click Submit).</p>
      <div style="display:flex; gap:10px; flex-wrap:wrap; align-items:center;">
        <form method="post" action="/cvs/approve-all-verified" style="display:inline;">
          <button type="submit" class="secondary">Approve All Verified CVs &amp; Export PDFs</button>
        </form>
        <form method="post" action="/applications/open-next-fill" style="display:inline;">
          <button type="submit">Open &amp; Fill Next Application</button>
        </form>
        <form method="post" action="/applications/assisted-fill" style="display:inline;">
          <button type="submit" class="secondary">Fill Currently Open Chrome Tab</button>
        </form>
      </div>
    </div>
    """

    tabs = [
        ("tracker", "Tracker & Timelines"),
        ("prep", "Preparation"),
        ("approvals", "Approvals"),
        ("assisted", "Assisted Fill"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "tracker"
    body = (
        "<h2>Applications</h2>"
        + _tab_bar("applications", tabs, active_tab)
        + _tab_panel("applications", "tracker", active_tab, tracker_html)
        + _tab_panel("applications", "prep", active_tab, prep_html)
        + _tab_panel("applications", "approvals", active_tab, approvals_html)
        + _tab_panel("applications", "assisted", active_tab, assisted_html)
    )
    return _layout("Applications", "applications", body, state=state, error_msg=error_msg)


@app.post("/applications/assisted-fill")
def applications_assisted_fill_route():
    from .ats.assisted import AssistedFiller, load_assisted_settings
    from .ats.profile import load_verified_profile

    try:
        profile = load_verified_profile(config.database_url)
        filler = AssistedFiller(load_assisted_settings(config.database_url))
        res = filler.fill_current_page(profile, database_url=config.database_url, screenshot_dir=ROOT / "data" / "screenshots")
        msg = f"Status: {res.status}; filled: {', '.join(res.filled_fields.keys()) or 'none'}; needs_my_answer: {len(res.needs_my_answer)}"
        if res.blocker_reason:
            msg += f" ({res.blocker_reason})"
        return RedirectResponse(f"/applications?tab=assisted&fill_msg={_esc(msg)}", status_code=303)
    except Exception as exc:
        return RedirectResponse(f"/applications?tab=assisted&err={_esc(str(exc))}", status_code=303)


@app.post("/cvs/approve-all-verified")
def approve_all_verified_cvs_route():
    from urllib.parse import quote_plus
    from .db import make_engine
    from . import custom_cv

    engine = make_engine(config.database_url)
    approved_count = 0
    try:
        conn = _get_conn()
        try:
            rows = conn.execute(
                "SELECT id FROM cvs WHERE job_id IS NOT NULL AND approval_status != 'approved' ORDER BY id ASC"
            ).fetchall()
        finally:
            conn.close()
        for r in rows:
            try:
                custom_cv.approve_cv(int(r["id"]), engine)
                approved_count += 1
            except Exception:
                continue
    finally:
        engine.dispose()
    return RedirectResponse(
        f"/applications?tab=assisted&fill_msg={quote_plus(f'Approved and exported DOCX/PDF for {approved_count} verified tailored CV(s).')}",
        status_code=303,
    )


@app.post("/applications/open-next-fill")
def applications_open_next_fill_route():
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT id FROM applications WHERE status IN ('draft', 'ready') ORDER BY id ASC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return RedirectResponse("/applications?tab=assisted&fill_msg=No+draft+or+ready+applications+left+to+fill.", status_code=303)
    return applications_open_and_fill_route(int(row["id"]))


@app.post("/applications/{app_id}/open-and-fill")
def applications_open_and_fill_route(app_id: int):
    from .ats.assisted import AssistedFiller, load_assisted_settings
    from .ats.profile import load_verified_profile

    conn = _get_conn()
    try:
        row = conn.execute(
            """
            SELECT a.id, j.canonical_url, j.apply_url, c.structured_content_json
            FROM applications a
            JOIN jobs j ON a.job_id = j.id
            LEFT JOIN cvs c ON a.cv_id = c.id
            WHERE a.id = ?
            """,
            (app_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Application not found")
    target_url = row["apply_url"] or row["canonical_url"]
    if not target_url:
        return RedirectResponse("/applications?tab=assisted&fill_msg=No+application+URL+found+for+this+job", status_code=303)

    resume_path = None
    try:
        sc = json.loads(row["structured_content_json"] or "{}")
        pdf_path = (sc.get("exports") or {}).get("pdf_path")
        if pdf_path and Path(pdf_path).exists():
            resume_path = Path(pdf_path)
    except Exception:
        pass

    try:
        profile = load_verified_profile(config.database_url)
        filler = AssistedFiller(load_assisted_settings(config.database_url))
        res = filler.open_and_fill_url(
            target_url,
            profile,
            tailored_resume_path=resume_path,
            database_url=config.database_url,
        )
        msg = res.error or res.blocker_reason or f"Opened {target_url} and filled {len(res.filled_fields)} field(s). Review in Chrome and click Submit manually."
        return RedirectResponse(f"/applications?tab=assisted&fill_msg={_esc(msg)}", status_code=303)
    except Exception as exc:
        return RedirectResponse(f"/applications?tab=assisted&fill_msg={_esc(str(exc))}", status_code=303)


@app.post("/applications/{app_id}/mark-submitted")
def applications_mark_submitted_route(app_id: int):
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE applications SET status = 'submitted', applied_at = ? WHERE id = ?",
            (now_str, app_id),
        )
        conn.commit()
    finally:
        conn.close()
    tier5._audit(tier5.make_engine(config.database_url), "application_submission_recorded", "application", app_id,
                 outcome="user_reported", details={"source": "dashboard_status_action"})
    return RedirectResponse("/applications?tab=tracker", status_code=303)


def _decode_json_scalar(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
            return "" if decoded is None else str(decoded)
        except (ValueError, TypeError):
            return raw
    return str(raw)


@app.get("/profile", response_class=HTMLResponse)
def page_profile(portal_cat: str = "all", setup_msg: str = ""):
    from .db import make_engine
    from . import portal_registry

    engine = make_engine(config.database_url)
    try:
        portal_rows: list[dict[str, Any]] = []
        portal_err = None
        try:
            portal_rows = portal_registry.list_portal_profiles(engine=engine)
            if not portal_rows:
                portal_registry.seed_portal_profiles(engine=engine)
                portal_rows = portal_registry.list_portal_profiles(engine=engine)
        except Exception as exc:
            portal_err = str(exc)
    finally:
        engine.dispose()

    conn = _get_conn()
    try:
        fields = conn.execute("SELECT id, field_key, value_json, verification_state FROM profile_fields ORDER BY id ASC").fetchall()
        facts = conn.execute("SELECT id, category, statement, verification_state FROM fact_bank ORDER BY id ASC LIMIT 50").fetchall()
    finally:
        conn.close()

    if fields:
        f_rows = "".join(
            f"<tr><td>{_esc(f['field_key'])}</td>"
            f"<td><form method='post' action='/profile/{f['id']}/update' style='display:flex; gap:6px;'>"
            f"<input type='text' name='value' value='{_esc(_decode_json_scalar(f['value_json']))}' style='min-width:260px;'>"
            f"<button type='submit' class='secondary'>Save</button></form></td>"
            f"<td><span class='badge'>{_esc(f['verification_state'])}</span></td>"
            f"<td><form method='post' action='/profile/{f['id']}/confirm'><button type='submit'>Confirm</button></form></td></tr>"
            for f in fields
        )
        fields_html = f"<div class='card'><h3>Profile Details</h3><table><tr><th>Field</th><th>Value</th><th>State</th><th>Confirm</th></tr>{f_rows}</table></div>"
    else:
        fields_html = '<div class="empty">No profile fields imported yet.</div>'

    cat_labels = {
        "all": "All Sites",
        "india_portal": "India Portals",
        "ai_ml_board": "AI/ML Boards",
        "company_careers": "Company Careers",
        "global_board": "Global Boards",
    }
    selected_cat = portal_cat if portal_cat in cat_labels else "all"
    filtered_portals = [
        p for p in portal_rows
        if selected_cat == "all" or p.get("category") == selected_cat
    ]
    connected_cnt = sum(1 for p in portal_rows if p.get("connection_state") == "connected")
    opened_cnt = sum(1 for p in portal_rows if p.get("connection_state") == "setup_opened")
    disconnected_cnt = sum(1 for p in portal_rows if p.get("connection_state") == "disconnected")

    cat_links = " ".join(
        f"<a href='/profile?portal_cat={key}#job-site-profiles' class='btn {'secondary' if key != selected_cat else ''}' style='padding:4px 10px; font-size:13px;'>{_esc(label)}</a>"
        for key, label in cat_labels.items()
    )
    if portal_err:
        portals_html = f"<div class='card' id='job-site-profiles'><h3>Job-Site Profiles</h3><div class='empty'>Portal registry unavailable: {_esc(portal_err)}</div></div>"
    elif filtered_portals:
        p_rows = []
        for p in filtered_portals:
            st = str(p.get("connection_state") or "disconnected")
            badge_cls = "ok" if st == "connected" else ("warn" if st == "setup_opened" else "")
            fill_badge = "<span class='badge ok'>Assisted Fill</span>" if p.get("supports_assisted_fill") else "<span class='badge'>Manual Setup</span>"
            setup_url = p.get("profile_setup_url") or p.get("portal_url") or "#"
            site_key = str(p.get("site_key") or "")
            if st == "connected":
                actions_html = (
                    f"<form method='post' action='/portal-profiles/{_esc(site_key)}/disconnect' style='display:inline;'>"
                    f"<input type='hidden' name='portal_cat' value='{_esc(selected_cat)}'>"
                    f"<button type='submit' class='secondary'>Disconnect</button></form>"
                )
            else:
                actions_html = (
                    f"<form method='post' action='/portal-profiles/{_esc(site_key)}/launch-setup' style='display:inline;'>"
                    f"<input type='hidden' name='portal_cat' value='{_esc(selected_cat)}'>"
                    f"<button type='submit'>Launch Browser Setup</button></form> "
                    f"<form method='post' action='/portal-profiles/{_esc(site_key)}/connect' style='display:inline;'>"
                    f"<input type='hidden' name='portal_cat' value='{_esc(selected_cat)}'>"
                    f"<input type='hidden' name='state' value='connected'>"
                    f"<button type='submit' class='secondary'>Connect</button></form>"
                )
                if st == "setup_opened":
                    actions_html += (
                        f" <form method='post' action='/portal-profiles/{_esc(site_key)}/disconnect' style='display:inline;'>"
                        f"<input type='hidden' name='portal_cat' value='{_esc(selected_cat)}'>"
                        f"<button type='submit' class='secondary'>Disconnect</button></form>"
                    )
            p_rows.append(
                f"<tr><td><strong>{_esc(p.get('display_name'))}</strong><div class='muted' style='font-size:12px;'>{_esc(p.get('notes') or '')}</div></td>"
                f"<td><span class='badge'>{_esc(p.get('category'))}</span> <span class='badge'>Tier {_esc(p.get('tier'))}</span></td>"
                f"<td>{fill_badge}</td>"
                f"<td><span class='badge {badge_cls}'>{_esc(st)}</span></td>"
                f"<td><a href='{_esc(setup_url)}' target='_blank' rel='noopener'>Open Setup</a></td>"
                f"<td>{actions_html}</td></tr>"
            )
        setup_banner = f"<div class='card' style='border-left:4px solid #2e7d32;'><strong>Browser Setup:</strong> {_esc(setup_msg)}</div>" if setup_msg else ""
        portals_html = (
            setup_banner
            + "<div class='card' id='job-site-profiles'>"
            "<h3>Job-Site Profiles (Connect / Disconnect)</h3>"
            "<p class='muted'>Links your uploaded resume &amp; confirmed profile details to supported portals without storing passwords, cookies, or tokens. Log in directly in your visible browser when opening setup.</p>"
            f"<div style='display:flex; gap:12px; flex-wrap:wrap; align-items:center; margin-bottom:10px;'>"
            f"<span class='badge ok'>Connected: {connected_cnt}</span>"
            f"<span class='badge warn'>Setup Opened: {opened_cnt}</span>"
            f"<span class='badge'>Disconnected: {disconnected_cnt}</span>"
            f"<form method='post' action='/portal-profiles/auto-setup-next' style='display:inline; margin-left:auto;'>"
            f"<input type='hidden' name='portal_cat' value='{_esc(selected_cat)}'>"
            f"<button type='submit'>Auto-Setup Next Unconnected Portal</button></form>"
            f"</div>"
            f"<div style='display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px;'>{cat_links}</div>"
            "<table><tr><th>Portal</th><th>Category / Tier</th><th>Fill Mode</th><th>Status</th><th>Setup Page</th><th>Action</th></tr>"
            + "".join(p_rows)
            + "</table></div>"
        )
    else:
        portals_html = (
            f"<div class='card' id='job-site-profiles'><h3>Job-Site Profiles (Connect / Disconnect)</h3>"
            f"<div style='display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px;'>{cat_links}</div>"
            f"<div class='empty'>No portals in this category.</div></div>"
        )

    if facts:
        s_rows = "".join(
            f"<tr><td>{_esc(f['category'])}</td><td>{_esc(f['statement'])}</td><td><span class='badge'>{_esc(f['verification_state'])}</span></td></tr>"
            for f in facts
        )
        facts_html = f"<div class='card'><h3>Skills & Evidence Facts</h3><table><tr><th>Category</th><th>Statement</th><th>State</th></tr>{s_rows}</table></div>"
    else:
        facts_html = '<div class="empty">No skills/facts in fact_bank yet.</div>'

    return _layout("Profile", "profile", f"<h2>Profile</h2>{fields_html}{portals_html}{facts_html}")


@app.post("/portal-profiles/auto-setup-next")
def auto_setup_next_portal_route(portal_cat: str = Form("all")):
    from urllib.parse import quote_plus
    from .db import make_engine
    from . import portal_registry

    engine = make_engine(config.database_url)
    try:
        rows = portal_registry.list_portal_profiles(
            engine=engine,
            category=None if portal_cat == "all" else portal_cat,
            connection_state="disconnected",
        )
    finally:
        engine.dispose()

    candidates = [r for r in rows if r.get("supports_assisted_fill")] or rows
    if not candidates:
        return RedirectResponse(
            f"/profile?portal_cat={portal_cat}&setup_msg={quote_plus('All portals in this category are already opened or connected.')}#job-site-profiles",
            status_code=303,
        )
    candidates.sort(key=lambda r: (str(r.get("tier") or "Z"), str(r.get("display_name") or "")))
    return launch_portal_profile_setup_route(str(candidates[0]["site_key"]), portal_cat=portal_cat)


@app.post("/portal-profiles/{site_key}/launch-setup")
def launch_portal_profile_setup_route(
    site_key: str,
    portal_cat: str = Form("all"),
):
    from urllib.parse import quote_plus
    from .ats.assisted import AssistedFiller, load_assisted_settings
    from .ats.profile import load_verified_profile
    from .db import make_engine
    from . import portal_registry

    engine = make_engine(config.database_url)
    try:
        portal = portal_registry.connect_portal_profile(site_key, engine=engine, state="setup_opened")
    except portal_registry.PortalRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        engine.dispose()

    setup_url = portal.get("profile_setup_url") or portal.get("portal_url")
    resume_path = None
    inputs_dir = ROOT / "inputs"
    if inputs_dir.exists():
        pdfs = sorted(inputs_dir.glob("*.pdf"))
        if pdfs:
            resume_path = pdfs[0]

    try:
        profile = load_verified_profile(config.database_url)
        filler = AssistedFiller(load_assisted_settings(config.database_url))
        res = filler.open_and_fill_url(
            setup_url,
            profile,
            tailored_resume_path=resume_path,
            database_url=config.database_url,
        )
        msg = res.error or res.blocker_reason or f"Opened {portal.get('display_name')} in Assisted Chrome and pre-filled {len(res.filled_fields)} field(s). Log in if prompted and click Connect when ready."
    except Exception as exc:
        msg = f"Marked {portal.get('display_name')} as setup_opened; browser launch note: {exc}"
    return RedirectResponse(f"/profile?portal_cat={portal_cat}&setup_msg={quote_plus(msg)}#job-site-profiles", status_code=303)


@app.post("/portal-profiles/{site_key}/connect")
def connect_portal_profile_route(
    site_key: str,
    state: str = Form("connected"),
    portal_cat: str = Form("all"),
):
    from .db import make_engine
    from . import portal_registry

    engine = make_engine(config.database_url)
    try:
        portal_registry.connect_portal_profile(site_key, engine=engine, state=state)
    except portal_registry.PortalRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        engine.dispose()
    return RedirectResponse(f"/profile?portal_cat={portal_cat}#job-site-profiles", status_code=303)


@app.post("/portal-profiles/{site_key}/disconnect")
def disconnect_portal_profile_route(
    site_key: str,
    portal_cat: str = Form("all"),
):
    from .db import make_engine
    from . import portal_registry

    engine = make_engine(config.database_url)
    try:
        portal_registry.disconnect_portal_profile(site_key, engine=engine)
    except portal_registry.PortalRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        engine.dispose()
    return RedirectResponse(f"/profile?portal_cat={portal_cat}#job-site-profiles", status_code=303)


@app.get("/api/portal-profiles")
def api_portal_profiles(category: str | None = None, connection_state: str | None = None):
    from .db import make_engine
    from . import portal_registry

    engine = make_engine(config.database_url)
    try:
        if not portal_registry.list_portal_profiles(engine=engine):
            portal_registry.seed_portal_profiles(engine=engine)
        rows = portal_registry.list_portal_profiles(
            engine=engine,
            category=category,
            connection_state=connection_state,
        )
        return JSONResponse({"portals": rows, "count": len(rows)})
    except portal_registry.PortalRegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        engine.dispose()


@app.post("/profile/{field_id}/update")
def update_profile_field(field_id: int, value: str = Form(...)):
    cleaned = value.strip()
    encoded = json.dumps(int(cleaned) if cleaned.isdigit() else cleaned)
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE profile_fields SET value_json = ?, verification_state = 'pending', verified_at = NULL WHERE id = ?",
            (encoded, field_id),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/{field_id}/confirm")
def confirm_profile_field(field_id: int):
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    conn = _get_conn()
    try:
        conn.execute(
            "UPDATE profile_fields SET verification_state = 'confirmed', verified_at = ? WHERE id = ?",
            (now_str, field_id),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/profile", status_code=303)


@app.get("/settings", response_class=HTMLResponse)
def page_settings(
    tab: str = "automation",
    state: str = "ready",
    local_kwh: str = "",
    electricity_rate: str = "",
    cloud_monthly: str = "",
    currency: str = "INR",
    err: str = "",
):
    from . import tier6
    from .db import make_engine

    error_msg = err or None
    vals: dict[str, Any] = {}
    workflows: dict[str, bool] = {}
    integrations: list[dict[str, Any]] = []
    audit_rows: list[Any] = []
    health: dict[str, Any] = {"status": "unknown", "database_integrity": "unknown", "task_counts": {}, "database_size_bytes": None}
    queue_rows: list[dict[str, Any]] = []
    cost_comparison: dict[str, Any] | None = None
    backups: list[dict[str, Any]] = []
    try:
        conn = _get_conn()
        try:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
            vals = {
                r["key"]: json.loads(r["value_json"])
                if isinstance(r["value_json"], (str, bytes, bytearray))
                else r["value_json"]
                for r in rows
                if r["value_json"] is not None
            }
            audit_rows = conn.execute(
                "SELECT id, actor, action, entity_type, entity_id, occurred_at, outcome FROM audit_log ORDER BY id DESC LIMIT 50"
            ).fetchall()
        finally:
            conn.close()
        engine = make_engine(config.database_url)
        workflows = tier5.automation_settings(engine)
        integrations = tier5.integration_registry(engine)
        health = tier6.health_report(engine, audit=False)
        queue_rows = tier6.TaskQueue(engine).status()[:20]
        if local_kwh and electricity_rate and cloud_monthly:
            cost_comparison = tier6.compare_monthly_cost(
                float(local_kwh), float(electricity_rate), float(cloud_monthly), currency
            )
        backup_dir = ROOT / "data" / "backups"
        if backup_dir.exists():
            for mf in sorted(backup_dir.glob("*.manifest.json"), reverse=True)[:10]:
                try:
                    rec = json.loads(mf.read_text(encoding="utf-8"))
                    rec["name"] = mf.name.removesuffix(".manifest.json")
                    backups.append(rec)
                except Exception:
                    continue
    except Exception as exc:
        error_msg = str(exc)

    cap_default = vals.get("assisted_fill.daily_cap_default", 10)
    cap_linkedin = vals.get("assisted_fill.daily_cap_linkedin", 5)
    auto_mode = bool(vals.get("auto_mode.enabled", False))
    prefs = vals.get("notifications.preferences", {}) or {}
    quiet = prefs.get("quiet_hours", {}) or {}

    automation_html = f"""
    <form method="post" action="/settings/update" class="card" style="display:grid; gap:14px; max-width:540px;">
      <label>Default Daily Cap per Site:
        <input type="number" name="daily_cap_default" value="{_esc(cap_default)}" min="1" max="100">
      </label>
      <label>LinkedIn Daily Cap:
        <input type="number" name="daily_cap_linkedin" value="{_esc(cap_linkedin)}" min="1" max="50">
      </label>
      <label style="display:flex; align-items:center; gap:8px;">
        <input type="checkbox" name="auto_mode" value="1" {"checked" if auto_mode else ""}>
        Legacy Auto Mode flag (does not submit applications)
      </label>
      <button type="submit">Save Settings</button>
    </form>
    <div class="card"><h3>Independent workflows</h3><p class="muted">Paused workflows are skipped by the daily runner. Auto-submit is unsupported and stays off.</p>
      {''.join(f"<form method='post' action='/settings/automation' style='display:inline-block;margin:6px'><input type='hidden' name='workflow' value='{_esc(name)}'><input type='hidden' name='enabled' value='{'0' if enabled else '1'}'><button class='secondary' {'disabled' if name == 'auto_submit' else ''}>{'Pause' if enabled else 'Enable'} {_esc(name.replace('_',' '))}</button><span class='badge'>{'enabled' if enabled else 'off'}</span></form>" for name, enabled in workflows.items())}
    </div>
    <div class="card"><h3>Quiet hours</h3><form method="post" action="/settings/quiet-hours"><label><input type="checkbox" name="enabled" value="1" {'checked' if quiet else ''}> Defer local notifications during quiet hours</label><br><label>Start <input name="start" value="{_esc(quiet.get('start','22:00'))}"></label> <label>End <input name="end" value="{_esc(quiet.get('end','07:00'))}"></label> <label>Timezone <input name="timezone_name" value="{_esc(quiet.get('timezone','Asia/Kolkata'))}"></label><button>Save quiet hours</button></form></div>
    """

    integrations_html = (
        f"<div class='card'><h3>Integrations</h3><table><tr><th>Provider</th><th>Status</th><th>Scopes</th></tr>"
        + "".join(
            f"<tr><td>{_esc(x['provider'])}</td><td><span class='badge'>{_esc(x['status'])}</span></td>"
            f"<td>{_esc(', '.join(x['scopes']) if isinstance(x['scopes'], list) else x['scopes'])}</td></tr>"
            for x in integrations
        )
        + "</table></div>"
        if integrations
        else '<div class="empty">No integrations registered.</div>'
    )

    if audit_rows:
        a_rows = "".join(
            f"<tr><td>{_esc(a['occurred_at'])}</td><td>{_esc(a['actor'])}</td><td>{_esc(a['action'])}</td>"
            f"<td>{_esc(a['entity_type'])} #{_esc(a['entity_id'] or '-')}</td><td><span class='badge'>{_esc(a['outcome'])}</span></td></tr>"
            for a in audit_rows
        )
        audit_html = f"<div class='card'><h3>Audit History</h3><table><tr><th>Time</th><th>Actor</th><th>Action</th><th>Entity</th><th>Outcome</th></tr>{a_rows}</table></div>"
    else:
        audit_html = '<div class="empty">No audit log events recorded yet.</div>'

    q_html = (
        "<table><tr><th>ID</th><th>Task</th><th>Status</th><th>Error</th></tr>"
        + "".join(
            f"<tr><td>#{q['id']}</td><td>{_esc(q['task_type'])}</td><td><span class='badge'>{_esc(q['status'])}</span></td><td>{_esc(q['error_code'] or '-')}</td></tr>"
            for q in queue_rows
        )
        + "</table>"
        if queue_rows
        else '<div class="empty">No queued or completed tasks in task_runs yet.</div>'
    )
    health_html = f"""
    <div class="grid">
      <div class="card"><div class="muted">System Status</div><div class="stat-num">{_esc(health['status'])}</div></div>
      <div class="card"><div class="muted">SQLite Quick Check</div><div class="stat-num">{_esc(health['database_integrity'])}</div></div>
      <div class="card"><div class="muted">DB Size (bytes)</div><div class="stat-num">{_esc(health.get('database_size_bytes') if health.get('database_size_bytes') is not None else '-')}</div></div>
      <div class="card"><div class="muted">Ollama Endpoint</div><div class="stat-num" style="font-size:16px;">{_esc(config.ollama_base_url)}</div></div>
    </div>
    <div class="card"><h3>Task Queue</h3>{q_html}</div>
    """

    cloud_policy = tier6.cloud_worker_allowed("greenhouse", "auto-submit")
    backup_list = (
        "<table><tr><th>Backup</th><th>Created</th><th>SHA-256</th><th>Protection</th></tr>"
        + "".join(
            f"<tr><td>{_esc(b.get('name'))}</td><td>{_esc(b.get('created_at'))}</td><td><code>{_esc((b.get('sha256') or '')[:16])}...</code></td><td>{_esc(b.get('protection'))}</td></tr>"
            for b in backups
        )
        + "</table>"
        if backups
        else '<div class="empty">No encrypted backups created yet.</div>'
    )
    cost_form = f"""
    <form method="get" action="/settings" class="card" style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
      <input type="hidden" name="tab" value="deploy">
      <strong>Hosting Cost Comparison:</strong>
      <input type="number" step="0.1" min="0" name="local_kwh" value="{_esc(local_kwh)}" placeholder="Local kWh/mo" required>
      <input type="number" step="0.01" min="0" name="electricity_rate" value="{_esc(electricity_rate)}" placeholder="Rate/kWh" required>
      <input type="number" step="0.01" min="0" name="cloud_monthly" value="{_esc(cloud_monthly)}" placeholder="Cloud/mo" required>
      <input type="text" name="currency" value="{_esc(currency)}" placeholder="Currency" style="width:70px;">
      <button type="submit" class="secondary">Compare</button>
    </form>
    """
    cost_out = (
        f"<div class='card'><p>Local electricity: <strong>{cost_comparison['local_electricity_monthly']} {cost_comparison['currency']}</strong> · "
        f"Cloud: <strong>{cost_comparison['cloud_monthly']} {cost_comparison['currency']}</strong> · "
        f"Diff: <strong>{cost_comparison['local_minus_cloud']} {cost_comparison['currency']}</strong></p>"
        f"<p class='muted'>{_esc(cost_comparison['basis'])}</p></div>"
        if cost_comparison
        else ""
    )
    deploy_html = f"""
    <div class="card">
      <h3>Verified Backups (Windows DPAPI + SHA-256)</h3>
      <form method="post" action="/settings/backup"><button type="submit">Create Verified Backup</button></form>
      <div style="margin-top:12px;">{backup_list}</div>
    </div>
    {cost_form}{cost_out}
    <div class="card">
      <h3>Cloud Worker & Deployment Policy</h3>
      <p><span class="badge warn">Disabled</span> {_esc(cloud_policy['reason'])}</p>
      <p class="muted">Assisted Fill remains local-only on 127.0.0.1. Docker image targets port 8766 with /healthz check.</p>
    </div>
    """

    stop_html = """
    <div class="card" style="max-width:560px;">
      <h3>Pause & Emergency Stop</h3>
      <p class="muted">Immediately pauses all independent daily workflows (discovery, drafting, inbox sync, follow-ups, analytics, notifications). Auto-submit stays off.</p>
      <form method="post" action="/settings/emergency-stop">
        <button type="submit" class="danger">Emergency Stop All Workflows</button>
      </form>
    </div>
    """

    tabs = [
        ("automation", "Automation Controls"),
        ("integrations", "Integrations"),
        ("audit", "Audit History"),
        ("health", "System Health"),
        ("deploy", "Backups & Deployment"),
        ("stop", "Pause & Emergency Stop"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "automation"
    body = (
        "<h2>Settings</h2>"
        + _tab_bar("settings", tabs, active_tab)
        + _tab_panel("settings", "automation", active_tab, automation_html)
        + _tab_panel("settings", "integrations", active_tab, integrations_html)
        + _tab_panel("settings", "audit", active_tab, audit_html)
        + _tab_panel("settings", "health", active_tab, health_html)
        + _tab_panel("settings", "deploy", active_tab, deploy_html)
        + _tab_panel("settings", "stop", active_tab, stop_html)
    )
    return _layout("Settings", "settings", body, state=state, error_msg=error_msg)


@app.post("/settings/backup")
def settings_backup_route():
    from . import tier6
    from .db import make_engine

    try:
        tier6.backup_database(make_engine(config.database_url))
    except Exception as exc:
        return RedirectResponse(f"/settings?tab=deploy&err={_esc(str(exc))}", status_code=303)
    return RedirectResponse("/settings?tab=deploy", status_code=303)


@app.post("/settings/emergency-stop")
def settings_emergency_stop():
    from .db import make_engine
    engine = make_engine(config.database_url)
    paused = ("fetch", "scoring", "tailoring", "application_preparation", "linkedin_drafts",
              "email_drafts", "inbox_processing", "followups", "analytics", "notifications")
    for wf in paused:
        tier5.set_automation(wf, False, engine)
    tier5._audit(engine, "emergency_stop_triggered", "automation", None, details={"paused_workflows": list(paused)})
    return RedirectResponse("/settings?tab=stop", status_code=303)


@app.post("/settings/update")
def update_settings(
    daily_cap_default: int = Form(10),
    daily_cap_linkedin: int = Form(5),
    auto_mode: str | None = Form(None),
):
    pairs = [
        ("assisted_fill.daily_cap_default", json.dumps(daily_cap_default)),
        ("assisted_fill.daily_cap_linkedin", json.dumps(daily_cap_linkedin)),
        ("auto_mode.enabled", json.dumps(bool(auto_mode))),
    ]
    conn = _get_conn()
    try:
        for k, v in pairs:
            existing = conn.execute("SELECT id FROM settings WHERE key = ?", (k,)).fetchone()
            if existing:
                conn.execute("UPDATE settings SET value_json = ? WHERE id = ?", (v, existing["id"]))
            else:
                conn.execute("INSERT INTO settings (key, value_json, scope) VALUES (?, ?, 'global')", (k, v))
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/settings", status_code=303)


@app.post("/settings/automation")
def update_automation(workflow: str = Form(...), enabled: str = Form(...)):
    try: tier5.set_automation(workflow, enabled == "1")
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    return RedirectResponse("/settings", status_code=303)


@app.post("/settings/quiet-hours")
def update_quiet_hours(enabled: str | None = Form(None), start: str = Form("22:00"), end: str = Form("07:00"), timezone_name: str = Form("Asia/Kolkata")):
    prefs = {"quiet_hours": {"start": start, "end": end, "timezone": timezone_name} if enabled else None}
    try: tier5.set_notification_preferences(prefs)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    return RedirectResponse("/settings", status_code=303)


@app.get("/export/applications.csv")
def export_applications_csv():
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT a.id, j.title, a.status, a.submission_mode, a.applied_at, a.external_reference "
            "FROM applications a LEFT JOIN jobs j ON a.job_id = j.id ORDER BY a.id DESC"
        ).fetchall()
    finally:
        conn.close()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "job_title", "status", "submission_mode", "applied_at", "external_reference"])
    for r in rows:
        writer.writerow([r["id"], r["title"], r["status"], r["submission_mode"], r["applied_at"], r["external_reference"]])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=applications.csv"},
    )


@app.get("/export/jobs.csv")
def export_jobs_csv():
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT id, title, canonical_url, remote_mode, status, posted_at FROM jobs ORDER BY id DESC").fetchall()
    finally:
        conn.close()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "title", "canonical_url", "remote_mode", "status", "posted_at"])
    for r in rows:
        writer.writerow([r["id"], r["title"], r["canonical_url"], r["remote_mode"], r["status"], r["posted_at"]])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=jobs.csv"},
    )


@app.get("/export/{dataset}.{fmt}")
def export_tier5(dataset: str, fmt: str):
    try:
        headers, rows = tier5.export_dataset(dataset)
        if fmt == "csv":
            content, mime, suffix = tier5.csv_text(headers, rows), "text/csv; charset=utf-8", "csv"
        elif fmt == "xlsx":
            content, mime, suffix = tier5.xlsx_bytes(dataset, headers, rows), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
        elif fmt == "pdf":
            content, mime, suffix = tier5.pdf_bytes(dataset.title(), headers, rows), "application/pdf", "pdf"
        else:
            raise HTTPException(404, "unsupported export format")
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    tier5._audit(tier5.make_engine(), "data_export_created", dataset, None, details={"format": fmt, "row_count": len(rows)})
    return StreamingResponse(iter([content.encode("utf-8") if isinstance(content, str) else content]), media_type=mime,
        headers={"Content-Disposition": f"attachment; filename={dataset}.{suffix}"})


@app.get("/analytics", response_class=HTMLResponse)
def page_analytics(tab: str = "funnel", state: str = "ready"):
    error_msg = None
    report: dict[str, Any] = {
        "jobs_discovered": 0,
        "applications": 0,
        "application_rate": None,
        "rate_status": "suppressed_below_min_sample",
        "minimum_sample": 5,
        "definitions": {"denominator": "stored jobs"},
        "source_breakdown": [],
    }
    task_runs = []
    try:
        report = tier5.analytics_report()
        conn = _get_conn()
        try:
            task_runs = conn.execute(
                "SELECT id, task_type, status, started_at, finished_at, error_code FROM task_runs ORDER BY id DESC LIMIT 30"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    details = "".join(
        f"<tr><td>{_esc(x['source_id'] or 'unknown')}</td><td>{x['jobs_discovered']}</td><td>{x['applications']}</td><td>{_esc(x['rate_status'])}</td></tr>"
        for x in report["source_breakdown"]
    )
    funnel_html = (
        f"<div class='card'>"
        f"<p>Stored jobs: <strong>{report['jobs_discovered']}</strong> · Applications: <strong>{report['applications']}</strong> · "
        f"Rate: <strong>{_esc(report['application_rate'] if report['application_rate'] is not None else report['rate_status'])}</strong></p>"
        f"<p class='muted'>Denominator: {_esc(report['definitions']['denominator'])}. Conversion is applications per stored job, not hiring success. Minimum sample: {report['minimum_sample']}.</p>"
        f"</div>"
        + (
            f"<div class='card'><table><tr><th>Source ID</th><th>Jobs</th><th>Applications</th><th>Rate state</th></tr>{details}</table></div>"
            if details
            else '<div class="empty">No source analytics data recorded yet.</div>'
        )
    )

    exports_html = """
    <div class="card">
      <h3>Exports (CSV, Excel XLSX, One-Page PDF)</h3>
      <div style="display:flex; gap:12px; flex-wrap:wrap;">
        <a href="/export/applications.csv">Applications CSV</a>
        <a href="/export/jobs.csv">Jobs CSV</a>
        <a href="/export/applications.xlsx">Applications Excel (.xlsx)</a>
        <a href="/export/jobs.xlsx">Jobs Excel (.xlsx)</a>
        <a href="/export/applications.pdf">Applications PDF</a>
        <a href="/export/jobs.pdf">Jobs PDF</a>
      </div>
    </div>
    """

    if task_runs:
        t_rows = "".join(
            f"<tr><td>{_esc(t['task_type'])}</td><td><span class='badge'>{_esc(t['status'])}</span></td>"
            f"<td>{_esc(t['started_at'] or '-')}</td><td>{_esc(t['error_code'] or '-')}</td></tr>"
            for t in task_runs
        )
        usage_html = f"<div class='card'><h3>Local Model & Task Runs ($0 / Local)</h3><p class='muted'>Model: {_esc(config.ollama_model)} @ {_esc(config.ollama_base_url)} (Cost: $0)</p><table><tr><th>Task</th><th>Status</th><th>Started</th><th>Error</th></tr>{t_rows}</table></div>"
    else:
        usage_html = f"<div class='card'><p class='muted'>Model: {_esc(config.ollama_model)} @ {_esc(config.ollama_base_url)} (Cost: $0)</p></div><div class='empty'>No model or pipeline task runs recorded yet.</div>"

    tabs = [
        ("funnel", "Funnel & Rates"),
        ("exports", "Exports"),
        ("usage", "Model Usage & Cost"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "funnel"
    body = (
        "<h2>Analytics & Reports</h2>"
        + _tab_bar("analytics", tabs, active_tab)
        + _tab_panel("analytics", "funnel", active_tab, funnel_html)
        + _tab_panel("analytics", "exports", active_tab, exports_html)
        + _tab_panel("analytics", "usage", active_tab, usage_html)
    )
    return _layout("Analytics", "analytics", body, state=state, error_msg=error_msg)


@app.get("/calendar", response_class=HTMLResponse)
def page_calendar(tab: str = "calendar", state: str = "ready"):
    error_msg = None
    events = []
    summary = []
    try:
        events = tier5.calendar_events()
        summary = tier5.notification_summary()
    except Exception as exc:
        error_msg = str(exc)

    rows = "".join(
        f"<tr><td>{_esc(x['starts_at'])}</td><td>{_esc(x['ends_at'])}</td><td>{_esc(x['timezone'])}</td><td>{_esc(x['title'])}</td><td>{_esc(x['kind'])}</td></tr>"
        for x in events
    )
    cal_html = (
        "<p><a href='/calendar.ics'>Download ICS</a></p>"
        "<form method='post' action='/calendar/add' class='card' style='display:flex; gap:8px; flex-wrap:wrap; align-items:center;'>"
        "<label>Title <input name='title' required></label> "
        "<label>Start (ISO with offset) <input name='starts_at' placeholder='2026-12-03T10:00:00+05:30' required></label> "
        "<label>End <input name='ends_at' placeholder='2026-12-03T11:00:00+05:30' required></label> "
        "<label>Timezone <input name='timezone_name' value='Asia/Kolkata' required></label>"
        "<button>Add event</button></form>"
        + (
            f"<div class='card'><table><tr><th>Start</th><th>End</th><th>Zone</th><th>Title</th><th>Type</th></tr>{rows}</table></div>"
            if rows
            else '<div class="empty">No calendar events yet.</div>'
        )
    )

    n_rows = "".join(
        f"<tr><td>{_esc(x['kind'])}</td><td><span class='badge'>{_esc(x['status'])}</span></td><td>{x['count']}</td></tr>"
        for x in summary
    )
    notif_html = (
        "<p class='muted'>Local Notifications remain in the app. No email or browser push is sent.</p>"
        + (
            f"<div class='card'><table><tr><th>Type</th><th>Status</th><th>Count</th></tr>{n_rows}</table></div>"
            if n_rows
            else '<div class="empty">No notifications recorded.</div>'
        )
    )

    tabs = [
        ("calendar", "Local Calendar"),
        ("notifications", "Notifications"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "calendar"
    body = (
        "<h2>Local Calendar & Notifications</h2>"
        + _tab_bar("calendar", tabs, active_tab)
        + _tab_panel("calendar", "calendar", active_tab, cal_html)
        + _tab_panel("calendar", "notifications", active_tab, notif_html)
    )
    return _layout("Calendar", "calendar", body, state=state, error_msg=error_msg)


@app.post("/calendar/add")
def calendar_add(title: str = Form(...), starts_at: str = Form(...), ends_at: str = Form(...), timezone_name: str = Form(...)):
    try: result = tier5.add_calendar_event(title, starts_at, ends_at, timezone_name)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    if result["conflicts"]:
        conflicts = ", ".join(str(x["id"]) for x in result["conflicts"])
        return HTMLResponse(f"Event saved as #{result['id']}; overlapping events: {_esc(conflicts)}. Review the calendar.", status_code=200)
    return RedirectResponse("/calendar", status_code=303)


@app.get("/calendar.ics")
def calendar_ics():
    data = tier5.calendar_ics_export()
    return StreamingResponse(iter([data.encode("utf-8")]), media_type="text/calendar; charset=utf-8", headers={"Content-Disposition": "attachment; filename=calendar.ics"})


@app.get("/notifications", response_class=HTMLResponse)
def page_notifications():
    summary = tier5.notification_summary()
    rows = "".join(f"<tr><td>{_esc(x['kind'])}</td><td>{_esc(x['status'])}</td><td>{x['count']}</td></tr>" for x in summary)
    body = f"<h2>Local Notifications</h2><p>Notifications remain in the app. No email or browser push is sent.</p><table class='card'><tr><th>Type</th><th>Status</th><th>Count</th></tr>{rows or '<tr><td colspan=3>No notifications recorded.</td></tr>'}</table>"
    return _layout("Notifications", "notifications", body)


@app.get("/cvs", response_class=HTMLResponse)
def page_cvs():
    from . import custom_cv
    from .db import make_engine, metadata
    engine = make_engine(config.database_url)
    families, cvs = metadata.tables["role_families"], metadata.tables["cvs"]
    with engine.connect() as conn:
        family_rows = conn.execute(select(families).order_by(families.c.name)).mappings().all()
        cv_rows = conn.execute(select(cvs.c.id, cvs.c.label, cvs.c.role_family, cvs.c.job_id, cvs.c.version, cvs.c.match_score, cvs.c.approval_status, cvs.c.generated_at).order_by(cvs.c.id.desc()).limit(100)).mappings().all()
    family_html = "".join(
        "<li>" + _esc(row["name"]) + " — " + ("enabled" if row["enabled"] else "disabled")
        + (f" · approved base CV #{int(row['base_cv_id'])}" if row["base_cv_id"] else " · no approved base CV")
        + (f" <form style='display:inline' method='post' action='/cvs/families/{int(row['id'])}/remove'><button>Remove</button></form>" if row["enabled"] else "")
        + "</li>" for row in family_rows
    ) or "<li>No role families configured yet.</li>"
    cv_html = "".join(
        f"<li><a href='/cvs/{int(row['id'])}'>{_esc(row['label'])} v{int(row['version'] or 1)}</a> · {_esc(row['approval_status'])} · family {_esc(row['role_family'])} · job {_esc(row['job_id'] or 'base')} · score {_esc(row['match_score'] if row['match_score'] is not None else 'n/a')}</li>"
        for row in cv_rows
    ) or "<li>No CV drafts yet.</li>"
    fact_rows = custom_cv.list_facts(engine)
    fact_html = "".join(
        f"<li><b>#{int(f['id'])}</b> [{_esc(f['fact_status'])}; {_esc(f['verification_state'])}] {_esc(f['category'])}: {_esc(f.get('source_text') or f['statement'])}"
        + f"<form style='display:inline' method='post' action='/cvs/facts/{int(f['id'])}/status'><select name='status'><option>unverified</option><option>verified</option><option>self-reported</option></select><button>Set status</button></form></li>"
        for f in fact_rows
    ) or "<li>No resume/profile facts are available.</li>"
    body = ("<h2>Custom CVs</h2><p>Only confirmed verified or self-reported facts are eligible. Base CVs and job CVs require explicit approval before export/use.</p>"
            + "<div class='card'><h3>Fact bank</h3><ul>" + fact_html + "</ul><form method='post' action='/cvs/bootstrap'><button>Import confirmed facts and add default role families</button></form></div>"
            + "<div class='card'><h3>Role families</h3><ul>" + family_html + "</ul>"
            + "<form method='post' action='/cvs/families/add'><input name='name' placeholder='New role family' required><input name='description' placeholder='Focus'><button>Add</button></form></div>"
            + "<div class='card'><h3>Generate</h3><form method='post' action='/cvs/bases/generate'><button>Generate pending base CVs</button></form>"
            + "<form method='post' action='/cvs/jobs/generate-eligible'><label>Threshold <input type='number' name='threshold' min='0' max='100' value='65'></label> <button>Generate for eligible open jobs</button></form>"
            + "<form method='post' action='/cvs/jobs/generate'><input type='number' name='job_id' min='1' placeholder='Job ID' required> <label>Threshold <input type='number' name='threshold' min='0' max='100' value='65'></label> <button>Generate job CV</button></form></div>"
            + "<div class='card'><h3>CV versions</h3><ul>" + cv_html + "</ul></div>")
    return _layout("Custom CVs", "cvs", body)


@app.get("/cvs/{cv_id}", response_class=HTMLResponse)
def page_cv_detail(cv_id: int):
    from . import custom_cv
    from .db import make_engine, metadata
    from .ats.profile import load_verified_profile
    from pypdf import PdfReader
    engine = make_engine(config.database_url); cv_table = metadata.tables["cvs"]
    with engine.connect() as conn:
        row = conn.execute(select(cv_table).where(cv_table.c.id == cv_id)).mappings().first()
    if not row:
        return HTMLResponse("CV not found", status_code=404)
    content = row["structured_content_json"] or {}
    master = ""
    profile = load_verified_profile(config.database_url)
    if profile.resume_path and profile.resume_path.exists():
        master = "\n".join(page.extract_text() or "" for page in PdfReader(profile.resume_path).pages)
    cv_lines = []
    for kind, text in custom_cv._render_lines(content):
        if kind == "heading": cv_lines.append(text)
        elif kind != "space": cv_lines.append(text)
    old_lines = [line.strip() for line in master.splitlines() if line.strip()]
    new_lines = [line.strip() for line in cv_lines if line.strip()]
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    left, right = [], []
    for op, a0, a1, b0, b1 in matcher.get_opcodes():
        if op == "equal":
            left.extend(_esc(x) for x in old_lines[a0:a1]); right.extend(_esc(x) for x in new_lines[b0:b1])
        elif op in {"delete", "replace"}:
            left.extend("<del>" + _esc(x) + "</del>" for x in old_lines[a0:a1])
        elif op == "insert":
            left.extend("" for _ in range(b1 - b0))
        if op in {"insert", "replace"}:
            right.extend("<ins>" + _esc(x) + "</ins>" for x in new_lines[b0:b1])
        elif op == "delete":
            right.extend("" for _ in range(a1 - a0))
    report = custom_cv.verify_cv_content(content, custom_cv.allowed_facts(engine))
    exports = content.get("_exports", {})
    docs = metadata.tables["documents"]
    with engine.connect() as conn:
        export_rows = conn.execute(select(docs.c.id, docs.c.filename).where(docs.c.id.in_([exports.get("docx_document_id", -1), exports.get("pdf_document_id", -1)]))).all()
    links = " · ".join(f"<a href='/cvs/{cv_id}/download/{int(d.id)}'>{_esc(d.filename)}</a>" for d in export_rows) if row["approval_status"] == "approved" else ""
    can_approve = row["approval_status"] != "approved" and report["passed"]
    errors = "<ul>" + "".join("<li>" + _esc(e) + "</li>" for e in report["errors"]) + "</ul>" if report["errors"] else "<p>Fact verification passed.</p>"
    gaps = content.get("gaps", [])
    gap_html = "<div class='card'><h3>Job skill gaps</h3><ul>" + "".join("<li>" + _esc(gap) + "</li>" for gap in gaps) + "</ul></div>" if gaps else ""
    style = "<style>.compare{display:grid;grid-template-columns:1fr 1fr;gap:16px}.compare pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#1e293b;padding:14px;border-radius:8px}del{background:#7f1d1d;color:#fff}ins{background:#14532d;color:#fff}.editor{width:100%;min-height:260px}</style>"
    forms = f"<form method='post' action='/cvs/{cv_id}/edit'><textarea class='editor' name='content_json'>{_esc(json.dumps(content,ensure_ascii=False,indent=2))}</textarea><button>Save edits and re-verify</button></form>"
    forms += f"<form method='post' action='/cvs/{cv_id}/approve'><button {'disabled' if not can_approve else ''}>Approve CV and export DOCX/PDF</button></form>" if row["approval_status"] != "approved" else ""
    body = (style + f"<h2>{_esc(row['label'])} v{_esc(row['version'])}</h2><p>Status: {_esc(row['approval_status'])}; score: {_esc(row['match_score'] if row['match_score'] is not None else 'base CV')}</p>"
            + errors + gap_html + "<div class='compare'><section><h3>Master resume (removed/changed in red)</h3><pre>" + "\n".join(left) + "</pre></section><section><h3>Custom CV (added/changed in green)</h3><pre>" + "\n".join(right) + "</pre></section></div>"
            + "<div class='card'><h3>Edit structured CV JSON</h3>" + forms + "</div><p>" + links + "</p>")
    return _layout("CV review", "cvs", body)


@app.post("/cvs/bases/generate")
def generate_cv_bases():
    from . import custom_cv
    from .db import make_engine, metadata
    engine = make_engine(config.database_url); custom_cv.seed_role_families(engine); custom_cv.sync_profile_facts(engine)
    table = metadata.tables["role_families"]
    with engine.connect() as conn:
        families = conn.execute(select(table.c.id).where(table.c.enabled.is_(True))).scalars().all()
    for family_id in families:
        custom_cv.generate_base_cv(family_id, engine)
    return RedirectResponse("/cvs", status_code=303)


@app.post("/cvs/bootstrap")
def bootstrap_custom_cv():
    from . import custom_cv
    from .db import make_engine
    engine = make_engine(config.database_url)
    custom_cv.seed_role_families(engine)
    custom_cv.sync_profile_facts(engine)
    return RedirectResponse("/cvs", status_code=303)


@app.post("/cvs/jobs/generate")
def generate_job_cv(job_id: int = Form(...), threshold: int = Form(65)):
    from . import custom_cv
    from .db import make_engine
    custom_cv.generate_job_cv(job_id, threshold=max(0, min(threshold, 100)), engine=make_engine(config.database_url))
    return RedirectResponse("/cvs", status_code=303)


@app.post("/cvs/jobs/generate-eligible")
def generate_eligible_cvs(threshold: int = Form(65)):
    from . import custom_cv
    from .db import make_engine
    custom_cv.generate_eligible_job_cvs(threshold=max(0, min(threshold, 100)), engine=make_engine(config.database_url))
    return RedirectResponse("/cvs", status_code=303)


@app.post("/cvs/families/add")
def add_cv_family(name: str = Form(...), description: str = Form("")):
    from . import custom_cv
    from .db import make_engine
    custom_cv.add_role_family(name, description, make_engine(config.database_url))
    return RedirectResponse("/cvs", status_code=303)


@app.post("/cvs/facts/{fact_id}/status")
def set_cv_fact_status(fact_id: int, status: str = Form(...)):
    from . import custom_cv
    from .db import make_engine
    try:
        custom_cv.set_fact_status(fact_id, status, make_engine(config.database_url))
    except custom_cv.CVPolicyError as exc:
        return HTMLResponse(_esc(str(exc)), status_code=400)
    return RedirectResponse("/cvs", status_code=303)


@app.post("/cvs/families/{family_id}/remove")
def remove_cv_family(family_id: int):
    from . import custom_cv
    from .db import make_engine
    if not custom_cv.remove_role_family(family_id, make_engine(config.database_url)):
        return HTMLResponse("Role family not found", status_code=404)
    return RedirectResponse("/cvs", status_code=303)


@app.post("/cvs/{cv_id}/edit")
def edit_cv_route(cv_id: int, content_json: str = Form(...)):
    from . import custom_cv
    from .db import make_engine
    try:
        custom_cv.edit_cv(cv_id, json.loads(content_json), make_engine(config.database_url))
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        return HTMLResponse(_esc(str(exc)), status_code=400)
    return RedirectResponse(f"/cvs/{cv_id}", status_code=303)


@app.post("/cvs/{cv_id}/approve")
def approve_cv_route(cv_id: int):
    from . import custom_cv
    from .db import make_engine
    try:
        custom_cv.approve_cv(cv_id, make_engine(config.database_url))
    except custom_cv.CVPolicyError as exc:
        return HTMLResponse(_esc(str(exc)), status_code=409)
    return RedirectResponse(f"/cvs/{cv_id}", status_code=303)


@app.get("/cvs/{cv_id}/download/{document_id}")
def download_cv(cv_id: int, document_id: int):
    from .db import make_engine, metadata
    engine = make_engine(config.database_url); cvs, docs = metadata.tables["cvs"], metadata.tables["documents"]
    with engine.connect() as conn:
        cv = conn.execute(select(cvs.c.approval_status).where(cvs.c.id == cv_id)).first()
        doc = conn.execute(select(docs.c.filename, docs.c.storage_path).where(docs.c.id == document_id, docs.c.kind.in_(("custom_cv_docx", "custom_cv_pdf")))).first()
    if not cv or cv.approval_status != "approved" or not doc:
        return HTMLResponse("CV export not found or not approved", status_code=404)
    path = Path(doc.storage_path)
    if not path.is_absolute(): path = ROOT / path
    if not path.exists(): return HTMLResponse("CV export file missing", status_code=404)
    return FileResponse(path, filename=doc.filename)


@app.get("/inbox", response_class=HTMLResponse)
def page_inbox(tab: str = "gmail", state: str = "ready"):
    from . import tier2
    from .db import make_engine

    error_msg = None
    inbox_rows = []
    cold_rows = []
    reply_rows = []
    followups = []
    dnc_rows = []
    try:
        conn = _get_conn()
        try:
            inbox_rows = conn.execute(
                "SELECT id, sender, subject, received_at, classification, classification_confidence FROM email_inbox ORDER BY id DESC LIMIT 50"
            ).fetchall()
            cold_rows = conn.execute(
                "SELECT id, recipient_email, recipient_name, subject, status, sent_at, last_error FROM email_outbox WHERE message_kind = 'cold_email' ORDER BY id DESC LIMIT 50"
            ).fetchall()
            reply_rows = conn.execute(
                "SELECT id, recipient_email, recipient_name, subject, body, status, sent_at FROM email_outbox WHERE message_kind IN ('reply', 'reply_draft') ORDER BY id DESC LIMIT 50"
            ).fetchall()
            dnc_rows = conn.execute(
                "SELECT id, email, reason, evidence, created_at FROM do_not_contact ORDER BY id DESC LIMIT 100"
            ).fetchall()
        finally:
            conn.close()
        followups = tier2.list_followup_reminders(engine=make_engine(config.database_url))
    except Exception as exc:
        error_msg = str(exc)

    # Tab 1: Gmail Inbox
    if inbox_rows:
        g_rows = "".join(
            f"<tr><td>{_esc(r['sender'])}</td><td>{_esc(r['subject'])}</td><td>{_esc(r['received_at'] or '-')}</td>"
            f"<td><span class='badge'>{_esc(r['classification'] or 'unclassified')}</span></td></tr>"
            for r in inbox_rows
        )
        gmail_html = f"<div class='card'><table><tr><th>Sender</th><th>Subject</th><th>Received</th><th>Classification</th></tr>{g_rows}</table></div>"
    else:
        gmail_html = '<div class="empty">No synced Gmail messages in the database yet.</div>'

    # Tab 2: Cold Emails
    if cold_rows:
        c_rows = "".join(
            f"<tr><td>{_esc(r['recipient_name'] or r['recipient_email'])}</td><td>{_esc(r['subject'])}</td>"
            f"<td><span class='badge'>{_esc(r['status'])}</span></td><td>{_esc(r['sent_at'] or '-')}</td><td>{_esc(r['last_error'] or '-')}</td></tr>"
            for r in cold_rows
        )
        cold_html = f"<div class='card'><table><tr><th>Recipient</th><th>Subject</th><th>Status</th><th>Sent</th><th>Error</th></tr>{c_rows}</table></div>"
    else:
        cold_html = '<div class="empty">No cold email drafts or sends recorded yet.</div>'

    # Tab 3: Follow-ups
    if followups:
        f_cards = "".join(
            "<article class='card'><h3>" + _esc(row["subject_type"]) + " #" + _esc(row["subject_id"])
            + "</h3><p>Due: " + _esc(row["scheduled_at"]) + " · " + _esc((row.get("payload_json") or {}).get("note") or "Check in")
            + "</p><form method='post' action='/followups/" + str(int(row["id"])) + "/review'>"
            + "<button name='decision' value='complete'>Complete</button> <button class='danger' name='decision' value='cancel'>Cancel</button></form></article>"
            for row in followups
        )
        followup_html = f_cards
    else:
        followup_html = '<div class="empty">No pending follow-up reminders.</div>'

    # Tab 4: Reply Drafts
    if reply_rows:
        r_rows = "".join(
            f"<tr><td>{_esc(r['recipient_email'])}</td><td>{_esc(r['subject'])}</td><td><span class='badge'>{_esc(r['status'])}</span></td><td>{_esc((r['body'] or '')[:120])}</td></tr>"
            for r in reply_rows
        )
        reply_html = f"<div class='card'><table><tr><th>Recipient</th><th>Subject</th><th>Status</th><th>Preview</th></tr>{r_rows}</table></div>"
    else:
        reply_html = '<div class="empty">No reply drafts waiting in outbox.</div>'

    # Tab 5: Do-Not-Contact List
    dnc_form = """
    <form method="post" action="/inbox/dnc/add" class="card" style="display:flex; gap:10px; flex-wrap:wrap; align-items:center;">
      <input type="email" name="email" placeholder="Email to suppress" required>
      <input type="text" name="reason" placeholder="Reason (e.g. opt-out, bounce)" required>
      <button type="submit" class="danger">Add to Do-Not-Contact</button>
    </form>
    """
    if dnc_rows:
        d_rows = "".join(
            f"<tr><td>{_esc(d['email'])}</td><td>{_esc(d['reason'] or '-')}</td><td>{_esc(d['created_at'] or '-')}</td></tr>"
            for d in dnc_rows
        )
        dnc_html = dnc_form + f"<div class='card'><table><tr><th>Email</th><th>Reason</th><th>Added</th></tr>{d_rows}</table></div>"
    else:
        dnc_html = dnc_form + '<div class="empty">Do-not-contact list is empty.</div>'

    tabs = [
        ("gmail", "Gmail"),
        ("cold", "Cold Emails"),
        ("followups", "Follow-ups"),
        ("replies", "Reply Drafts"),
        ("dnc", "Do-Not-Contact List"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "gmail"
    body = (
        "<h2>Inbox</h2>"
        + _tab_bar("inbox", tabs, active_tab)
        + _tab_panel("inbox", "gmail", active_tab, gmail_html)
        + _tab_panel("inbox", "cold", active_tab, cold_html)
        + _tab_panel("inbox", "followups", active_tab, followup_html)
        + _tab_panel("inbox", "replies", active_tab, reply_html)
        + _tab_panel("inbox", "dnc", active_tab, dnc_html)
    )
    return _layout("Inbox", "inbox", body, state=state, error_msg=error_msg)


@app.post("/inbox/dnc/add")
def add_dnc_route(email: str = Form(...), reason: str = Form("manual_opt_out")):
    conn = _get_conn()
    try:
        conn.execute(
            "INSERT INTO do_not_contact (email, reason, evidence) VALUES (?, ?, 'dashboard')",
            (email.strip().lower(), reason.strip()),
        )
        conn.commit()
    finally:
        conn.close()
    return RedirectResponse("/inbox?tab=dnc", status_code=303)


@app.get("/networking", response_class=HTMLResponse)
def page_networking(tab: str = "drafts", state: str = "ready"):
    from . import tier2
    from .db import make_engine

    error_msg = None
    rows = []
    contacts = []
    interactions = []
    try:
        engine = make_engine(config.database_url)
        rows = tier2.networking_drafts(engine=engine, status=None)
        contacts = tier2.list_contacts(engine=engine)
        conn = _get_conn()
        try:
            interactions = conn.execute(
                "SELECT i.id, i.channel, i.direction, i.summary, i.occurred_at, c.name AS contact_name "
                "FROM interactions i LEFT JOIN contacts c ON i.contact_id = c.id ORDER BY i.id DESC LIMIT 50"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    cards = []
    for row in rows:
        payload = row.get("payload_json") or {}
        decision = ""
        if row["status"] == "pending approval":
            decision = (
                f"<form method='post' action='/networking/{int(row['id'])}/review'>"
                "<button name='decision' value='approve'>Approve for copying</button> "
                "<button class='danger' name='decision' value='reject'>Reject</button></form>"
            )
        cards.append(
            "<article class='card'><h3>" + _esc(payload.get("subject") or payload.get("recipient_name") or "Networking draft")
            + "</h3><p>Status: " + _esc(row["status"]) + " · " + _esc(row["channel"])
            + "</p><p>Source: <a rel='noreferrer' href='" + _esc(payload.get("source_url") or "") + "'>"
            + _esc(payload.get("source_url") or "") + "</a></p><pre style='white-space:pre-wrap'>" + _esc(payload.get("body") or "")
            + "</pre>" + decision + "</article>"
        )
    drafts_html = (
        "<p class='muted'>These drafts stay local. Approval only marks one ready for you to copy; this dashboard cannot send it.</p>"
        + ("".join(cards) or "<div class='empty'>No networking drafts.</div>")
    )

    if contacts:
        c_rows = "".join(
            f"<tr><td>{_esc(c.get('name') or '-')}</td><td>{_esc(c.get('role') or '-')}</td>"
            f"<td>{_esc(c.get('public_email') or '-')}</td><td><span class='badge'>{_esc(c.get('verification_status') or 'pending')}</span></td></tr>"
            for c in contacts
        )
        contacts_html = f"<div class='card'><h3>Contacts</h3><table><tr><th>Name</th><th>Role</th><th>Email</th><th>Status</th></tr>{c_rows}</table></div>"
    else:
        contacts_html = '<div class="empty">No contacts recorded in the database yet.</div>'

    if interactions:
        i_rows = "".join(
            f"<tr><td>{_esc(i['contact_name'] or '-')}</td><td>{_esc(i['channel'])}</td><td>{_esc(i['direction'])}</td>"
            f"<td>{_esc(i['summary'])}</td><td>{_esc(i['occurred_at'] or '-')}</td></tr>"
            for i in interactions
        )
        history_html = contacts_html + f"<div class='card'><h3>Interaction History</h3><table><tr><th>Contact</th><th>Channel</th><th>Direction</th><th>Summary</th><th>Date</th></tr>{i_rows}</table></div>"
    else:
        history_html = contacts_html + '<div class="empty">No contact interactions recorded yet.</div>'

    tabs = [("drafts", "Referral & Outreach Drafts"), ("history", "Contact History")]
    active_tab = tab if tab in {k for k, _ in tabs} else "drafts"
    body = (
        "<h2>Networking</h2>"
        + _tab_bar("networking", tabs, active_tab)
        + _tab_panel("networking", "drafts", active_tab, drafts_html)
        + _tab_panel("networking", "history", active_tab, history_html)
    )
    return _layout("Networking", "networking", body, state=state, error_msg=error_msg)


@app.post("/networking/{draft_id}/review")
def review_networking_route(draft_id: int, decision: str = Form(...)):
    from . import tier2
    from .db import make_engine
    try:
        tier2.review_networking_draft(draft_id, decision, engine=make_engine(config.database_url))
    except tier2.Tier2PolicyError as exc:
        return HTMLResponse(_esc(str(exc)), status_code=409)
    return RedirectResponse("/networking", status_code=303)


@app.get("/followups", response_class=HTMLResponse)
def page_followups():
    from . import tier2
    from .db import make_engine
    rows = tier2.list_followup_reminders(engine=make_engine(config.database_url))
    cards = []
    for row in rows:
        payload = row.get("payload_json") or {}
        cards.append("<article class='card'><h3>" + _esc(row["subject_type"]) + " #" + _esc(row["subject_id"])
                     + "</h3><p>Due: " + _esc(row["scheduled_at"]) + " · " + _esc(payload.get("note") or "Check in")
                     + "</p><form method='post' action='/followups/" + str(int(row["id"])) + "/review'>"
                     + "<button name='decision' value='complete'>Complete</button> <button class='danger' name='decision' value='cancel'>Cancel</button></form></article>")
    form = ("<form method='post' action='/followups/schedule' class='card'>"
            "<select name='entity_type'><option>application</option><option>contact</option><option>proposal</option><option>interview</option><option>offer</option></select>"
            "<input type='number' name='entity_id' min='1' placeholder='Record ID' required>"
            "<input type='number' name='after_days' min='0' max='365' value='5'><input name='note' value='Check in'><button>Schedule local reminder</button></form>")
    body = "<h2>Follow-up reminders</h2><p>Local reminders only. No message is drafted or sent.</p>" + form + ("".join(cards) or "<div class='empty'>No pending reminders.</div>")
    return _layout("Follow-up reminders", "followups", body)


@app.post("/followups/schedule")
def schedule_followup_route(entity_type: str = Form(...), entity_id: int = Form(...), after_days: int = Form(5), note: str = Form("Check in")):
    from . import tier2
    from .db import make_engine
    try:
        tier2.schedule_followup(entity_type, entity_id, after_days=after_days, note=note, engine=make_engine(config.database_url))
    except tier2.Tier2PolicyError as exc:
        return HTMLResponse(_esc(str(exc)), status_code=400)
    return RedirectResponse("/followups", status_code=303)


@app.post("/followups/{reminder_id}/review")
def review_followup_route(reminder_id: int, decision: str = Form(...)):
    from . import tier2
    from .db import make_engine
    try:
        tier2.review_followup_reminder(reminder_id, decision, engine=make_engine(config.database_url))
    except tier2.Tier2PolicyError as exc:
        return HTMLResponse(_esc(str(exc)), status_code=409)
    return RedirectResponse("/followups", status_code=303)



@app.get("/freelance", response_class=HTMLResponse)
def page_freelance(tab: str = "projects", state: str = "ready", err: str = ""):
    error_msg = err or None
    projects = []
    proposals = []
    try:
        conn = _get_conn()
        try:
            projects = conn.execute(
                "SELECT id, title, url, status, budget_min, budget_max, currency, suitability_score, details_json "
                "FROM freelance_projects ORDER BY id DESC LIMIT 100"
            ).fetchall()
            proposals = conn.execute(
                "SELECT pr.id, pr.freelance_project_id, pr.status, pr.submitted_at, pr.milestone_json, "
                "pr.revenue_minor, pr.fees_minor, pr.currency, fp.title AS project_title "
                "FROM proposals pr LEFT JOIN freelance_projects fp ON pr.freelance_project_id = fp.id "
                "ORDER BY pr.id DESC LIMIT 100"
            ).fetchall()
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    import_form = """
    <form method="post" action="/freelance/import" class="card" style="display:grid; gap:8px; max-width:700px;">
      <strong>Import Freelance Listing (Manual Only)</strong>
      <input type="text" name="title" placeholder="Project title" required>
      <input type="url" name="url" placeholder="https://..." required>
      <input type="text" name="required_skills" placeholder="Required skills (comma-separated)" required>
      <input type="text" name="terms_evidence" placeholder="Terms / access evidence" required>
      <textarea name="details" rows="2" placeholder="Exact listing text..." required></textarea>
      <button type="submit">Import Project</button>
    </form>
    """
    if projects:
        p_rows = "".join(
            f"<tr><td>{_esc(p['title'])}</td><td><span class='badge'>{_esc(p['status'] or 'new')}</span></td>"
            f"<td>{_esc(p['suitability_score'] if p['suitability_score'] is not None else '-')}</td>"
            f"<td>{_esc(p['budget_min'] or '?')} - {_esc(p['budget_max'] or '?')} {_esc(p['currency'] or '')}</td>"
            f"<td><a href='{_esc(p['url'])}' target='_blank'>Open</a></td>"
            f"<td style='display:flex; gap:6px;'>"
            f"<form method='post' action='/freelance/{p['id']}/assess'><button type='submit' class='secondary'>Assess</button></form>"
            f"<form method='post' action='/freelance/{p['id']}/proposal'><button type='submit'>Draft Proposal</button></form>"
            f"</td></tr>"
            for p in projects
        )
        projects_html = import_form + f"<div class='card'><table><tr><th>Project</th><th>Status</th><th>Score</th><th>Budget</th><th>URL</th><th>Actions</th></tr>{p_rows}</table></div>"
    else:
        projects_html = import_form + '<div class="empty">No freelance projects imported yet.</div>'

    if proposals:
        pr_rows = "".join(
            f"<tr><td>Proposal #{pr['id']}</td><td>{_esc(pr['project_title'] or pr['freelance_project_id'])}</td>"
            f"<td><span class='badge'>{_esc(pr['status'] or 'pending approval')}</span></td>"
            f"<td>{_esc(pr['milestone_json'] or '[]')}</td></tr>"
            for pr in proposals
        )
        proposals_html = f"<div class='card'><table><tr><th>ID</th><th>Project</th><th>Status</th><th>Milestones</th></tr>{pr_rows}</table></div>"
    else:
        proposals_html = '<div class="empty">No freelance proposals drafted yet.</div>'

    if proposals or projects:
        t_rows = "".join(
            f"<tr><td>{_esc(pr['project_title'] or pr['freelance_project_id'])}</td><td><span class='badge'>{_esc(pr['status'])}</span></td>"
            f"<td>{_esc(pr['submitted_at'] or 'Not submitted')}</td></tr>"
            for pr in proposals
        )
        tracking_html = (
            f"<div class='card'><table><tr><th>Project</th><th>Proposal Status</th><th>Submitted At</th></tr>{t_rows}</table></div>"
            if proposals
            else '<div class="empty">No proposal tracking history recorded yet.</div>'
        )
    else:
        tracking_html = '<div class="empty">No proposal tracking history recorded yet.</div>'

    total_rev = sum(int(pr["revenue_minor"] or 0) for pr in proposals)
    total_fees = sum(int(pr["fees_minor"] or 0) for pr in proposals)
    if proposals:
        rev_html = f"""
        <div class="grid">
          <div class="card"><div class="muted">Gross Revenue (minor units)</div><div class="stat-num">{total_rev}</div></div>
          <div class="card"><div class="muted">Platform Fees (minor units)</div><div class="stat-num">{total_fees}</div></div>
          <div class="card"><div class="muted">Net (minor units)</div><div class="stat-num">{total_rev - total_fees}</div></div>
        </div>
        """
    else:
        rev_html = '<div class="empty">No freelance revenue or fee records yet.</div>'

    tabs = [
        ("projects", "Projects"),
        ("proposals", "Proposals"),
        ("tracking", "Tracking"),
        ("revenue", "Revenue"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "projects"
    body = (
        "<h2>Freelance</h2>"
        + _tab_bar("freelance", tabs, active_tab)
        + _tab_panel("freelance", "projects", active_tab, projects_html)
        + _tab_panel("freelance", "proposals", active_tab, proposals_html)
        + _tab_panel("freelance", "tracking", active_tab, tracking_html)
        + _tab_panel("freelance", "revenue", active_tab, rev_html)
    )
    return _layout("Freelance", "freelance", body, state=state, error_msg=error_msg)


@app.post("/freelance/import")
def import_freelance_route(
    title: str = Form(...),
    url: str = Form(...),
    required_skills: str = Form(...),
    terms_evidence: str = Form(...),
    details: str = Form(...),
):
    from . import tier3
    from .db import make_engine

    skills = [s.strip() for s in required_skills.split(",") if s.strip()]
    try:
        tier3.import_project(title, url, details, skills, terms_evidence, engine=make_engine(config.database_url))
    except ValueError as exc:
        return RedirectResponse(f"/freelance?err={_esc(str(exc))}", status_code=303)
    return RedirectResponse("/freelance?tab=projects", status_code=303)


@app.post("/freelance/{project_id}/assess")
def assess_freelance_route(project_id: int):
    from . import tier3
    from .db import make_engine

    tier3.assess_project(project_id, engine=make_engine(config.database_url))
    return RedirectResponse("/freelance?tab=projects", status_code=303)


@app.post("/freelance/{project_id}/proposal")
def draft_freelance_proposal_route(project_id: int):
    from . import tier3
    from .db import make_engine

    try:
        tier3.create_proposal_draft(project_id, engine=make_engine(config.database_url))
    except ValueError as exc:
        return RedirectResponse(f"/freelance?tab=proposals&err={_esc(str(exc))}", status_code=303)
    return RedirectResponse("/freelance?tab=proposals", status_code=303)


@app.get("/career", response_class=HTMLResponse)
def page_career(tab: str = "gaps", state: str = "ready", github_url: str = ""):
    from . import tier3
    from .db import make_engine

    error_msg = None
    report: dict[str, Any] = {"sample_size": 0, "skills": [], "roadmap": ""}
    github_result: dict[str, Any] | None = None
    try:
        report = tier3.skill_gap_report(engine=make_engine(config.database_url))
        if github_url.strip():
            github_result = tier3.analyze_public_github(github_url.strip())
    except Exception as exc:
        error_msg = str(exc)

    skills = report.get("skills") or []
    if skills:
        s_rows = "".join(
            f"<tr><td>{_esc(s['skill'])}</td><td>{s['count']}</td><td><span class='badge {'ok' if s['status'] == 'known' else 'warn'}'>{_esc(s['status'])}</span></td></tr>"
            for s in skills
        )
        gaps_html = f"<div class='card'><p class='muted'>Sample size: {report['sample_size']} stored listings</p><table><tr><th>Skill</th><th>Demand</th><th>Status</th></tr>{s_rows}</table></div>"
    else:
        gaps_html = '<div class="empty">No skill demand or gap data available yet (sample size: 0).</div>'

    roadmap_items = [s for s in skills if s.get("status") == "gap"]
    if roadmap_items:
        r_rows = "".join(
            f"<li><strong>{_esc(s['skill'])}</strong> — requested in {s['count']} stored listing(s)</li>"
            for s in roadmap_items
        )
        roadmap_html = f"<div class='card'><h3>Learning Roadmap (From Observed Gaps)</h3><ul>{r_rows}</ul><p class='muted'>{_esc(report.get('roadmap') or '')}</p></div>"
    else:
        roadmap_html = '<div class="empty">No skill gaps identified for a roadmap yet.</div>'

    gh_form = f"""
    <form method="get" action="/career" class="card" style="display:flex; gap:10px; flex-wrap:wrap; align-items:center;">
      <input type="hidden" name="tab" value="github">
      <input type="url" name="github_url" value="{_esc(github_url)}" placeholder="https://github.com/owner/repo" style="min-width:320px;" required>
      <button type="submit">Inspect Public Repo</button>
    </form>
    """
    if github_result:
        gh_html = gh_form + (
            f"<div class='card'><h3>{_esc(github_result.get('name'))}</h3>"
            f"<p>{_esc(github_result.get('description') or 'No description')}</p>"
            f"<p>Language: {_esc(github_result.get('language') or '-')} | Stars: {_esc(github_result.get('stars'))} | License: {_esc(github_result.get('license') or '-')}</p>"
            f"<p class='muted'>{_esc(github_result.get('limitations'))}</p></div>"
        )
    else:
        gh_html = gh_form + '<div class="empty">Enter a public GitHub repository URL to inspect metadata.</div>'

    tabs = [
        ("gaps", "Skill Gaps"),
        ("roadmap", "Roadmap"),
        ("github", "GitHub & Portfolio Review"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "gaps"
    body = (
        "<h2>Career</h2>"
        + _tab_bar("career", tabs, active_tab)
        + _tab_panel("career", "gaps", active_tab, gaps_html)
        + _tab_panel("career", "roadmap", active_tab, roadmap_html)
        + _tab_panel("career", "github", active_tab, gh_html)
    )
    return _layout("Career", "career", body, state=state, error_msg=error_msg)



@app.get("/interviews", response_class=HTMLResponse)
def page_interviews(tab: str = "briefings", state: str = "ready", job_id: str = "", err: str = ""):
    from . import tier4
    from .db import make_engine

    error_msg = err or None
    interviews = []
    jobs = []
    mock_sessions = []
    brief_data: dict[str, Any] | None = None
    try:
        conn = _get_conn()
        try:
            interviews = conn.execute(
                "SELECT id, application_id, starts_at, ends_at, timezone, format, meeting_url, status "
                "FROM interviews ORDER BY starts_at ASC LIMIT 50"
            ).fetchall()
            jobs = conn.execute("SELECT id, title FROM jobs ORDER BY id DESC LIMIT 50").fetchall()
            mock_sessions = conn.execute(
                "SELECT ms.id, ms.job_id, ms.started_at, ms.mode, ms.rubric_version, ms.score_json, j.title "
                "FROM mock_sessions ms LEFT JOIN jobs j ON ms.job_id = j.id ORDER BY ms.id DESC LIMIT 50"
            ).fetchall()
        finally:
            conn.close()
        if job_id.strip().isdigit():
            brief_data = tier4.interview_brief(int(job_id.strip()), engine=make_engine(config.database_url))
    except Exception as exc:
        error_msg = str(exc)

    if interviews:
        i_rows = "".join(
            f"<tr><td>{_esc(i['starts_at'])}</td><td>{_esc(i['format'] or '-')}</td><td>{_esc(i['timezone'] or '-')}</td>"
            f"<td><span class='badge'>{_esc(i['status'] or '-')}</span></td>"
            f"<td>{f'<a href=\"{_esc(i['meeting_url'])}\" target=\"_blank\">Join</a>' if i['meeting_url'] else '-'}</td></tr>"
            for i in interviews
        )
        briefings_html = f"<div class='card'><h3>Scheduled Interviews</h3><table><tr><th>Starts</th><th>Format</th><th>TZ</th><th>Status</th><th>Link</th></tr>{i_rows}</table></div>"
    else:
        briefings_html = '<div class="empty">No scheduled interviews or briefings in the database yet.</div>'

    if jobs:
        opts = "".join(f"<option value='{j['id']}' {'selected' if str(j['id']) == job_id else ''}>{_esc(j['title'])}</option>" for j in jobs)
        q_picker = (
            f"<form method='get' action='/interviews' class='card' style='display:flex; gap:10px; align-items:center;'>"
            f"<input type='hidden' name='tab' value='questions'><select name='job_id'>{opts}</select>"
            f"<button type='submit'>Load Question Bank</button></form>"
        )
    else:
        q_picker = '<div class="empty">No saved jobs available to generate a question bank.</div>'

    if brief_data:
        q_items = "".join(f"<li>{_esc(q)}</li>" for q in brief_data.get("questions", []))
        questions_html = q_picker + f"<div class='card'><h3>{_esc(brief_data.get('role'))}</h3><ul>{q_items}</ul></div>"
    else:
        questions_html = q_picker + '<div class="empty">Select a job to view domain question banks grounded in confirmed facts.</div>'

    mock_form = """
    <form method="post" action="/interviews/mock" class="card" style="display:grid; gap:8px; max-width:680px;">
      <strong>Record Text Mock Interview Practice</strong>
      <input type="number" name="job_id" min="1" placeholder="Job ID" required>
      <input type="text" name="question" placeholder="Question prompt" required>
      <textarea name="answer" rows="3" placeholder="Your practice answer..." required></textarea>
      <button type="submit">Save Practice Session</button>
    </form>
    """
    if mock_sessions:
        m_rows = "".join(
            f"<tr><td>Session #{m['id']}</td><td>{_esc(m['title'] or m['job_id'])}</td>"
            f"<td>{_esc(m['rubric_version'] or '-')}</td><td>{_esc(m['started_at'] or '-')}</td></tr>"
            for m in mock_sessions
        )
        mocks_html = mock_form + f"<div class='card'><table><tr><th>Session</th><th>Job</th><th>Rubric</th><th>Started</th></tr>{m_rows}</table></div>"
    else:
        mocks_html = mock_form + '<div class="empty">No mock interview sessions recorded yet.</div>'

    tabs = [
        ("briefings", "Briefings"),
        ("questions", "Question Banks"),
        ("mocks", "Mock Interviews"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "briefings"
    body = (
        "<h2>Interviews</h2>"
        + _tab_bar("interviews", tabs, active_tab)
        + _tab_panel("interviews", "briefings", active_tab, briefings_html)
        + _tab_panel("interviews", "questions", active_tab, questions_html)
        + _tab_panel("interviews", "mocks", active_tab, mocks_html)
    )
    return _layout("Interviews", "interviews", body, state=state, error_msg=error_msg)


@app.post("/interviews/mock")
def save_mock_interview_route(job_id: int = Form(...), question: str = Form(...), answer: str = Form(...)):
    from . import tier4
    from .db import make_engine

    try:
        tier4.save_mock_session(job_id, [{"question": question, "answer": answer}], engine=make_engine(config.database_url))
    except ValueError as exc:
        return RedirectResponse(f"/interviews?tab=mocks&err={_esc(str(exc))}", status_code=303)
    return RedirectResponse("/interviews?tab=mocks", status_code=303)


@app.get("/offers", response_class=HTMLResponse)
def page_offers(tab: str = "offers", state: str = "ready", err: str = ""):
    from . import tier4

    error_msg = err or None
    offers = []
    try:
        conn = _get_conn()
        try:
            offers = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, application_id, received_at, expires_at, currency, compensation_json, "
                    "take_home_assumptions_json, clause_flags_json, status, negotiation_draft_document_id, decision_draft_document_id "
                    "FROM offers ORDER BY id DESC LIMIT 50"
                ).fetchall()
            ]
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)

    intake_form = """
    <form method="post" action="/offers/import" class="card" style="display:grid; gap:8px; max-width:680px;">
      <strong>Import Offer Text (Review Aid Only)</strong>
      <input type="number" name="application_id" min="1" placeholder="Application ID" required>
      <textarea name="source_text" rows="3" placeholder="Paste exact offer letter text..." required></textarea>
      <button type="submit">Extract & Save Offer</button>
    </form>
    """
    if offers:
        o_rows = "".join(
            f"<tr><td>Offer #{o['id']}</td><td>App #{_esc(o['application_id'])}</td><td>{_esc(o['currency'] or '-')}</td>"
            f"<td>{_esc(o['expires_at'] or '-')}</td><td><span class='badge'>{_esc(o['status'] or 'needs review')}</span></td></tr>"
            for o in offers
        )
        offers_html = intake_form + f"<div class='card'><table><tr><th>ID</th><th>Application</th><th>Currency</th><th>Expires</th><th>Status</th></tr>{o_rows}</table></div>"
    else:
        offers_html = intake_form + '<div class="empty">No offers recorded in the database yet.</div>'

    if len(offers) >= 2:
        comp = tier4.compare_offers(offers)
        c_rows = "".join(
            f"<tr><td>Offer #{o['id']}</td><td>{_esc(o.get('currency') or '-')}</td><td>{_esc(o.get('compensation'))}</td><td>{_esc(o.get('clause_flags'))}</td></tr>"
            for o in comp["offers"]
        )
        compare_html = f"<div class='card'><p class='muted'>{_esc(comp['warning'])}</p><table><tr><th>Offer</th><th>Currency</th><th>Compensation</th><th>Flags</th></tr>{c_rows}</table></div>"
    else:
        compare_html = '<div class="empty">At least two offers are required for side-by-side offer comparison.</div>'

    draft_form = """
    <form method="post" action="/offers/draft" class="card" style="display:grid; gap:8px; max-width:680px;">
      <strong>Save Pending Negotiation / Decision Draft</strong>
      <input type="number" name="offer_id" min="1" placeholder="Offer ID" required>
      <select name="kind"><option value="negotiation">Negotiation Draft</option><option value="decision">Acceptance / Decline Draft</option></select>
      <textarea name="text" rows="3" placeholder="Your authored draft text (stays pending approval; never sent)..." required></textarea>
      <button type="submit">Save Pending Draft</button>
    </form>
    """
    drafted = [o for o in offers if o.get("negotiation_draft_document_id") or o.get("decision_draft_document_id")]
    if drafted:
        d_rows = "".join(
            f"<tr><td>Offer #{o['id']}</td><td>{_esc(o.get('negotiation_draft_document_id') or '-')}</td>"
            f"<td>{_esc(o.get('decision_draft_document_id') or '-')}</td><td><span class='badge'>pending approval</span></td></tr>"
            for o in drafted
        )
        drafts_html = draft_form + f"<div class='card'><table><tr><th>Offer</th><th>Negotiation Doc</th><th>Decision Doc</th><th>Status</th></tr>{d_rows}</table></div>"
    else:
        drafts_html = draft_form + '<div class="empty">No negotiation or decision drafts saved yet.</div>'

    tabs = [
        ("offers", "Offers"),
        ("compare", "Comparison"),
        ("drafts", "Negotiation Drafts"),
    ]
    active_tab = tab if tab in {k for k, _ in tabs} else "offers"
    body = (
        "<h2>Offers</h2>"
        + _tab_bar("offers", tabs, active_tab)
        + _tab_panel("offers", "offers", active_tab, offers_html)
        + _tab_panel("offers", "compare", active_tab, compare_html)
        + _tab_panel("offers", "drafts", active_tab, drafts_html)
    )
    return _layout("Offers", "offers", body, state=state, error_msg=error_msg)


@app.post("/offers/import")
def import_offer_route(application_id: int = Form(...), source_text: str = Form(...)):
    from . import tier4
    from .db import make_engine

    tier4.save_offer(application_id, source_text, engine=make_engine(config.database_url))
    return RedirectResponse("/offers?tab=offers", status_code=303)


@app.post("/offers/draft")
def draft_offer_route(offer_id: int = Form(...), kind: str = Form("negotiation"), text: str = Form(...)):
    from . import tier4
    from .db import make_engine

    try:
        tier4.draft_offer_response(offer_id, kind, text, engine=make_engine(config.database_url))
    except ValueError as exc:
        return RedirectResponse(f"/offers?tab=drafts&err={_esc(str(exc))}", status_code=303)
    return RedirectResponse("/offers?tab=drafts", status_code=303)
