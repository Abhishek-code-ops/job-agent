import json
from pathlib import Path

import pytest
from sqlalchemy import insert, select

from job_agent.db import metadata
from job_agent import tier3, tier4


@pytest.fixture
def engine(tmp_path):
    from sqlalchemy import create_engine
    e = create_engine(f"sqlite:///{tmp_path / 'test.db'}", future=True)
    metadata.create_all(e)
    return e


def seed_fact(engine, statement="Python FastAPI delivery"):
    with engine.begin() as conn:
        return conn.execute(insert(metadata.tables["fact_bank"]).values(category="skill", statement=statement, source_text=statement, fact_status="verified", verification_state="confirmed")).inserted_primary_key[0]


def test_manual_freelance_listing_dedup_assessment_and_gap_report(engine):
    pid = tier3.import_project("API work", "https://example.org/project/1", "Need Python and Rust", ["Python", "Rust"], "I reviewed public listing terms", engine=engine)
    assert tier3.import_project("API work", "https://example.org/project/1", "Need Python and Rust", ["Python", "Rust"], "terms checked", engine=engine) == pid
    seed_fact(engine)
    scored = tier3.assess_project(pid, engine=engine)
    assert scored["matched_requirements"] == ["Python"] and scored["gaps"] == ["Rust"]
    assert tier3.skill_gap_report(engine)["sample_size"] == 1
    with engine.connect() as conn:
        row = conn.execute(select(metadata.tables["freelance_projects"])).mappings().first()
    assert row["details_json"]["description"] == "Need Python and Rust"


def test_proposal_fact_gate_and_pending_approval(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(tier3, "ROOT", tmp_path)
    pid = tier3.import_project("API work", "https://example.org/p", "Need Rust", ["Rust"], "terms reviewed", engine=engine)
    seed_fact(engine)
    with pytest.raises(ValueError, match="support"):
        tier3.create_proposal_draft(pid, engine)
    with engine.begin() as conn:
        conn.execute(update_fact())
    proposal_id, body = tier3.create_proposal_draft(pid, engine)
    assert "[fact 1]" in body
    with engine.connect() as conn:
        row = conn.execute(select(metadata.tables["proposals"]).where(metadata.tables["proposals"].c.id == proposal_id)).mappings().one()
    assert row["status"] == "pending approval" and row["submitted_at"] is None


def update_fact():
    from sqlalchemy import update
    return update(metadata.tables["fact_bank"]).values(statement="Rust FastAPI delivery", source_text="Rust FastAPI delivery")


def test_interview_brief_prep_mock_and_offer_links(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(tier4, "ROOT", tmp_path)
    seed_fact(engine)
    with engine.begin() as conn:
        jid = conn.execute(insert(metadata.tables["jobs"]).values(title="Python Engineer", description="Python and FastAPI role", status="open")).inserted_primary_key[0]
        aid = conn.execute(insert(metadata.tables["applications"]).values(job_id=jid, status="interview")).inserted_primary_key[0]
    assert any("Python" in q for q in tier4.interview_brief(jid, engine)["questions"])
    prep = tier4.fact_grounded_prep(jid, engine)
    assert prep["status"] == "pending approval" and prep["examples"][0]["fact_id"] == 1
    sid, scores = tier4.save_mock_session(jid, [{"question": "Tell me", "answer": "I delivered Python APIs."}], engine)
    assert scores[0]["rubric"].startswith("answer structure proxy")
    oid, extracted = tier4.save_offer(aid, "Salary INR 1,200,000. Non-compete applies. Expires 2027-01-01", engine=engine)
    assert extracted["amounts"] == [1200000.0] and extracted["clause_flags"]
    draft_id = tier4.draft_offer_response(oid, "decision", "Thank you; I need time to review.", engine)
    assert draft_id
    with engine.connect() as conn:
        offer = conn.execute(select(metadata.tables["offers"]).where(metadata.tables["offers"].c.id == oid)).mappings().one()
        session = conn.execute(select(metadata.tables["mock_sessions"]).where(metadata.tables["mock_sessions"].c.id == sid)).mappings().one()
    assert offer["source_document_id"] and offer["decision_draft_document_id"] == draft_id
    assert str(offer["expires_at"]).startswith("2027-01-01")
    assert session["transcript_document_id"]


def test_github_analysis_url_validation_and_evidence():
    class Response:
        def read(self): return json.dumps({"html_url": "https://github.com/a/b", "full_name": "a/b", "language": "Python", "stargazers_count": 3, "license": {"spdx_id": "MIT"}}).encode()
        def close(self): pass
    result = tier3.analyze_public_github("https://github.com/a/b", opener=lambda *a, **k: Response())
    assert result["language"] == "Python" and "does not inspect private" in result["limitations"]
    with pytest.raises(ValueError): tier3.analyze_public_github("https://github.com/search?q=b")
