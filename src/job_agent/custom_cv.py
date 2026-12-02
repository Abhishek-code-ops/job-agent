"""Fact-gated, local-only CV generation and export."""
from __future__ import annotations

import html
import hashlib
import copy
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from sqlalchemy import insert, select, update, func

from .config import ROOT
from .db import metadata, make_engine
from .llm import OllamaClient

ROLE_FAMILIES = {
    "AI/ML Engineer": "Machine learning and applied AI engineering roles",
    "Generative AI / LLM Engineer": "Generative AI, large language model, and retrieval augmented generation roles",
    "NLP Engineer": "Natural language processing and language technology roles",
    "MLOps Engineer": "Machine learning platform, deployment, and operations roles",
    "Python Backend (FastAPI) Developer": "Python backend and FastAPI development roles",
    "Data Analyst / Data Scientist": "Data analysis, analytics, and data science roles",
}
SKILL_TERMS = tuple(sorted({
    "python", "fastapi", "django", "flask", "sql", "postgresql", "mysql", "sqlite", "pandas", "numpy",
    "scikit-learn", "pytorch", "tensorflow", "keras", "spacy", "nltk", "transformers", "nlp", "llm",
    "rag", "langchain", "llamaindex", "openai", "ollama", "docker", "kubernetes", "mlflow", "airflow",
    "aws", "azure", "gcp", "terraform", "linux", "git", "github", "rest api", "microservices",
    "machine learning", "deep learning", "generative ai", "data analysis", "statistics", "tableau", "power bi",
    "excel", "spark", "hadoop", "rust", "go", "java", "javascript", "typescript", "redis", "kafka",
    "ci/cd", "hugging face", "vector database", "chromadb", "faiss", "opensearch", "elasticsearch"
}, key=len, reverse=True))
STOP_WORDS = {"a", "an", "and", "as", "at", "be", "by", "for", "from", "in", "into", "is", "of", "on", "or", "the", "to", "with", "using", "use", "used", "this", "that", "these", "those", "my", "their", "your", "our", "it", "its"}
SECTION_ORDER = ("Skills", "Projects", "Experience", "Education", "Publications", "Links", "Other")


class CVPolicyError(ValueError):
    pass


def audit_event(engine, action: str, entity_type: str, entity_id, outcome: str, details: dict | None = None):
    table = metadata.tables["audit_log"]
    with engine.begin() as conn:
        conn.execute(insert(table).values(actor="local_user", action=action, entity_type=entity_type, entity_id=str(entity_id) if entity_id is not None else None, occurred_at=datetime.now(timezone.utc), outcome=outcome, details_redacted_json=details or {}))


def infer_category(text: str, field_key: str | None = None) -> str:
    key = (field_key or "").lower()
    value = (text or "").lower()
    if key in {"name", "full_name", "first_name", "last_name", "email", "phone", "location", "linkedin_url", "github_url", "website_url", "portfolio_url"}:
        return "contact"
    if any(x in value for x in ("http://", "https://", "www.", "linkedin.com", "github.com")):
        return "link"
    if any(x in value for x in ("publication", "published", "journal", "doi:")):
        return "publication"
    if any(x in value for x in ("b.tech", "bachelor", "master", "degree", "university", "college", "education", "school")):
        return "education"
    if any(x in value for x in ("intern", " internship", "employer", "worked at", "company")):
        return "experience"
    if any(x in value for x in ("project", "built ", "designed ", "implemented ", "developed ")):
        return "project"
    if any(skill in value for skill in SKILL_TERMS):
        return "skill"
    return "experience"


def seed_role_families(engine=None):
    engine = engine or make_engine()
    table = metadata.tables["role_families"]
    added = 0
    with engine.begin() as conn:
        for name, description in ROLE_FAMILIES.items():
            if not conn.execute(select(table.c.id).where(table.c.name == name)).first():
                conn.execute(insert(table).values(name=name, description=description, enabled=True))
                added += 1
    if added:
        audit_event(engine, "cv_default_families_seeded", "role_family", None, "success", {"added_count": added})
    return added


def add_role_family(name: str, description: str = "", engine=None):
    value = name.strip()
    if not value:
        raise CVPolicyError("Role family name cannot be blank")
    table = metadata.tables["role_families"]
    with (engine or make_engine()).begin() as conn:
        if conn.execute(select(table.c.id).where(func.lower(table.c.name) == value.lower())).first():
            raise CVPolicyError("Role family already exists")
        family_id = conn.execute(insert(table).values(name=value, description=description, enabled=True)).inserted_primary_key[0]
    audit_event(engine or make_engine(), "cv_role_family_added", "role_family", family_id, "success", {"name": value})
    return family_id


def remove_role_family(family_id: int, engine=None):
    table = metadata.tables["role_families"]
    with (engine or make_engine()).begin() as conn:
        result = conn.execute(update(table).where(table.c.id == family_id).values(enabled=False))
        changed = result.rowcount == 1
    if changed:
        audit_event(engine or make_engine(), "cv_role_family_disabled", "role_family", family_id, "success")
    return changed


