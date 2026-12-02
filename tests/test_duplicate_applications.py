"""Tests for duplicate application prevention and related policies."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import zipfile
from io import BytesIO

import pytest
from pypdf import PdfReader
from sqlalchemy import create_engine, insert, select

from job_agent import custom_cv
from job_agent.db import metadata


def _engine():
    engine = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(engine)
    return engine


def _seed_data(engine, job_title="Python Developer", job_desc="Python role"):
    """Seed the database with minimal required data for CV/application tests."""
    fields = metadata.tables["profile_fields"]
    facts = metadata.tables["fact_bank"]
    jobs = metadata.tables["jobs"]
    companies = metadata.tables["companies"]

    with engine.begin() as conn:
        conn.execute(insert(fields).values(field_key="full_name", value_json="Test User", verification_state="confirmed"))
        conn.execute(insert(facts).values(category="skill", statement="Python", source_text="Python", fact_status="verified", verification_state="confirmed"))
        company_id = conn.execute(insert(companies).values(name="Test Co")).inserted_primary_key[0]
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title=job_title, description=job_desc, status="open")).inserted_primary_key[0]

    return job_id


def test_apply_post_submit_outcome_detects_captcha_challenge():
    """Verify that post-submit CAPTCHA is detected and marked for manual action."""
    from job_agent.ats.base import FillResult, apply_post_submit_outcome

    class MockPage:
        def inner_text(self, selector):
            if selector == "body":
                return "Thank you for your application. Please complete the CAPTCHA to submit."
            return ""
        def content(self):
            return ""

    result = FillResult(platform="test", url="https://test.com", status="applied")
    page = MockPage()
    outcome = apply_post_submit_outcome(page, result)

    assert outcome.status == "manual action required"
    assert "captcha" in outcome.blocker_reason.lower()


def test_apply_post_submit_outcome_detects_submission_error():
    """Verify that post-submit errors are detected."""
    from job_agent.ats.base import FillResult, apply_post_submit_outcome

    class MockPage:
        def inner_text(self, selector):
            if selector == "body":
                return "Error submitting your application. Please try again later."
            return ""

    result = FillResult(platform="test", url="https://test.com", status="applied")
    page = MockPage()
    outcome = apply_post_submit_outcome(page, result)

    assert outcome.status == "manual action required"
    assert "error" in outcome.blocker_reason.lower()


def test_apply_post_submit_outcome_confirms_success():
    """Verify that successful submission is detected with confirmation text."""
    from job_agent.ats.base import FillResult, apply_post_submit_outcome

    class MockPage:
        def inner_text(self, selector):
            if selector == "body":
                return "Thank you for applying! Your application was submitted. Application ID: ABC-12345"
            return ""

    result = FillResult(platform="test", url="https://test.com", status="applied")
    page = MockPage()
    outcome = apply_post_submit_outcome(page, result)

    assert outcome.status == "applied"
    assert outcome.confirmation_id == "ABC-12345"


def test_detect_blocker_captcha_detection():
    """Test CAPTCHA blocker detection via html patterns."""
    from job_agent.ats.base import BLOCKER_HTML_PATTERNS, BLOCKER_TEXT_PATTERNS, detect_blocker
    import re

    # Test that patterns match expected blocker signatures
    body_with_verify = "Please verify you are human to continue"
    body_with_signin = "Please sign in to continue to the job application"

    # Check patterns exist
    assert len(BLOCKER_HTML_PATTERNS) > 0
    assert len(BLOCKER_TEXT_PATTERNS) > 0

    # Test text pattern matching
    for pattern in BLOCKER_TEXT_PATTERNS:
        if "verify you are human" in pattern:
            assert re.search(pattern, body_with_verify), f"Pattern {pattern} should match"
            break


def test_verify_cv_content_blocks_unsupported_tokens():
    """Verify that CV content with unsupported tokens (skills not in facts) is blocked."""
    facts = [
        {"id": 1, "category": "skill", "source_text": "Python FastAPI", "fact_status": "verified", "verification_state": "confirmed"},
    ]

    # CV content with unsupported skill "Rust" and number "99%"
    cv_content = {
        "sections": [{"heading": "Skills", "items": [{"text": "Python FastAPI Rust 99%", "fact_ids": [1]}]}]
    }
    report = custom_cv.verify_cv_content(cv_content, facts)

    assert not report["passed"]
    assert any("rust" in e.lower() for e in report["errors"])
    assert any("99" in e for e in report["errors"])


def test_verify_cv_content_requires_fact_ids():
    """Verify that CV content without valid fact IDs is blocked."""
    facts = [
        {"id": 1, "category": "skill", "source_text": "Python", "fact_status": "verified", "verification_state": "confirmed"},
    ]

    # CV line without fact_ids
    cv_content = {
        "sections": [{"heading": "Skills", "items": [{"text": "Python", "fact_ids": []}]}]
    }
    report = custom_cv.verify_cv_content(cv_content, facts)
    assert not report["passed"]

    # CV line with invalid fact ID
    cv_content2 = {
        "sections": [{"heading": "Skills", "items": [{"text": "Python", "fact_ids": [999]}]}]
    }
    report2 = custom_cv.verify_cv_content(cv_content2, facts)
    assert not report2["passed"]


def test_cv_generation_blocks_unverified_facts():
    """Verify that unverified facts cannot be used in CV export."""
    engine = _engine()
    fields = metadata.tables["profile_fields"]
    facts = metadata.tables["fact_bank"]

    with engine.begin() as conn:
        conn.execute(insert(fields).values(field_key="full_name", value_json="Test User", verification_state="confirmed"))
        # Unverified fact (pending verification)
        conn.execute(insert(facts).values(category="skill", statement="Python", source_text="Python", fact_status="unverified", verification_state="pending"))

    cv_content = {
        "sections": [{"heading": "Skills", "items": [{"text": "Python", "fact_ids": [1]}]}]
    }
    report = custom_cv.verify_cv_content(cv_content, custom_cv.list_facts(engine))
    assert not report["passed"]


def test_score_jobs_with_missing_requirements():
    """Verify job scoring correctly identifies missing skills."""
    job_text = "We need Python, FastAPI, Kubernetes, Rust, and AWS experience."
    facts = [
        {"id": 1, "category": "skill", "source_text": "Python FastAPI SQL", "fact_status": "verified", "verification_state": "confirmed"},
    ]

    score, gaps = custom_cv.match_score_and_gaps(job_text, facts)
    assert score < 100
    # Check gaps are identified (case-insensitive)
    gap_lower = [g.lower() for g in gaps]
    assert "kubernetes" in gap_lower
    assert "rust" in gap_lower
    assert "aws" in gap_lower


def test_score_jobs_empty_jobs_have_zero_score():
    """Verify that jobs with no requirements score 0."""
    job_text = ""
    facts = [
        {"id": 1, "category": "skill", "source_text": "Python", "fact_status": "verified", "verification_state": "confirmed"},
    ]

    score, gaps = custom_cv.match_score_and_gaps(job_text, facts)
    assert score == 0


def test_cv_content_verification_blocks_fake_claims():
    """Verify that CV cannot invent qualifications not in source facts."""
    facts = [
        {"id": 1, "category": "skill", "source_text": "Python", "fact_status": "verified", "verification_state": "confirmed"},
    ]

    # Attempting to claim "Rust" which isn't in facts
    cv_content = {
        "sections": [{"heading": "Skills", "items": [{"text": "Python Rust", "fact_ids": [1]}]}]
    }
    report = custom_cv.verify_cv_content(cv_content, facts)
    assert not report["passed"]


def test_cv_content_must_map_to_single_fact():
    """Verify that each CV line must map to exactly one fact ID."""
    facts = [
        {"id": 1, "category": "skill", "source_text": "Python", "fact_status": "verified", "verification_state": "confirmed"},
        {"id": 2, "category": "skill", "source_text": "FastAPI", "fact_status": "verified", "verification_state": "confirmed"},
    ]

    # CV line with multiple fact IDs - should be blocked
    cv_content = {
        "sections": [{"heading": "Skills", "items": [{"text": "Python and FastAPI", "fact_ids": [1, 2]}]}]
    }
    report = custom_cv.verify_cv_content(cv_content, facts)
    assert not report["passed"]
    assert any("exactly one" in e.lower() for e in report["errors"])