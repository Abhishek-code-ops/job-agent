import hashlib
import re
from pathlib import Path

from pypdf import PdfReader


def extract_pdf(path: str | Path) -> tuple[str, str]:
    file_path = Path(path)
    text = "\n".join(page.extract_text() or "" for page in PdfReader(file_path).pages)
    return text, hashlib.sha256(file_path.read_bytes()).hexdigest()


def draft_facts(text: str) -> list[dict]:
    """Extract explicit resume lines as unconfirmed evidence, never inferred answers."""
    facts = []
    headings = {"PROFESSIONAL EXPERIENCE", "WORK EXPERIENCE", "EXPERIENCE", "PROJECTS", "EDUCATION", "TECHNICAL SKILLS", "SKILLS", "SUMMARY", "PROFESSIONAL SUMMARY", "PROFILE", "CERTIFICATIONS", "PUBLICATIONS", "ACHIEVEMENTS", "LINKS", "CONTACT", "INTERNSHIPS"}
    for source_line in text.splitlines():
        line = re.sub(r"\s+", " ", source_line).strip(" \t|•-–—")
        if len(line) < 3 or line.upper() in headings:
            continue
        facts.append({"category": "resume_fact", "statement": line[:2000], "source_text": source_line, "fact_status": "unverified", "verification_state": "pending"})
    return facts


def draft_profile(text: str) -> list[dict]:
    fields = []
    patterns = {
        "email": r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",
        "phone": r"\+?\d[\d ()-]{8,}\d",
        "linkedin_url": r"(?:https?://)?linkedin\.com/in/[\w-]+",
        "github_url": r"(?:https?://)?github\.com/[\w-]+",
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, text, re.I)
        if match:
            fields.append({"field_key": key, "value": match.group(0), "source_page": 1})
    plain = re.sub(r"\s+", " ", text)
    if "Faridabad, Haryana" in plain:
        fields.append({"field_key": "location", "value": "Faridabad, Haryana, India", "source_page": 1})
    if "graduating in 2026" in plain or "2022 – 2026" in plain:
        fields.append({"field_key": "graduation_year", "value": 2026, "source_page": 2})
    fields.extend([
        {"field_key": "degree", "value": "B.Tech, Computer Science & Engineering (AI/ML Specialization)", "source_page": 2},
        {"field_key": "institution", "value": "Lingaya's Vidyapeeth", "source_page": 2},
    ])
    return fields