def sync_profile_facts(engine=None) -> int:
    """Copy confirmed resume/profile entries into the stable-ID fact bank."""
    engine = engine or make_engine()
    facts, fields = metadata.tables["fact_bank"], metadata.tables["profile_fields"]
    added = 0
    with engine.begin() as conn:
        rows = conn.execute(select(facts)).mappings().all()
        for row in rows:
            if not row.get("source_text"):
                conn.execute(update(facts).where(facts.c.id == row["id"]).values(source_text=row["statement"]))
            status = row.get("fact_status") or ("verified" if row["verification_state"] == "confirmed" else "unverified")
            if row["verification_state"] != "confirmed":
                status = "unverified"
            conn.execute(update(facts).where(facts.c.id == row["id"]).values(fact_status=status))
        for row in conn.execute(select(fields).where(fields.c.verification_state == "confirmed")).mappings():
            val = row["value_json"]
            text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
            category = f"profile:{row['field_key']}"
            exists = conn.execute(select(facts.c.id).where(facts.c.category == category, facts.c.source_text == text)).first()
            if exists:
                continue
            fact_status = "self-reported" if row["source"] == "user_supplied" else "verified"
            conn.execute(insert(facts).values(category=category, statement=text, source_text=text, fact_status=fact_status, provenance="confirmed_profile", source_page=row["source_page"], verified_at=row["verified_at"], verification_state="confirmed"))
            added += 1
    if added:
        audit_event(engine, "cv_profile_facts_synced", "fact_bank", None, "success", {"added_count": added})
    return added


def list_facts(engine=None, include_unverified=True):
    table = metadata.tables["fact_bank"]
    query = select(table).order_by(table.c.id)
    if not include_unverified:
        query = query.where(table.c.fact_status.in_(("verified", "self-reported")), table.c.verification_state == "confirmed")
    with (engine or make_engine()).connect() as conn:
        return [dict(r) for r in conn.execute(query).mappings().all()]


def set_fact_status(fact_id: int, status: str, engine=None):
    if status not in {"verified", "self-reported", "unverified"}:
        raise CVPolicyError("Status must be verified, self-reported, or unverified")
    table = metadata.tables["fact_bank"]
    with (engine or make_engine()).begin() as conn:
        fact = conn.execute(select(table.c.verification_state).where(table.c.id == fact_id)).first()
        if not fact:
            raise CVPolicyError("Fact not found")
        if status != "unverified" and fact.verification_state != "confirmed":
            raise CVPolicyError("Only explicitly confirmed facts may be marked verified or self-reported")
        conn.execute(update(table).where(table.c.id == fact_id).values(fact_status=status))
    audit_event(engine or make_engine(), "cv_fact_status_changed", "fact", fact_id, "success", {"status": status})


def allowed_facts(engine=None):
    return list_facts(engine, include_unverified=False)


def _tokens(text):
    return re.findall(r"[a-zA-Z][a-zA-Z0-9+#./-]*|\d+(?:[.,]\d+)*%?", text or "")


def verify_cv_content(content: dict, facts: list[dict]) -> dict:
    if not isinstance(content, dict):
        return {"passed": False, "errors": ["CV content must be a JSON object"], "mapping": [], "fact_ids": []}
    by_id = {int(f["id"]): f for f in facts}
    errors, mapping, used_ids = [], [], set()
    items = []
    for field in ("name",):
        if content.get(field):
            items.append((field, content[field]))
    for key in ("contact", "summary"):
        values = content.get(key, [])
        if not isinstance(values, list):
            errors.append(f"{key}: expected a list")
        else:
            items.extend((key, item) for item in values)
    sections = content.get("sections", [])
    if not isinstance(sections, list):
        return {"passed": False, "errors": ["CV sections must be a list"], "mapping": [], "fact_ids": []}
    for section in sections:
        if not isinstance(section, dict) or not isinstance(section.get("items", []), list):
            errors.append("section: malformed section data")
            continue
        if section.get("heading") not in SECTION_ORDER:
            errors.append(f"section: unsupported heading {section.get('heading')!r}")
        items.extend((section.get("heading", "section"), item) for item in section.get("items", []))
    if not items:
        errors.append("CV is empty")
    for label, item in items:
        if not isinstance(item, dict):
            errors.append(f"{label}: malformed fact-mapped line")
            continue
        text = str(item.get("text", ""))
        raw_ids = item.get("fact_ids", [])
        if not isinstance(raw_ids, list):
            errors.append(f"{label}: fact IDs must be a list")
            continue
        try:
            ids = [int(x) for x in raw_ids]
        except (ValueError, TypeError):
            errors.append(f"{label}: invalid fact ID")
            continue
        if len(ids) != 1:
            errors.append(f"{label}: each CV line must map to exactly one fact ID")
            continue
        if not text.strip() or not ids:
            errors.append(f"{label}: every CV line must have text and at least one fact ID")
            continue
        sources = [by_id.get(fid) for fid in ids]
        if any(f is None for f in sources):
            errors.append(f"{label}: unknown fact ID in {ids}")
            continue
        used_ids.update(ids)
        if any(f.get("fact_status") not in {"verified", "self-reported"} or f.get("verification_state") != "confirmed" for f in sources):
            errors.append(f"{label}: unverified fact ID in {ids}")
            continue
        source_text = " ".join(str(f.get("source_text") or f.get("statement") or "") for f in sources)
        source_tokens = {t.casefold() for t in _tokens(source_text)}
        unsupported = sorted({t for t in _tokens(text) if t.casefold() not in source_tokens and t.casefold() not in STOP_WORDS})
        source_numbers = set(re.findall(r"\d+(?:[.,]\d+)*%?", source_text))
        output_numbers = set(re.findall(r"\d+(?:[.,]\d+)*%?", text))
        missing_numbers = sorted(output_numbers - source_numbers)
        if unsupported:
            errors.append(f"{label}: unsupported tokens for facts {ids}: {', '.join(unsupported)}")
        if missing_numbers:
            errors.append(f"{label}: unsupported numbers for facts {ids}: {', '.join(missing_numbers)}")
        mapping.append({"text": text, "fact_ids": ids, "status": "mapped" if not unsupported and not missing_numbers else "blocked"})
    return {"passed": not errors, "errors": errors, "mapping": mapping, "fact_ids": sorted(used_ids)}


