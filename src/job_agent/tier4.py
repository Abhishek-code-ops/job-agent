"""Local interview preparation, mock-session and offer review primitives."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import insert, select, update

from .config import ROOT
from .db import make_engine, metadata
from .custom_cv import audit_event


def _eligible_facts(conn):
    f = metadata.tables["fact_bank"]
    return conn.execute(select(f.c.id, f.c.category, f.c.statement).where(f.c.fact_status.in_(("verified", "self-reported")), f.c.verification_state == "confirmed")).all()


def interview_brief(job_id: int, engine=None):
    engine = engine or make_engine(); jobs = metadata.tables["jobs"]
    with engine.connect() as conn:
        job = conn.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first(); facts = _eligible_facts(conn)
    if not job: raise ValueError("job not found")
    text = f"{job['title']}\n{job['description'] or ''}"
    skills = sorted({w for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{2,}", text) if w.lower() in "python fastapi sql machine learning deep learning nlp llm docker kubernetes cloud analytics statistics".split()})
    questions = [f"Explain a confirmed example that demonstrates {skill}." for skill in skills]
    questions += ["Walk through a project from your confirmed fact bank and explain your contribution.", "What would you clarify about the role's goals and success measures?"]
    return {"job_id": job_id, "role": job["title"], "questions": questions, "fact_ids": [f.id for f in facts], "source": "stored job text and confirmed facts"}


def save_mock_session(job_id: int, answers: list[dict], engine=None):
    """Persist transcript and transparent rubric; no model/network is called."""
    if not answers or any(not x.get("question") or not x.get("answer") for x in answers): raise ValueError("mock answers need a question and answer")
    engine = engine or make_engine(); docs, sessions = metadata.tables["documents"], metadata.tables["mock_sessions"]
    # A coaching signal counts answer completeness only; never represents interview performance.
    scores = [{"question": x["question"], "answer_length_words": len(x["answer"].split()), "score": min(5, len(x["answer"].split()) // 20), "rubric": "answer structure proxy only; not employer evaluation"} for x in answers]
    transcript = json.dumps({"answers": answers, "scores": scores}, ensure_ascii=False, indent=2)
    path = ROOT / "data" / "drafts" / f"mock_job_{job_id}_{datetime.now().strftime('%Y%m%d%H%M%S')}.json"
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(transcript, encoding="utf-8")
    with engine.begin() as conn:
        doc_id = conn.execute(insert(docs).values(kind="mock_transcript", filename=path.name, mime_type="application/json", storage_path=path.relative_to(ROOT).as_posix(), sensitivity="personal")).inserted_primary_key[0]
        sid = conn.execute(insert(sessions).values(job_id=job_id, started_at=datetime.now(timezone.utc), ended_at=datetime.now(timezone.utc), mode="text", rubric_version="completeness-v1", score_json={"items": scores, "warning": "practice completeness proxy only"}, transcript_document_id=doc_id)).inserted_primary_key[0]
    audit_event(engine, "mock_interview_saved", "mock_session", sid, "success", {"answer_count": len(answers)})
    return sid, scores


def fact_grounded_prep(job_id: int, engine=None):
    brief = interview_brief(job_id, engine)
    engine = engine or make_engine()
    with engine.connect() as conn: facts = _eligible_facts(conn)
    examples = [{"fact_id": f.id, "text": f.statement, "star": {"situation": "add only if present in the confirmed fact", "task": "add only if present in the confirmed fact", "action": "add only if present in the confirmed fact", "result": "add only if present in the confirmed fact"}} for f in facts]
    payload = {"job_id": job_id, "introduction": "Draft your introduction using only the facts below; no generated claims.", "examples": examples, "questions": brief["questions"], "status": "pending approval"}
    path = ROOT / "data" / "drafts" / f"interview_prep_job_{job_id}.json"; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    docs, notifications = metadata.tables["documents"], metadata.tables["notifications"]
    with engine.begin() as conn:
        doc_id = conn.execute(insert(docs).values(kind="interview_prep_pending", filename=path.name, mime_type="application/json", storage_path=path.relative_to(ROOT).as_posix(), sensitivity="personal")).inserted_primary_key[0]
        conn.execute(insert(notifications).values(kind="interview_prep_review", subject_type="document", subject_id=str(doc_id), channel="local", dedupe_key=f"interview-prep:{job_id}", status="pending approval", payload_json={"job_id": job_id, "document_id": doc_id}))
    audit_event(engine, "interview_prep_drafted", "job", job_id, "pending_approval", {"document_id": doc_id, "fact_count": len(facts)})
    return payload | {"document_id": doc_id}


_MONEY = re.compile(r"(?i)(?:\b(?:USD|INR|EUR|GBP|\$|₹|€|£)\s?)([\d,]+(?:\.\d{1,2})?)")
_FLAG_PATTERNS = {"non_compete": r"non[- ]compete", "intellectual_property": r"intellectual property|\bIP assignment\b", "arbitration": r"arbitration", "repayment": r"repay|clawback", "exclusivity": r"exclusive|exclusivity"}


def extract_offer_text(text: str):
    amounts = [float(x.replace(",", "")) for x in _MONEY.findall(text)]
    flags = [{"type": key, "evidence": re.search(pattern, text, re.I).group(0)} for key, pattern in _FLAG_PATTERNS.items() if re.search(pattern, text, re.I)]
    dates = re.findall(r"\b(?:20\d{2}-\d{2}-\d{2})\b", text)
    return {"amounts": amounts, "currency": next((c for c in ("INR", "USD", "EUR", "GBP") if c.lower() in text.lower()), None), "dates": dates, "clause_flags": flags, "warning": "Extraction is a review aid, not legal or tax advice; confirm every value against the original."}


def save_offer(application_id: int, source_text: str, take_home_assumptions=None, engine=None):
    engine = engine or make_engine(); offers, docs = metadata.tables["offers"], metadata.tables["documents"]
    path = ROOT / "data" / "drafts" / f"offer_source_app_{application_id}_{datetime.now().strftime('%Y%m%d%H%M%S')}.txt"; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(source_text, encoding="utf-8")
    parsed = extract_offer_text(source_text)
    expires_at = datetime.fromisoformat(parsed["dates"][0]) if parsed["dates"] else None
    with engine.begin() as conn:
        did = conn.execute(insert(docs).values(kind="offer_source", filename=path.name, mime_type="text/plain", storage_path=path.relative_to(ROOT).as_posix(), sensitivity="personal")).inserted_primary_key[0]
        oid = conn.execute(insert(offers).values(application_id=application_id, expires_at=expires_at, currency=parsed["currency"], compensation_json={"extracted_amounts": parsed["amounts"], "dates": parsed["dates"], "warning": parsed["warning"]}, take_home_assumptions_json=take_home_assumptions or {}, clause_flags_json=parsed["clause_flags"], status="needs review", source_document_id=did)).inserted_primary_key[0]
    audit_event(engine, "offer_source_saved", "offer", oid, "needs_review", {"amount_count": len(parsed["amounts"]), "flag_count": len(parsed["clause_flags"])})
    return oid, parsed


def compare_offers(offers: list[dict]):
    return {"offers": [{"id": x["id"], "currency": x.get("currency"), "compensation": x.get("compensation_json"), "assumptions": x.get("take_home_assumptions_json"), "clause_flags": x.get("clause_flags_json")} for x in offers], "warning": "Compare only like-for-like currency, period, and user-entered take-home assumptions; no taxes estimated."}


def draft_offer_response(offer_id: int, kind: str, text: str, engine=None):
    if kind not in {"negotiation", "decision"}: raise ValueError("kind must be negotiation or decision")
    if not text.strip(): raise ValueError("draft text required")
    engine = engine or make_engine(); offers, docs = metadata.tables["offers"], metadata.tables["documents"]
    with engine.connect() as conn: offer = conn.execute(select(offers).where(offers.c.id == offer_id)).mappings().first()
    if not offer: raise ValueError("offer not found")
    path = ROOT / "data" / "drafts" / f"offer_{offer_id}_{kind}_pending.txt"; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text, encoding="utf-8")
    with engine.begin() as conn:
        did = conn.execute(insert(docs).values(kind=f"offer_{kind}_draft_pending", filename=path.name, mime_type="text/plain", storage_path=path.relative_to(ROOT).as_posix(), sensitivity="personal")).inserted_primary_key[0]
        col = "negotiation_draft_document_id" if kind == "negotiation" else "decision_draft_document_id"
        conn.execute(update(offers).where(offers.c.id == offer_id).values({col: did}))
    audit_event(engine, f"offer_{kind}_drafted", "offer", offer_id, "pending_approval", {"document_id": did})
    return did
