from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import sqlite3
from typing import Any

from ..config import ROOT, config


@dataclass
class VerifiedProfile:
    """Confirmed user profile data loaded from the local SQLite database."""

    fields: dict[str, Any] = field(default_factory=dict)
    answers: dict[str, str] = field(default_factory=dict)
    resume_path: Path | None = None

    @property
    def full_name(self) -> str:
        return str(self.fields.get("full_name") or self.fields.get("name") or "").strip()

    @property
    def first_name(self) -> str:
        if self.fields.get("first_name"):
            return str(self.fields["first_name"]).strip()
        parts = self.full_name.split()
        return parts[0] if parts else ""

    @property
    def last_name(self) -> str:
        if self.fields.get("last_name"):
            return str(self.fields["last_name"]).strip()
        parts = self.full_name.split()
        return " ".join(parts[1:]) if len(parts) > 1 else ""

    @property
    def email(self) -> str:
        return str(self.fields.get("email") or "").strip()

    @property
    def phone(self) -> str:
        return str(self.fields.get("phone") or "").strip()

    @property
    def location(self) -> str:
        return str(self.fields.get("location") or "").strip()

    @property
    def linkedin_url(self) -> str:
        url = str(self.fields.get("linkedin_url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        return url

    @property
    def github_url(self) -> str:
        url = str(self.fields.get("github_url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        return url

    @property
    def website_url(self) -> str:
        url = str(self.fields.get("website_url") or self.fields.get("portfolio_url") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        return url


def _resolve_db_path(database_url: str | None = None) -> Path:
    target = database_url or config.database_url
    if target.startswith("sqlite:///"):
        path = Path(target.removeprefix("sqlite:///"))
        if not path.is_absolute():
            path = ROOT / path
        return path
    return ROOT / "data" / "job_agent.db"


def load_verified_profile(database_url: str | None = None) -> VerifiedProfile:
    """Load only confirmed profile_fields, confirmed answer_bank entries, and resume path."""
    db_path = _resolve_db_path(database_url)
    profile = VerifiedProfile()
    if not db_path.exists():
        return profile

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT field_key, value_json FROM profile_fields WHERE verification_state = ?",
            ("confirmed",),
        ).fetchall()
        for key, raw_val in rows:
            try:
                profile.fields[key] = json.loads(raw_val) if raw_val is not None else None
            except (TypeError, json.JSONDecodeError):
                profile.fields[key] = raw_val

        ans_rows = cur.execute(
            "SELECT question, answer FROM answer_bank WHERE verification_state = ? AND answer IS NOT NULL",
            ("confirmed",),
        ).fetchall()
        for question, answer in ans_rows:
            if question and answer:
                profile.answers[question.strip().lower()] = answer.strip()

        doc_row = cur.execute(
            "SELECT storage_path FROM documents WHERE kind = ? ORDER BY id DESC LIMIT 1",
            ("resume_source",),
        ).fetchone()
        if doc_row and doc_row[0]:
            candidate = Path(doc_row[0])
            if not candidate.is_absolute():
                candidate = ROOT / candidate
            if candidate.exists():
                profile.resume_path = candidate
    finally:
        conn.close()

    if profile.resume_path is None:
        fallback = Path(config.resume_path)
        if fallback.exists():
            profile.resume_path = fallback

    return profile