def _rank_fact_ids(facts: list[dict], context: str, llm=None) -> list[int]:
    if not facts:
        raise CVPolicyError("No verified or self-reported facts are available")
    client = llm or OllamaClient()
    if not client.is_local:
        raise PermissionError("CV personal data may only be sent to a loopback Ollama endpoint")
    catalog = [{"id": f["id"], "category": f["category"], "source_text": f.get("source_text") or f["statement"]} for f in facts]
    prompt = ("Select and order the most relevant fact IDs for this CV context. Do not invent, paraphrase, or return any text other than JSON. "
              "Return {\"fact_ids\":[integer IDs]} and use only IDs in the fact bank.\nCONTEXT:\n" + context[:12000] + "\nFACT BANK:\n" + json.dumps(catalog, ensure_ascii=False))
    raw = client.generate(prompt, temperature=0, max_tokens=1200, think=False, response_format="json", data_class="personal").get("response", "")
    try:
        parsed = json.loads(raw)
        ranked = [int(x) for x in parsed["fact_ids"]]
    except (ValueError, TypeError, KeyError) as exc:
        raise CVPolicyError("Local Ollama returned invalid fact ranking JSON") from exc
    allowed = {int(f["id"]) for f in facts}
    if not ranked or len(ranked) != len(set(ranked)) or not set(ranked).issubset(allowed):
        raise CVPolicyError("Local Ollama returned missing, duplicate, or unknown fact IDs")
    return ranked


def role_family_for_title(title: str, families=None) -> str:
    value = (title or "").lower()
    rules = (
        (("generative", "llm", "large language", "rag"), "Generative AI / LLM Engineer"),
        (("nlp", "natural language", "language engineer"), "NLP Engineer"),
        (("mlops", "machine learning platform", "model deployment"), "MLOps Engineer"),
        (("data analyst", "data scientist", "analytics"), "Data Analyst / Data Scientist"),
        (("backend", "fastapi", "python developer", "software engineer"), "Python Backend (FastAPI) Developer"),
        (("ai/ml", "machine learning", "artificial intelligence", "ml engineer"), "AI/ML Engineer"),
    )
    for terms, family in rules:
        if any(term in value for term in terms):
            return family
    choices = list(families or ROLE_FAMILIES)
    title_words = set(re.findall(r"[a-z0-9]+", value))
    custom = [(len(title_words & set(re.findall(r"[a-z0-9]+", name.lower()))), name) for name in choices if name not in ROLE_FAMILIES]
    if custom and max(custom)[0] > 0:
        return max(custom)[1]
    return next((name for name in choices if name in ROLE_FAMILIES), choices[0] if choices else next(iter(ROLE_FAMILIES)))


