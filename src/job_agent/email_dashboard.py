"""Small loopback-only review surface for Phase 7 email drafts."""
from __future__ import annotations

import html
import secrets
from urllib.parse import parse_qs

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from . import email_agent
from .config import config
from .db import make_engine, metadata

app = FastAPI(title="Local Job Agent Email Review", docs_url=None, redoc_url=None)
_approval_nonce = secrets.token_urlsafe(32)


def _e(value):
    return html.escape(str(value or ""), quote=True)


@app.get("/email", response_class=HTMLResponse)
def email_home():
    engine = make_engine()
    drafts = email_agent.pending_drafts(engine)
    inbox = metadata.tables["email_inbox"]
    extracted = metadata.tables["emails"]
    with engine.connect() as conn:
        messages = conn.execute(select(inbox).order_by((inbox.c.classification == "interview invite").desc(), inbox.c.received_at.desc()).limit(30)).mappings().all()
        enrichments = {row.provider_id: row for row in conn.execute(select(extracted.c.provider_id, extracted.c.application_id, extracted.c.extracted_json)).all()}
    cards = []
    for row in drafts:
        cards.append(
            "<article><h2>" + _e(row["message_kind"]) + " · " + _e(row["recipient_email"]) + "</h2>"
            + "<p><b>Subject:</b> " + _e(row["subject"]) + "</p><pre>" + _e(row["body"]) + "</pre>"
            + ("<p>Public contact source: <a rel='noreferrer' href='" + _e(row["source_contact_url"]) + "'>" + _e(row["source_contact_url"]) + "</a></p>" if row.get("source_contact_url") else "")
            + f"<form method='post' action='/email/{int(row['id'])}/approve'><input type='hidden' name='nonce' value='{_e(_approval_nonce)}'><button>Approve and send this draft</button></form>"
            + f"<form method='post' action='/email/{int(row['id'])}/cancel'><input type='hidden' name='nonce' value='{_e(_approval_nonce)}'><button>Cancel</button></form></article>"
        )
    inbox_rows = []
    for row in messages:
        enrichment = enrichments.get(row["provider_message_id"])
        details = ""
        if enrichment:
            parsed = enrichment.extracted_json or {}
            links = " · ".join("<a rel='noreferrer' href='" + _e(url) + "'>job link</a>" for url in parsed.get("job_links", []))
            details = "<br><small>Job match: " + _e(parsed.get("match_status", "unmatched")) + (" · Application #" + _e(enrichment.application_id) if enrichment.application_id else "") + (" · " + links if links else "") + "</small>"
        inbox_rows.append("<li><b>" + _e(row["classification"]) + "</b> · " + _e(row["sender"]) + " · " + _e(row["subject"]) + "<br>" + _e((row["body_text"] or "")[:250]) + details + "</li>")
    report = email_agent.daily_email_report(engine)
    return HTMLResponse("<!doctype html><meta charset='utf-8'><title>Email review</title><h1>Email review</h1>"
        + "<p>Nothing is sent until you select its individual approval button. Daily summary: " + _e(report) + "</p>"
        + "<h2>Pending approval (interview replies are first)</h2>" + ("".join(cards) or "<p>No pending drafts.</p>")
        + "<h2>Recent inbox messages</h2><ol>" + "".join(inbox_rows) + "</ol>")


async def _require_nonce(request: Request):
    form = parse_qs((await request.body()).decode("utf-8", "replace"))
    if not secrets.compare_digest(form.get("nonce", [""])[0], _approval_nonce):
        raise HTTPException(403, "Invalid local approval token")


@app.post("/email/{draft_id}/approve")
async def approve_email(draft_id: int, request: Request):
    await _require_nonce(request)
    try:
        email_agent.approve_and_send(make_engine(), draft_id, email_agent.GmailAPI(), daily_cap=config.cold_email_daily_cap)
    except email_agent.EmailPolicyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Gmail send failed: {type(exc).__name__}") from exc
    return RedirectResponse("/email", status_code=303)


@app.post("/email/{draft_id}/cancel")
async def cancel_email(draft_id: int, request: Request):
    await _require_nonce(request)
    table = metadata.tables["email_outbox"]
    engine = make_engine()
    with engine.begin() as conn:
        row = conn.execute(select(table.c.gmail_draft_id, table.c.status).where(table.c.id == draft_id)).first()
        if not row or row.status != "pending approval":
            raise HTTPException(404, "Pending draft not found")
        conn.execute(table.update().where(table.c.id == draft_id).values(status="cancelled"))
    if row.gmail_draft_id:
        try:
            email_agent.GmailAPI().delete_draft(row.gmail_draft_id)
        except Exception:
            pass
    return RedirectResponse("/email", status_code=303)


def serve():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
