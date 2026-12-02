"""Conservative local workflows for manually supplied freelance projects."""
from __future__ import annotations

import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import insert, select, update

from .config import ROOT
from .db import make_engine, metadata
from .custom_cv import audit_event


def import_project(title: str, url: str, details: str, required_skills: list[str],
                   terms_evidence: str, budget_min=None, budget_max=None, currency=None, engine=None):
    """Store a listing the user supplied; deliberately performs no network access."""
    if not title.strip() or not details.strip() or not terms_evidence.strip():
        raise ValueError("title, exact listing details, and user terms/access evidence are required")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("project URL must be an https URL")
    engine = engine or make_engine()
    sources, projects = metadata.tables["sources"], metadata.tables["freelance_projects"]
    with engine.begin() as conn:
        source = conn.execute(select(sources.c.id).where(sources.c.base_url == f"https://{parsed.hostname}")).first()
        if source:
            source_id = source.id
        else:
            source_id = conn.execute(insert(sources).values(name=f"Manual listing: {parsed.hostname}", kind="manual", base_url=f"https://{parsed.hostname}", method="manual", login_needed=False, apply_support="manual", health="user supplied", enabled=False, discovery_status="manual import only", evidence_json={"access_terms": terms_evidence})).inserted_primary_key[0]
        found = conn.execute(select(projects.c.id).where(projects.c.source_id == source_id, projects.c.external_id == url)).first()
        if found:
            return found.id
        project_id = conn.execute(insert(projects).values(source_id=source_id, external_id=url, title=title.strip(), url=url, status="new", budget_min=budget_min, budget_max=budget_max, currency=currency, details_json={"description": details, "required_skills": required_skills, "terms_evidence": terms_evidence, "imported_at": datetime.now(timezone.utc).isoformat()})).inserted_primary_key[0]
    audit_event(engine, "freelance_project_imported", "freelance_project", project_id, "success", {"required_skill_count": len(required_skills)})
    return project_id


def assess_project(project_id: int, engine=None):
    engine = engine or make_engine()
    p, f = metadata.tables["freelance_projects"], metadata.tables["fact_bank"]
    with engine.connect() as conn:
        row = conn.execute(select(p).where(p.c.id == project_id)).mappings().first()
        facts = conn.execute(select(f.c.id, f.c.statement).where(f.c.fact_status.in_(("verified", "self-reported")), f.c.verification_state == "confirmed")).all()
    if not row:
        raise ValueError("project not found")
    details = row["details_json"] or {}
    requirements = details.get("required_skills", [])
    fact_text = " ".join(x.statement.lower() for x in facts)
    matched = [skill for skill in requirements if skill.lower() in fact_text]
    gaps = [skill for skill in requirements if skill not in matched]
    score = round(100 * len(matched) / len(requirements)) if requirements else None
    evidence = {"matched_requirements": matched, "gaps": gaps, "fact_ids": [x.id for x in facts if any(s.lower() in x.statement.lower() for s in matched)], "client_evaluation": "unknown; user evidence required", "score_basis": "literal requirement coverage only"}
    with engine.begin() as conn:
        conn.execute(update(p).where(p.c.id == project_id).values(suitability_score=score, details_json={**details, "assessment": evidence}))
    audit_event(engine, "freelance_project_assessed", "freelance_project", project_id, "success", {"score": score, "gap_count": len(gaps)})
    return evidence | {"score": score}


def create_proposal_draft(project_id: int, engine=None):
    """Create a fact-cited local draft; never submits or contacts a client."""
    engine = engine or make_engine()
    p, f, d, proposals = (metadata.tables[k] for k in ("freelance_projects", "fact_bank", "documents", "proposals"))
    with engine.connect() as conn:
        project = conn.execute(select(p).where(p.c.id == project_id)).mappings().first()
        facts = conn.execute(select(f.c.id, f.c.statement).where(f.c.fact_status.in_(("verified", "self-reported")), f.c.verification_state == "confirmed")).all()
    if not project:
        raise ValueError("project not found")
    if not facts:
        raise ValueError("no confirmed facts available; proposal draft blocked")
    details = project["details_json"] or {}
    relevant = [f for f in facts if any(term.lower() in f.statement.lower() for term in details.get("required_skills", []))]
    if not relevant:
        raise ValueError("no confirmed facts support the listed requirements; proposal draft blocked")
    body = f"Hello,\n\nI am interested in {project['title']}. Relevant experience from my confirmed profile:\n" + "\n".join(f"- {x.statement} [fact {x.id}]" for x in relevant) + "\n\nI would be glad to discuss the scope and milestones.\n\nRegards"
    path = ROOT / "data" / "drafts" / f"proposal_{project_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True); path.write_text(body, encoding="utf-8")
    with engine.begin() as conn:
        doc_id = conn.execute(insert(d).values(kind="freelance_proposal_draft", filename=path.name, mime_type="text/markdown", storage_path=path.relative_to(ROOT).as_posix(), sensitivity="personal")).inserted_primary_key[0]
        proposal_id = conn.execute(insert(proposals).values(freelance_project_id=project_id, status="pending approval", draft_document_id=doc_id, milestone_json=[])).inserted_primary_key[0]
    audit_event(engine, "freelance_proposal_drafted", "proposal", proposal_id, "pending_approval", {"fact_ids": [x.id for x in relevant]})
    return proposal_id, body


def skill_gap_report(engine=None):
    """Aggregate actual stored listings against confirmed facts, with counts."""
    engine = engine or make_engine(); p, f = metadata.tables["freelance_projects"], metadata.tables["fact_bank"]
    with engine.connect() as conn:
        projects = conn.execute(select(p.c.details_json)).all()
        facts = conn.execute(select(f.c.statement).where(f.c.fact_status.in_(("verified", "self-reported")), f.c.verification_state == "confirmed")).all()
    demand = {}
    for row in projects:
        for skill in (row.details_json or {}).get("required_skills", []):
            demand[skill] = demand.get(skill, 0) + 1
    known = " ".join(x.statement.lower() for x in facts)
    return {"sample_size": len(projects), "skills": [{"skill": k, "count": n, "status": "known" if k.lower() in known else "gap"} for k, n in sorted(demand.items(), key=lambda x: (-x[1], x[0]))], "roadmap": "Review gaps against actual project demand; no course or credential is inferred."}


def analyze_public_github(url: str, opener=None):
    """Read public repository metadata via unauthenticated GitHub REST API only."""
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/?", url.strip())
    if not match:
        raise ValueError("only a public github.com/{owner}/{repo} URL is supported")
    owner, repo = match.groups()
    request = urllib.request.Request(f"https://api.github.com/repos/{owner}/{repo}", headers={"Accept": "application/vnd.github+json", "User-Agent": "local-job-agent-public-review"})
    response = (opener or urllib.request.urlopen)(request, timeout=10)
    try:
        payload = json.loads(response.read().decode("utf-8"))
    finally:
        response.close()
    return {"url": payload.get("html_url"), "name": payload.get("full_name"), "description": payload.get("description"), "language": payload.get("language"), "stars": payload.get("stargazers_count"), "license": (payload.get("license") or {}).get("spdx_id"), "updated_at": payload.get("updated_at"), "evidence": "public GitHub REST API metadata", "limitations": "Repository metadata only; does not inspect private repositories or infer skills/ownership."}