def required_skills(job_text: str) -> list[str]:
    lowered = (job_text or "").lower()
    return [term for term in SKILL_TERMS if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", lowered)]


def match_score_and_gaps(job_text: str, facts: list[dict]) -> tuple[int, list[str]]:
    requirements = required_skills(job_text)
    corpus = " ".join((f.get("source_text") or f.get("statement") or "").lower() for f in facts if f.get("fact_status") in {"verified", "self-reported"})
    supported = [term for term in requirements if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", corpus)]
    gaps = [term for term in requirements if term not in supported]
    return (round(100 * len(supported) / len(requirements)) if requirements else 0), gaps


def _section_for(fact):
    category = str(fact.get("category") or "").lower()
    text = str(fact.get("source_text") or fact.get("statement") or "")
    if category.startswith("profile:"):
        field = category.split(":", 1)[1]
        if field in {"name", "full_name", "first_name", "last_name", "email", "phone", "location", "linkedin_url", "github_url", "website_url", "portfolio_url"}:
            return "Contact"
        if field in {"degree", "institution", "graduation_year", "education"}:
            return "Education"
        return "Other"
    if category.endswith("skill"):
        return "Skills"
    if category.endswith("project"):
        return "Projects"
    if category.endswith("education"):
        return "Education"
    if category.endswith("publication"):
        return "Publications"
    if category.endswith("link"):
        return "Links"
    inferred = infer_category(text)
    return {"skill": "Skills", "project": "Projects", "education": "Education", "publication": "Publications", "link": "Links", "experience": "Experience"}.get(inferred, "Other")


def _content_from_ids(name_fact, facts, fact_ids, family, gaps):
    by_id = {int(f["id"]): f for f in facts}
    contact, sections = [], {}
    name = None
    for fid in fact_ids:
        fact = by_id[fid]
        source_text = str(fact.get("source_text") or fact["statement"])
        item = {"text": re.sub(r"^\s*[•\-–—|]+\s*", "", source_text), "fact_ids": [fid]}
        section = _section_for(fact)
        if section == "Contact":
            # Keep the user's name distinct, and put all other confirmed profile fields on contact lines.
            if name_fact and fid == int(name_fact["id"]):
                name = item
            else:
                contact.append(item)
        else:
            sections.setdefault(section, []).append(item)
    summary_candidates = []
    for fid in fact_ids:
        fact = by_id[fid]
        if _section_for(fact) in {"Projects", "Experience", "Education"}:
            source_text = str(fact.get("source_text") or fact["statement"])
            summary_candidates.append({"text": re.sub(r"^\s*[•\-–—|]+\s*", "", source_text), "fact_ids": [fid]})
        if len(summary_candidates) >= 2:
            break
    ordered_sections = [{"heading": name, "items": sections[name]} for name in SECTION_ORDER if sections.get(name)]
    return {"role_family": family, "name": name, "contact": contact, "summary": summary_candidates, "sections": ordered_sections, "gaps": gaps}


def _rewrite_job_content(content: dict, job_text: str, llm=None) -> dict:
    """Request local-only rephrasing; the independent fact check gates every returned line."""
    client = llm or OllamaClient()
    if not client.is_local:
        raise PermissionError("CV personal data may only be sent to a loopback Ollama endpoint")
    selected_by_id = {}
    for item in content.get("summary", []):
        selected_by_id.setdefault(int(item["fact_ids"][0]), {"fact_id": int(item["fact_ids"][0]), "source_text": item["text"]})
    for section in content.get("sections", []):
        for item in section.get("items", []):
            selected_by_id.setdefault(int(item["fact_ids"][0]), {"fact_id": int(item["fact_ids"][0]), "source_text": item["text"]})
    selected = list(selected_by_id.values())
    prompt = ("Rewrite each selected resume line concisely for this job. Keep each line's meaning unchanged. "
              "Do not add tools, skills, metrics, numbers, dates, employers, responsibilities, or claims. "
              "Return JSON only: {\"rewrites\":[{\"fact_id\":integer,\"text\":string}]}. Use only supplied IDs.\nJOB:\n"
              + job_text[:12000] + "\nSELECTED FACTS:\n" + json.dumps(selected, ensure_ascii=False))
    raw = client.generate(prompt, temperature=0, max_tokens=2200, think=False, response_format="json", data_class="personal").get("response", "")
    try:
        items = json.loads(raw)["rewrites"]
        rewrites = {int(item["fact_id"]): str(item["text"]).strip() for item in items}
    except (ValueError, TypeError, KeyError) as exc:
        raise CVPolicyError("Local Ollama returned invalid CV rewrite JSON") from exc
    selected_ids = {int(item["fact_id"]) for item in selected}
    if set(rewrites) - selected_ids or len(rewrites) != len(items):
        raise CVPolicyError("Local Ollama returned duplicate or unselected fact IDs")
    def apply(item):
        fact_id = int(item["fact_ids"][0])
        if fact_id in rewrites:
            item["text"] = rewrites[fact_id]
    for item in content.get("summary", []):
        apply(item)
    for section in content.get("sections", []):
        for item in section.get("items", []):
            apply(item)
    return content


def _facts_for_generation(engine):
    sync_profile_facts(engine)
    return allowed_facts(engine)


def generate_base_cv(family_id: int, engine=None, llm=None) -> dict:
    engine = engine or make_engine()
    families = metadata.tables["role_families"]
    with engine.connect() as conn:
        family = conn.execute(select(families).where(families.c.id == family_id, families.c.enabled.is_(True))).mappings().first()
    if not family:
        raise CVPolicyError("Enabled role family not found")
    facts = _facts_for_generation(engine)
    try:
        ids = _rank_fact_ids(facts, f"Base CV for role family: {family['name']}. {family['description'] or ''}", llm)
    except Exception as exc:
        audit_event(engine, "cv_base_generation_failed", "role_family", family_id, "failed", {"error_type": type(exc).__name__})
        raise
    name_fact = next((f for f in facts if str(f["category"]).lower() in {"profile:full_name", "profile:name"} and str(f["source_text"]).strip()), None)
    if name_fact and int(name_fact["id"]) not in ids:
        ids.insert(0, int(name_fact["id"]))
    content = _content_from_ids(name_fact, facts, ids, family["name"], [])
    report = verify_cv_content(content, facts)
    return _save_cv(engine, content, family["name"], None, None, None, report)


def _save_cv(engine, content, family, job_id, source_cv_id, score, report):
    cv_table = metadata.tables["cvs"]
    used_ids = report["fact_ids"]
    with engine.begin() as conn:
        version = conn.execute(select(func.max(cv_table.c.version)).where(cv_table.c.job_id.is_(None) if job_id is None else cv_table.c.job_id == job_id, cv_table.c.role_family == family)).scalar_one_or_none() or 0
        row_id = conn.execute(insert(cv_table).values(label=f"{family} CV" if job_id is None else f"Job {job_id} CV", version=version + 1, structured_content_json=content, source_cv_id=source_cv_id, job_id=job_id, role_family=family, fact_ids_json=used_ids, match_score=score, approval_status="pending approval" if report["passed"] else "blocked", verification_report_json=report, generated_at=datetime.now(timezone.utc))).inserted_primary_key[0]
        audit = metadata.tables["audit_log"]
        conn.execute(insert(audit).values(actor="local_user", action="cv_generated", entity_type="cv", entity_id=str(row_id), occurred_at=datetime.now(timezone.utc), outcome="pending approval" if report["passed"] else "blocked", details_redacted_json={"job_id": job_id, "role_family": family, "fact_count": len(used_ids), "match_score": score, "verification_passed": report["passed"]}))
    return {"id": row_id, "version": version + 1, "family": family, "job_id": job_id, "match_score": score, "verification": report}


def generate_job_cv(job_id: int, threshold=65, engine=None, llm=None) -> dict:
    from . import domain_filter

    engine = engine or make_engine()
    jobs, companies, families = metadata.tables["jobs"], metadata.tables["companies"], metadata.tables["role_families"]
    with engine.connect() as conn:
        row = conn.execute(select(jobs.c.id, jobs.c.title, jobs.c.description, jobs.c.location_json, jobs.c.company_id, companies.c.name.label("company_name")).select_from(jobs.outerjoin(companies, jobs.c.company_id == companies.c.id)).where(jobs.c.id == job_id)).mappings().first()
        domain_profile = domain_filter.load_domain_profile(conn)
    if not row:
        raise CVPolicyError("Job not found")
    enforce_domain = bool(domain_profile.location and domain_profile.enabled_role_families and domain_profile.verified_skills)
    assessment = None
    if enforce_domain:
        assessment = domain_filter.assess_job_domain(
            title=row["title"],
            description=row["description"] or "",
            location=row["location_json"],
            company=row["company_name"] or "",
            domain_profile=domain_profile,
        )
        if not assessment.in_domain:
            audit_event(engine, "cv_job_skipped_off_domain", "job", job_id, "skipped", {"reasons": assessment.reasons, "score": assessment.score})
            return {"status": "off domain", "job_id": job_id, "match_score": assessment.score, "reasons": assessment.reasons}
    fam_name = role_family_for_title(row["title"], list(ROLE_FAMILIES))
    with engine.connect() as conn:
        enabled_names = conn.execute(select(families.c.name).where(families.c.enabled.is_(True)).order_by(families.c.name)).scalars().all()
        if assessment and assessment.role_family and assessment.role_family in enabled_names:
            fam_name = assessment.role_family
        else:
            fam_name = role_family_for_title(row["title"], enabled_names)
        family = conn.execute(select(families).where(families.c.name == fam_name, families.c.enabled.is_(True))).mappings().first()
        base = conn.execute(select(metadata.tables["cvs"]).where(metadata.tables["cvs"].c.id == (family["base_cv_id"] if family else None), metadata.tables["cvs"].c.approval_status == "approved")).mappings().first() if family else None
    if not family or not base:
        raise CVPolicyError(f"No approved base CV for closest family '{fam_name}'")
    facts = _facts_for_generation(engine)
    base_ids = set(int(x) for x in (base["fact_ids_json"] or []))
    base_facts = [f for f in facts if int(f["id"]) in base_ids]
    text = f"{row['title']}\n{row['description'] or ''}"
    score, gaps = match_score_and_gaps(text, base_facts)
    if assessment is not None and assessment.in_domain:
        score = max(score, assessment.score)
        gaps = assessment.missing_skills or gaps
    if score < threshold:
        audit_event(engine, "cv_job_skipped_threshold", "job", job_id, "skipped", {"match_score": score, "threshold": threshold, "gap_count": len(gaps)})
        return {"status": "below threshold", "job_id": job_id, "family": fam_name, "match_score": score, "threshold": threshold, "gaps": gaps}
    client = llm or OllamaClient()
    try:
        ids = _rank_fact_ids(base_facts, f"Tailor approved {fam_name} base CV for job title and description. Use only fact IDs.\n{text}", client)
    except Exception as exc:
        audit_event(engine, "cv_job_generation_failed", "job", job_id, "failed", {"error_type": type(exc).__name__})
        raise
    name_fact = next((f for f in base_facts if str(f["category"]).lower() in {"profile:full_name", "profile:name"} and str(f["source_text"]).strip()), None)
    if name_fact and int(name_fact["id"]) not in ids:
        ids.insert(0, int(name_fact["id"]))
    content = _content_from_ids(name_fact, base_facts, ids, fam_name, gaps)
    try:
        rewritten = _rewrite_job_content(copy.deepcopy(content), text, client)
        if verify_cv_content(rewritten, facts)["passed"]:
            content = rewritten
        else:
            audit_event(engine, "cv_rewrite_reverted_to_verbatim", "job", job_id, "reverted", {"reason": "non_verbatim_llm_tokens"})
    except Exception as exc:
        audit_event(engine, "cv_job_generation_failed", "job", job_id, "failed", {"error_type": type(exc).__name__})
        raise
    report = verify_cv_content(content, facts)
    saved = _save_cv(engine, content, fam_name, job_id, int(base["id"]), score, report)
    return {"status": "pending approval" if report["passed"] else "blocked", **saved, "company": row["company_name"], "title": row["title"], "gaps": gaps}


def generate_eligible_job_cvs(threshold=65, engine=None, llm=None, continue_check=None) -> list[dict]:
    engine = engine or make_engine()
    jobs = metadata.tables["jobs"]
    with engine.connect() as conn:
        ids = conn.execute(select(jobs.c.id).where(jobs.c.status == "open").order_by(jobs.c.id)).scalars().all()
    results = []
    for job_id in ids:
        if continue_check is not None and not continue_check():
            results.append({"job_id": job_id, "status": "paused"})
            break
        try:
            results.append(generate_job_cv(job_id, threshold=threshold, engine=engine, llm=llm))
        except Exception as exc:
            results.append({"job_id": job_id, "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    return results


def prepare_application_for_cv(cv_id: int, engine=None) -> dict:
    """Create a verified, local application draft and cover letter from a job CV."""
    engine = engine or make_engine()
    cvs, jobs, companies = (metadata.tables[name] for name in ("cvs", "jobs", "companies"))
    applications, documents = metadata.tables["applications"], metadata.tables["documents"]
    with engine.connect() as conn:
        row = conn.execute(
            select(cvs.c.id, cvs.c.job_id, cvs.c.role_family, cvs.c.approval_status,
                   cvs.c.structured_content_json, cvs.c.fact_ids_json, jobs.c.title,
                   companies.c.name.label("company_name"))
            .select_from(cvs.join(jobs, cvs.c.job_id == jobs.c.id)
                         .outerjoin(companies, jobs.c.company_id == companies.c.id))
            .where(cvs.c.id == cv_id)
        ).mappings().first()
    if not row or row["approval_status"] not in {"pending approval", "approved"}:
        raise CVPolicyError("Application preparation requires a verified, reviewable job CV")
    content = row["structured_content_json"] or {}
    facts = allowed_facts(engine)
    cv_report = verify_cv_content(content, facts)
    if not cv_report["passed"]:
        audit_event(engine, "application_preparation_blocked", "cv", cv_id, "blocked", {"error_count": len(cv_report["errors"])})
        raise CVPolicyError("CV failed the fact verification pass")
    job_id = int(row["job_id"])
    with engine.connect() as conn:
        existing = conn.execute(select(applications.c.id, applications.c.status, applications.c.cover_letter_document_id)
                                .where(applications.c.job_id == job_id)).mappings().first()
    if existing:
        audit_event(engine, "application_preparation_duplicate_skipped", "application", int(existing["id"]), "skipped", {"job_id": job_id})
        return {"status": "already prepared", "application_id": int(existing["id"]),
                "cover_letter_document_id": existing["cover_letter_document_id"]}

    mapped_items = []
    for item in content.get("summary", []):
        if item.get("text"):
            mapped_items.append({"text": str(item["text"]), "fact_ids": item.get("fact_ids", [])})
    for section in content.get("sections", []):
        if section.get("heading") in {"Projects", "Experience", "Education", "Publications", "Links"}:
            for item in section.get("items", []):
                if item.get("text"):
                    mapped_items.append({"text": str(item["text"]), "fact_ids": item.get("fact_ids", [])})
    mapped_items = mapped_items[:4]
    letter_content = {"summary": mapped_items}
    if content.get("name"):
        letter_content["name"] = content["name"]
    letter_report = verify_cv_content(letter_content, facts)
    if not letter_report["passed"]:
        audit_event(engine, "application_preparation_blocked", "cv", cv_id, "blocked", {"error_count": len(letter_report["errors"])})
        raise CVPolicyError("Cover letter failed the fact verification pass")

    company = str(row["company_name"] or "the company")
    title = str(row["title"] or "the role")
    letter_lines = [f"Application for {title} at {company}", "", f"Dear {company} hiring team,", "",
                    f"I am applying for the {title} position.", ""]
    letter_lines.extend(f"- {item['text']}" for item in mapped_items)
    if content.get("name") and content["name"].get("text"):
        letter_lines.extend(["", "Sincerely,", str(content["name"]["text"])])
    body = "\n".join(letter_lines).strip() + "\n"
    mapping = {"job_id": job_id, "role_family": row["role_family"], "cv_id": int(cv_id),
               "fact_ids": letter_report["fact_ids"], "mapping": letter_report["mapping"],
               "verified": letter_report["passed"], "job_fields": {"title": title, "company": company}}
    folder = ROOT / "data" / "cover_letters"
    folder.mkdir(parents=True, exist_ok=True)
    letter_path = folder / f"job_{job_id}_cv_{cv_id}.txt"
    mapping_path = folder / f"job_{job_id}_cv_{cv_id}.verification.json"
    letter_path.write_text(body, encoding="utf-8")
    mapping_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    with engine.begin() as conn:
        document_id = conn.execute(insert(documents).values(
            kind="cover_letter", filename=letter_path.name, mime_type="text/plain",
            storage_path=letter_path.relative_to(ROOT).as_posix(),
            checksum=hashlib.sha256(body.encode("utf-8")).hexdigest(), sensitivity="personal",
            extracted_text_ref=mapping_path.relative_to(ROOT).as_posix(),
        )).inserted_primary_key[0]
        application_id = conn.execute(insert(applications).values(
            job_id=job_id, status="draft", cover_letter_document_id=document_id,
            submission_mode="manual_review",
        )).inserted_primary_key[0]
        event = metadata.tables["application_events"]
        conn.execute(insert(event).values(application_id=application_id, event_type="prepared_for_review",
            occurred_at=datetime.now(timezone.utc), details_json={"cv_id": cv_id, "cover_letter_document_id": document_id}, source="daily_pipeline"))
    audit_event(engine, "application_prepared", "application", application_id, "pending approval",
                {"job_id": job_id, "cv_id": cv_id, "fact_count": len(letter_report["fact_ids"]), "verification_passed": True})
    return {"status": "draft", "application_id": application_id, "job_id": job_id,
            "cv_id": int(cv_id), "cover_letter_document_id": document_id,
            "verification": letter_report}


def edit_cv(cv_id: int, content: dict, engine=None) -> dict:
    engine = engine or make_engine()
    facts = allowed_facts(engine)
    report = verify_cv_content(content, facts)
    cv_table = metadata.tables["cvs"]
    with engine.begin() as conn:
        row = conn.execute(select(cv_table.c.id, cv_table.c.approval_status).where(cv_table.c.id == cv_id)).first()
        if not row or row.approval_status == "approved":
            raise CVPolicyError("Only existing, unapproved CVs may be edited")
        conn.execute(update(cv_table).where(cv_table.c.id == cv_id).values(structured_content_json=content, fact_ids_json=report["fact_ids"], verification_report_json=report, approval_status="pending approval" if report["passed"] else "blocked"))
    audit_event(engine, "cv_edited", "cv", cv_id, "verified" if report["passed"] else "blocked", {"mapping_count": len(report["mapping"]), "error_count": len(report["errors"])})
    return report


def _safe_filename(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip()).strip("._")
    return clean[:60] or "CV"


def _render_lines(content):
    lines = []
    if content.get("name"):
        lines.append(("title", content["name"]["text"]))
    if content.get("contact"):
        lines.append(("normal", " | ".join(item["text"] for item in content["contact"])))
    if content.get("summary"):
        lines.append(("heading", "Summary"))
        lines.extend(("bullet", item["text"]) for item in content["summary"])
    for section in content.get("sections", []):
        lines.append(("heading", section["heading"]))
        lines.extend(("bullet", item["text"]) for item in section.get("items", []))
    return lines


def _write_docx(path: Path, lines):
    paragraphs = []
    for kind, text in lines:
        style = {"title": "Title", "heading": "Heading1"}.get(kind, "Normal")
        bullet = "• " if kind == "bullet" else ""
        paragraphs.append(f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr><w:r><w:t xml:space="preserve">{escape(bullet + text)}</w:t></w:r></w:p>')
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                + "".join(paragraphs) + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="720" w:right="900" w:bottom="720" w:left="900"/></w:sectPr></w:body></w:document>')
    content_types = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document)


def _pdf_escape(text):
    raw = text.encode("cp1252", errors="replace").decode("cp1252")
    return raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _write_pdf(path: Path, lines):
    rendered = []
    for kind, text in lines:
        max_width = 92 if kind == "bullet" else 100
        prefix = "•  " if kind == "bullet" else ""
        words = (prefix + text).split()
        current = ""
        for word in words:
            if current and len(current) + len(word) + 1 > max_width:
                rendered.append((kind, current)); current = word
            else:
                current = f"{current} {word}".strip()
        if current:
            rendered.append((kind, current))
        if kind == "heading":
            rendered.append(("space", ""))
    pages = [rendered[i:i + 45] for i in range(0, len(rendered), 45)] or [[]]
    objects = [b"", b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    page_ids = []
    for page in pages:
        page_id = len(objects); content_id = page_id + 1
        page_ids.append(page_id)
        commands = ["BT"]
        y = 756
        for kind, text in page:
            if kind == "space":
                y -= 3; continue
            size = 16 if kind == "title" else (12 if kind == "heading" else 10)
            commands.extend([f"/F1 {size} Tf", f"1 0 0 1 54 {y} Tm", f"({_pdf_escape(text)}) Tj"])
            y -= 18 if kind in {"title", "heading"} else 14
        commands.append("ET")
        stream = "\n".join(commands).encode("cp1252", errors="replace")
        objects.extend([
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode(),
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
        ])
    objects[2] = ("<< /Type /Pages /Kids [" + " ".join(f"{pid} 0 R" for pid in page_ids) + f"] /Count {len(page_ids)} >>").encode()
    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, obj in enumerate(objects[1:], start=1):
        offsets.append(len(buf)); buf.extend(f"{index} 0 obj\n".encode()); buf.extend(obj); buf.extend(b"\nendobj\n")
    xref = len(buf)
    buf.extend(f"xref\n0 {len(objects)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        buf.extend(f"{offset:010d} 00000 n \n".encode())
    buf.extend(f"trailer\n<< /Size {len(objects)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf)


def _export_approved(engine, cv_row):
    content = cv_row["structured_content_json"]
    jobs, companies = metadata.tables["jobs"], metadata.tables["companies"]
    job_name = "Base"
    company_name = "Base"
    if cv_row["job_id"]:
        with engine.connect() as conn:
            job = conn.execute(select(jobs.c.title, companies.c.name).select_from(jobs.outerjoin(companies, jobs.c.company_id == companies.c.id)).where(jobs.c.id == cv_row["job_id"])).first()
        if job:
            job_name, company_name = job.title or "Role", job.name or "Company"
    person = content.get("name", {}).get("text", "Candidate") if content.get("name") else "Candidate"
    stem = "_".join(_safe_filename(x) for x in (person, company_name, job_name))
    folder = ROOT / "data" / "custom_cvs" / f"{int(cv_row['id'])}_v{int(cv_row['version'] or 1)}"
    docx_path, pdf_path = folder / f"{stem}.docx", folder / f"{stem}.pdf"
    lines = _render_lines(content)
    _write_docx(docx_path, lines); _write_pdf(pdf_path, lines)
    documents = metadata.tables["documents"]
    with engine.begin() as conn:
        docx_id = conn.execute(insert(documents).values(kind="custom_cv_docx", filename=docx_path.name, mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document", storage_path=docx_path.relative_to(ROOT).as_posix(), sensitivity="personal")).inserted_primary_key[0]
        pdf_id = conn.execute(insert(documents).values(kind="custom_cv_pdf", filename=pdf_path.name, mime_type="application/pdf", storage_path=pdf_path.relative_to(ROOT).as_posix(), sensitivity="personal")).inserted_primary_key[0]
        conn.execute(update(metadata.tables["cvs"]).where(metadata.tables["cvs"].c.id == cv_row["id"]).values(document_id=docx_id, structured_content_json={**content, "_exports": {"docx_document_id": docx_id, "pdf_document_id": pdf_id}}))
    return {"docx": docx_path, "pdf": pdf_path}


def approve_cv(cv_id: int, engine=None) -> dict:
    engine = engine or make_engine()
    table = metadata.tables["cvs"]
    facts = allowed_facts(engine)
    with engine.connect() as conn:
        row = conn.execute(select(table).where(table.c.id == cv_id)).mappings().first()
    if not row or row["approval_status"] not in {"pending approval", "blocked"}:
        raise CVPolicyError("CV is missing or already approved")
    report = verify_cv_content(row["structured_content_json"], facts)
    if not report["passed"]:
        with engine.begin() as conn:
            conn.execute(update(table).where(table.c.id == cv_id).values(approval_status="blocked", verification_report_json=report))
        audit_event(engine, "cv_approval_blocked", "cv", cv_id, "blocked", {"error_count": len(report["errors"]), "fact_count": len(report["fact_ids"])})
        raise CVPolicyError("CV failed fact verification: " + "; ".join(report["errors"]))
    try:
        exports = _export_approved(engine, dict(row))
    except Exception as exc:
        audit_event(engine, "cv_approval_failed", "cv", cv_id, "failed", {"error_type": type(exc).__name__})
        raise
    with engine.begin() as conn:
        conn.execute(update(table).where(table.c.id == cv_id).values(approval_status="approved", verification_report_json=report, fact_ids_json=report["fact_ids"]))
        if row["job_id"] is None:
            family = metadata.tables["role_families"]
            conn.execute(update(family).where(family.c.name == row["role_family"]).values(base_cv_id=cv_id))
        else:
            apps = metadata.tables["applications"]
            conn.execute(update(apps).where(apps.c.job_id == row["job_id"]).values(cv_id=cv_id))
    audit_event(engine, "cv_approved_exported", "cv", cv_id, "success", {"job_id": row["job_id"], "role_family": row["role_family"], "docx_exported": True, "pdf_exported": True})
    return {"id": cv_id, "status": "approved", "exports": exports}


def attach_cv_to_application(cv_id: int, application_id: int, engine=None):
    engine = engine or make_engine()
    cvs, apps = metadata.tables["cvs"], metadata.tables["applications"]
    with engine.begin() as conn:
        cv = conn.execute(select(cvs.c.job_id, cvs.c.approval_status).where(cvs.c.id == cv_id)).first()
        app = conn.execute(select(apps.c.job_id).where(apps.c.id == application_id)).first()
        if not cv or not app:
            raise CVPolicyError("CV or application not found")
        if cv.approval_status != "approved":
            raise CVPolicyError("Only an approved CV can be attached to an application")
        if cv.job_id is None or cv.job_id != app.job_id:
            raise CVPolicyError("CV and application must refer to the same job")
        conn.execute(update(apps).where(apps.c.id == application_id).values(cv_id=cv_id))

