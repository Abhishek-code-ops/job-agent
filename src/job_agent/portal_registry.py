"""Curated job-site portal catalog and credential-free profile connection registry."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from sqlalchemy import insert, select, update

from .db import make_engine, metadata

VALID_CATEGORIES = frozenset({"india_portal", "aiml_board", "company_career"})
VALID_TIERS = frozenset({"A", "B", "C"})
VALID_CONNECTION_STATES = frozenset({"disconnected", "setup_opened", "connected"})


class PortalRegistryError(ValueError):
    """Raised on invalid portal catalog/state transition operations."""


PORTAL_CATALOG: tuple[dict[str, Any], ...] = (
    # --- India Portals (20) ---
    {
        "site_key": "linkedin",
        "display_name": "LinkedIn Jobs",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://www.linkedin.com/jobs/",
        "profile_setup_url": "https://www.linkedin.com/in/",
        "supports_assisted_fill": True,
        "notes": "User-signed-in browser session via CDP; never auto-submits.",
    },
    {
        "site_key": "naukri",
        "display_name": "Naukri",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://www.naukri.com/",
        "profile_setup_url": "https://www.naukri.com/mnjuser/profile",
        "supports_assisted_fill": True,
        "notes": "Primary India job portal; supports assisted resume/profile setup.",
    },
    {
        "site_key": "indeed_india",
        "display_name": "Indeed India",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://in.indeed.com/",
        "profile_setup_url": "https://profile.indeed.com/",
        "supports_assisted_fill": True,
        "notes": "India portal; supports assisted profile and application fill.",
    },
    {
        "site_key": "foundit",
        "display_name": "Foundit",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://www.foundit.in/",
        "profile_setup_url": "https://www.foundit.in/seeker/profile",
        "supports_assisted_fill": True,
        "notes": "India tech & graduate hiring portal.",
    },
    {
        "site_key": "glassdoor_india",
        "display_name": "Glassdoor India",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://www.glassdoor.co.in/Job/",
        "profile_setup_url": "https://www.glassdoor.co.in/member/profile/index.htm",
        "supports_assisted_fill": True,
        "notes": "India job listings & company reviews.",
    },
    {
        "site_key": "instahyre",
        "display_name": "Instahyre",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://www.instahyre.com/",
        "profile_setup_url": "https://www.instahyre.com/candidate/profile/",
        "supports_assisted_fill": True,
        "notes": "Curated India tech recruitment platform.",
    },
    {
        "site_key": "cutshort",
        "display_name": "Cutshort",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://cutshort.io/",
        "profile_setup_url": "https://cutshort.io/profile",
        "supports_assisted_fill": True,
        "notes": "India startup and AI/ML hiring platform.",
    },
    {
        "site_key": "hirist",
        "display_name": "Hirist",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://www.hirist.tech/",
        "profile_setup_url": "https://www.hirist.tech/profile",
        "supports_assisted_fill": True,
        "notes": "India software and data science jobs portal.",
    },
    {
        "site_key": "internshala",
        "display_name": "Internshala",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://internshala.com/",
        "profile_setup_url": "https://internshala.com/student/resume",
        "supports_assisted_fill": True,
        "notes": "India internships and fresher jobs.",
    },
    {
        "site_key": "freshersworld",
        "display_name": "Freshersworld",
        "category": "india_portal",
        "tier": "C",
        "portal_url": "https://www.freshersworld.com/",
        "profile_setup_url": "https://www.freshersworld.com/user/profile",
        "supports_assisted_fill": True,
        "notes": "India fresher & entry-level engineering portal.",
    },
    {
        "site_key": "timesjobs",
        "display_name": "TimesJobs",
        "category": "india_portal",
        "tier": "C",
        "portal_url": "https://www.timesjobs.com/",
        "profile_setup_url": "https://www.timesjobs.com/candidate/myProfile.html",
        "supports_assisted_fill": True,
        "notes": "India general job portal.",
    },
    {
        "site_key": "shine",
        "display_name": "Shine",
        "category": "india_portal",
        "tier": "C",
        "portal_url": "https://www.shine.com/",
        "profile_setup_url": "https://www.shine.com/myshine/mydashboard/",
        "supports_assisted_fill": True,
        "notes": "India general job portal.",
    },
    {
        "site_key": "apna",
        "display_name": "Apna",
        "category": "india_portal",
        "tier": "C",
        "portal_url": "https://apna.co/",
        "profile_setup_url": "https://apna.co/profile",
        "supports_assisted_fill": False,
        "notes": "India mobile-first job portal.",
    },
    {
        "site_key": "workindia",
        "display_name": "WorkIndia",
        "category": "india_portal",
        "tier": "C",
        "portal_url": "https://www.workindia.in/",
        "profile_setup_url": "https://www.workindia.in/",
        "supports_assisted_fill": False,
        "notes": "India job portal.",
    },
    {
        "site_key": "iimjobs",
        "display_name": "IIMJobs",
        "category": "india_portal",
        "tier": "C",
        "portal_url": "https://www.iimjobs.com/",
        "profile_setup_url": "https://www.iimjobs.com/profile",
        "supports_assisted_fill": True,
        "notes": "India analytics and specialist portal.",
    },
    {
        "site_key": "hasjob",
        "display_name": "Hasjob",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://hasjob.co/",
        "profile_setup_url": "https://hasjob.co/",
        "supports_assisted_fill": False,
        "notes": "Hasgeek India tech job board.",
    },
    {
        "site_key": "peerlist",
        "display_name": "Peerlist Jobs",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://peerlist.io/jobs",
        "profile_setup_url": "https://peerlist.io/",
        "supports_assisted_fill": True,
        "notes": "Developer network & India/remote tech jobs.",
    },
    {
        "site_key": "wellfound",
        "display_name": "Wellfound",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://wellfound.com/",
        "profile_setup_url": "https://wellfound.com/profile/edit",
        "supports_assisted_fill": True,
        "notes": "Startup hiring portal (India & global remote).",
    },
    {
        "site_key": "levels_fyi",
        "display_name": "Levels.fyi Jobs",
        "category": "india_portal",
        "tier": "B",
        "portal_url": "https://www.levels.fyi/jobs",
        "profile_setup_url": "https://www.levels.fyi/jobs",
        "supports_assisted_fill": False,
        "notes": "Tech roles directory with compensation & location filters.",
    },
    {
        "site_key": "aishala",
        "display_name": "AIshala Jobs",
        "category": "india_portal",
        "tier": "A",
        "portal_url": "https://www.aishala.org/en/jobs",
        "profile_setup_url": "https://www.aishala.org/en/jobs",
        "supports_assisted_fill": False,
        "notes": "India-focused AI/ML jobs board (Tier A automated discovery).",
    },
    # --- AI/ML-Specific Boards (13) ---
    {
        "site_key": "ai_jobs_net",
        "display_name": "ai-jobs.net",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://ai-jobs.net/",
        "profile_setup_url": "https://ai-jobs.net/",
        "supports_assisted_fill": False,
        "notes": "Dedicated AI/ML/Data Science board.",
    },
    {
        "site_key": "job_careers",
        "display_name": "job.careers",
        "category": "aiml_board",
        "tier": "A",
        "portal_url": "https://job.careers/",
        "profile_setup_url": "https://job.careers/",
        "supports_assisted_fill": False,
        "notes": "AI/ML job board with public RSS feed (Tier A).",
    },
    {
        "site_key": "aimlroles",
        "display_name": "aimlroles.com",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://aimlroles.com/",
        "profile_setup_url": "https://aimlroles.com/",
        "supports_assisted_fill": False,
        "notes": "AI/ML roles aggregator.",
    },
    {
        "site_key": "aijobs_com",
        "display_name": "aijobs.com",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://aijobs.com/",
        "profile_setup_url": "https://aijobs.com/",
        "supports_assisted_fill": False,
        "notes": "AI jobs board.",
    },
    {
        "site_key": "inferencejobs",
        "display_name": "inferencejobs.com",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://inferencejobs.com/",
        "profile_setup_url": "https://inferencejobs.com/",
        "supports_assisted_fill": False,
        "notes": "ML inference and AI systems board.",
    },
    {
        "site_key": "agentic_engineering_jobs",
        "display_name": "agentic-engineering-jobs.com",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://agentic-engineering-jobs.com/",
        "profile_setup_url": "https://agentic-engineering-jobs.com/",
        "supports_assisted_fill": False,
        "notes": "Agentic AI engineering job board.",
    },
    {
        "site_key": "tixeljobs",
        "display_name": "tixeljobs.com",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://tixeljobs.com/",
        "profile_setup_url": "https://tixeljobs.com/",
        "supports_assisted_fill": False,
        "notes": "AI & tech job board.",
    },
    {
        "site_key": "roleradar",
        "display_name": "roleradar.tech",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://roleradar.tech/",
        "profile_setup_url": "https://roleradar.tech/",
        "supports_assisted_fill": False,
        "notes": "Tech & AI/ML role discovery board.",
    },
    {
        "site_key": "huggingface_jobs",
        "display_name": "Hugging Face Jobs",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://huggingface.co/jobs",
        "profile_setup_url": "https://huggingface.co/settings/profile",
        "supports_assisted_fill": True,
        "notes": "Hugging Face open-source AI/ML community job board.",
    },
    {
        "site_key": "kaggle_jobs",
        "display_name": "Kaggle Jobs",
        "category": "aiml_board",
        "tier": "C",
        "portal_url": "https://www.kaggle.com/jobs",
        "profile_setup_url": "https://www.kaggle.com/",
        "supports_assisted_fill": False,
        "notes": "Kaggle data science community.",
    },
    {
        "site_key": "datajobs",
        "display_name": "datajobs.com",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://datajobs.com/",
        "profile_setup_url": "https://datajobs.com/",
        "supports_assisted_fill": False,
        "notes": "Data science and analytics job board.",
    },
    {
        "site_key": "datasciencejobs",
        "display_name": "datasciencejobs.com",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://datasciencejobs.com/",
        "profile_setup_url": "https://datasciencejobs.com/",
        "supports_assisted_fill": False,
        "notes": "Data science and ML roles board.",
    },
    {
        "site_key": "mlops_community",
        "display_name": "MLOps Community Jobs",
        "category": "aiml_board",
        "tier": "B",
        "portal_url": "https://mlops.community/jobs/",
        "profile_setup_url": "https://mlops.community/",
        "supports_assisted_fill": False,
        "notes": "MLOps and ML infrastructure community job board.",
    },
    # --- Curated Company Career Portals (23) ---
    {
        "site_key": "ashby_openai",
        "display_name": "OpenAI Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://openai.com/careers/",
        "profile_setup_url": "https://jobs.ashbyhq.com/openai",
        "supports_assisted_fill": True,
        "notes": "Ashby ATS direct board.",
    },
    {
        "site_key": "greenhouse_anthropic",
        "display_name": "Anthropic Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://www.anthropic.com/careers",
        "profile_setup_url": "https://job-boards.greenhouse.io/anthropic",
        "supports_assisted_fill": True,
        "notes": "Greenhouse ATS direct board.",
    },
    {
        "site_key": "google_careers",
        "display_name": "Google Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://www.google.com/about/careers/applications/",
        "profile_setup_url": "https://www.google.com/about/careers/applications/profile/",
        "supports_assisted_fill": True,
        "notes": "Direct company career portal (India & global).",
    },
    {
        "site_key": "microsoft_careers",
        "display_name": "Microsoft Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://careers.microsoft.com/",
        "profile_setup_url": "https://careers.microsoft.com/v2/global/en/home.html",
        "supports_assisted_fill": True,
        "notes": "Direct company career portal (India & global).",
    },
    {
        "site_key": "meta_careers",
        "display_name": "Meta Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://www.metacareers.com/",
        "profile_setup_url": "https://www.metacareers.com/jobs",
        "supports_assisted_fill": True,
        "notes": "Direct company career portal.",
    },
    {
        "site_key": "nvidia_careers",
        "display_name": "NVIDIA Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://www.nvidia.com/en-us/about-nvidia/careers/",
        "profile_setup_url": "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite",
        "supports_assisted_fill": True,
        "notes": "Direct company career portal (India & global).",
    },
    {
        "site_key": "amazon_jobs",
        "display_name": "Amazon Jobs",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://www.amazon.jobs/",
        "profile_setup_url": "https://www.amazon.jobs/en-in",
        "supports_assisted_fill": True,
        "notes": "Direct company career portal (India & global).",
    },
    {
        "site_key": "greenhouse_databricks",
        "display_name": "Databricks Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://www.databricks.com/company/careers",
        "profile_setup_url": "https://job-boards.greenhouse.io/databricks",
        "supports_assisted_fill": True,
        "notes": "Greenhouse ATS direct board (Bengaluru & global).",
    },
    {
        "site_key": "snowflake_careers",
        "display_name": "Snowflake Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://careers.snowflake.com/",
        "profile_setup_url": "https://careers.snowflake.com/us/en",
        "supports_assisted_fill": True,
        "notes": "Direct company career portal (Pune/India & global).",
    },
    {
        "site_key": "greenhouse_scaleai",
        "display_name": "Scale AI Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://scale.com/careers",
        "profile_setup_url": "https://job-boards.greenhouse.io/scaleai",
        "supports_assisted_fill": True,
        "notes": "Greenhouse ATS direct board.",
    },
    {
        "site_key": "lever_mistral",
        "display_name": "Mistral AI Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://mistral.ai/careers",
        "profile_setup_url": "https://jobs.lever.co/mistral",
        "supports_assisted_fill": True,
        "notes": "Lever ATS direct board.",
    },
    {
        "site_key": "ashby_cohere",
        "display_name": "Cohere Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://cohere.com/careers",
        "profile_setup_url": "https://jobs.ashbyhq.com/cohere",
        "supports_assisted_fill": True,
        "notes": "Ashby ATS direct board.",
    },
    {
        "site_key": "ashby_perplexity",
        "display_name": "Perplexity AI Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://www.perplexity.ai/hub/careers",
        "profile_setup_url": "https://jobs.ashbyhq.com/perplexity",
        "supports_assisted_fill": True,
        "notes": "Ashby ATS direct board.",
    },
    {
        "site_key": "greenhouse_xai",
        "display_name": "xAI Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://x.ai/careers",
        "profile_setup_url": "https://job-boards.greenhouse.io/xai",
        "supports_assisted_fill": True,
        "notes": "Greenhouse ATS direct board.",
    },
    {
        "site_key": "greenhouse_togetherai",
        "display_name": "Together AI Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://www.together.ai/careers",
        "profile_setup_url": "https://job-boards.greenhouse.io/togetherai",
        "supports_assisted_fill": True,
        "notes": "Greenhouse ATS direct board.",
    },
    {
        "site_key": "sarvam_ai",
        "display_name": "Sarvam AI Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://www.sarvam.ai/careers",
        "profile_setup_url": "https://www.sarvam.ai/careers",
        "supports_assisted_fill": True,
        "notes": "Indian sovereign GenAI/LLM company.",
    },
    {
        "site_key": "fractal_careers",
        "display_name": "Fractal Analytics Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://fractal.ai/careers",
        "profile_setup_url": "https://fractal.ai/careers",
        "supports_assisted_fill": True,
        "notes": "Indian AI & analytics enterprise.",
    },
    {
        "site_key": "tiger_analytics",
        "display_name": "Tiger Analytics Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://www.tigeranalytics.com/careers/",
        "profile_setup_url": "https://www.tigeranalytics.com/careers/",
        "supports_assisted_fill": True,
        "notes": "Indian AI & data science consultancy.",
    },
    {
        "site_key": "greenhouse_razorpay",
        "display_name": "Razorpay Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://razorpay.com/jobs/",
        "profile_setup_url": "https://job-boards.greenhouse.io/razorpaysoftwareprivatelimited",
        "supports_assisted_fill": True,
        "notes": "Indian fintech & AI/ML engineering (Greenhouse ATS).",
    },
    {
        "site_key": "flipkart_careers",
        "display_name": "Flipkart Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://www.flipkartcareers.com/",
        "profile_setup_url": "https://www.flipkartcareers.com/#!/joblist",
        "supports_assisted_fill": True,
        "notes": "Indian e-commerce AI/ML & data science.",
    },
    {
        "site_key": "swiggy_careers",
        "display_name": "Swiggy Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://careers.swiggy.com/",
        "profile_setup_url": "https://careers.swiggy.com/",
        "supports_assisted_fill": True,
        "notes": "Indian consumer tech & ML engineering.",
    },
    {
        "site_key": "meesho_careers",
        "display_name": "Meesho Careers",
        "category": "company_career",
        "tier": "B",
        "portal_url": "https://www.meesho.io/jobs",
        "profile_setup_url": "https://www.meesho.io/jobs",
        "supports_assisted_fill": True,
        "notes": "Indian e-commerce ML & Python engineering.",
    },
    {
        "site_key": "lever_cred",
        "display_name": "CRED Careers",
        "category": "company_career",
        "tier": "A",
        "portal_url": "https://careers.cred.club/",
        "profile_setup_url": "https://jobs.lever.co/cred",
        "supports_assisted_fill": True,
        "notes": "Indian fintech engineering & data science (Lever ATS).",
    },
)


def _latest_resume_doc(conn) -> tuple[int | None, str | None]:
    docs_t = metadata.tables["documents"]
    row = conn.execute(
        select(docs_t.c.id, docs_t.c.checksum)
        .where(docs_t.c.kind == "resume_source")
        .order_by(docs_t.c.id.desc())
        .limit(1)
    ).mappings().first()
    if not row:
        return None, None
    return row["id"], row["checksum"]


def _compute_snapshot_hash_in_conn(conn) -> str:
    pf_t = metadata.tables["profile_fields"]
    rows = conn.execute(
        select(pf_t.c.field_key, pf_t.c.value_json)
        .where(pf_t.c.verification_state == "confirmed")
        .order_by(pf_t.c.field_key)
    ).mappings().all()
    resume_id, resume_checksum = _latest_resume_doc(conn)
    payload = {
        "profile_fields": [
            {"field_key": r["field_key"], "value_json": r["value_json"]} for r in rows
        ],
        "resume_document_id": resume_id,
        "resume_checksum": resume_checksum,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_profile_snapshot_hash(engine=None) -> str:
    """Compute a deterministic SHA-256 digest of confirmed profile_fields and latest resume_source document."""
    engine = engine or make_engine()
    with engine.connect() as conn:
        return _compute_snapshot_hash_in_conn(conn)


def _serialize_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    for dt_key in ("connected_at", "disconnected_at", "last_verified_at", "created_at", "updated_at"):
        val = data.get(dt_key)
        if isinstance(val, datetime):
            data[dt_key] = val.isoformat()
    return data


def _audit(conn, action: str, site_key: str, outcome: str, details: dict[str, Any] | None = None) -> None:
    audit_t = metadata.tables["audit_log"]
    conn.execute(
        insert(audit_t).values(
            actor="local_user",
            action=action,
            entity_type="portal_profile",
            entity_id=site_key,
            occurred_at=datetime.now(timezone.utc),
            outcome=outcome,
            details_redacted_json=details or {},
        )
    )


def seed_portal_profiles(engine=None) -> dict[str, int]:
    """Idempotently seed PORTAL_CATALOG into portal_profiles while preserving existing connection state."""
    engine = engine or make_engine()
    table = metadata.tables["portal_profiles"]
    inserted = 0
    existing_count = 0

    with engine.begin() as conn:
        resume_id, _ = _latest_resume_doc(conn)
        snapshot_hash = _compute_snapshot_hash_in_conn(conn)
        existing_rows = {
            row["site_key"]: dict(row)
            for row in conn.execute(select(table)).mappings().all()
        }

        for entry in PORTAL_CATALOG:
            if entry["category"] not in VALID_CATEGORIES:
                raise PortalRegistryError(f"Invalid category for {entry['site_key']}: {entry['category']}")
            if entry["tier"] not in VALID_TIERS:
                raise PortalRegistryError(f"Invalid tier for {entry['site_key']}: {entry['tier']}")

            site_key = entry["site_key"]
            if site_key in existing_rows:
                existing_count += 1
                row = existing_rows[site_key]
                updates: dict[str, Any] = {
                    "display_name": entry["display_name"],
                    "category": entry["category"],
                    "tier": entry["tier"],
                    "portal_url": entry["portal_url"],
                    "profile_setup_url": entry["profile_setup_url"],
                    "supports_assisted_fill": bool(entry["supports_assisted_fill"]),
                }
                if row.get("resume_document_id") is None and resume_id is not None:
                    updates["resume_document_id"] = resume_id
                if row.get("profile_snapshot_hash") is None:
                    updates["profile_snapshot_hash"] = snapshot_hash
                if row.get("notes") is None and entry.get("notes"):
                    updates["notes"] = entry["notes"]
                conn.execute(update(table).where(table.c.id == row["id"]).values(**updates))
            else:
                conn.execute(
                    insert(table).values(
                        site_key=site_key,
                        display_name=entry["display_name"],
                        category=entry["category"],
                        tier=entry["tier"],
                        portal_url=entry["portal_url"],
                        profile_setup_url=entry["profile_setup_url"],
                        connection_state="disconnected",
                        supports_assisted_fill=bool(entry["supports_assisted_fill"]),
                        resume_document_id=resume_id,
                        profile_snapshot_hash=snapshot_hash,
                        notes=entry.get("notes"),
                    )
                )
                inserted += 1

        total = inserted + existing_count
        if inserted:
            _audit(conn, "portal_profiles_seeded", "catalog", "success", {"inserted": inserted, "total": total})

    return {"inserted": inserted, "existing": existing_count, "total": inserted + existing_count}


def list_portal_profiles(
    engine=None,
    *,
    category: str | None = None,
    connection_state: str | None = None,
) -> list[dict[str, Any]]:
    """List portal profiles ordered by category, tier, display_name."""
    if category is not None and category not in VALID_CATEGORIES:
        raise PortalRegistryError(f"Invalid category: {category}")
    if connection_state is not None and connection_state not in VALID_CONNECTION_STATES:
        raise PortalRegistryError(f"Invalid connection_state: {connection_state}")

    engine = engine or make_engine()
    table = metadata.tables["portal_profiles"]
    stmt = select(table)
    if category is not None:
        stmt = stmt.where(table.c.category == category)
    if connection_state is not None:
        stmt = stmt.where(table.c.connection_state == connection_state)
    stmt = stmt.order_by(table.c.category, table.c.tier, table.c.display_name)

    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    return [_serialize_row(row) for row in rows]


def get_portal_profile(site_key: str, engine=None) -> dict[str, Any] | None:
    """Fetch a single portal profile by site_key."""
    engine = engine or make_engine()
    table = metadata.tables["portal_profiles"]
    with engine.connect() as conn:
        row = conn.execute(select(table).where(table.c.site_key == site_key)).mappings().first()
    return _serialize_row(row) if row else None


def connect_portal_profile(
    site_key: str,
    *,
    engine=None,
    state: str = "connected",
    notes: str | None = None,
) -> dict[str, Any]:
    """Transition a portal profile to 'setup_opened' or 'connected' without storing credentials."""
    if state not in {"setup_opened", "connected"}:
        raise PortalRegistryError(f"Invalid connection state for connect: {state}")

    engine = engine or make_engine()
    table = metadata.tables["portal_profiles"]
    now = datetime.now(timezone.utc)

    with engine.begin() as conn:
        row = conn.execute(select(table).where(table.c.site_key == site_key)).mappings().first()
        if not row:
            raise PortalRegistryError(f"Unknown portal site_key: {site_key}")

        resume_id, _ = _latest_resume_doc(conn)
        snapshot_hash = _compute_snapshot_hash_in_conn(conn)

        updates: dict[str, Any] = {
            "connection_state": state,
            "resume_document_id": resume_id if resume_id is not None else row["resume_document_id"],
            "profile_snapshot_hash": snapshot_hash,
            "last_verified_at": now,
        }
        if state == "connected":
            updates["connected_at"] = now
            updates["disconnected_at"] = None
        if notes is not None:
            updates["notes"] = notes

        conn.execute(update(table).where(table.c.id == row["id"]).values(**updates))
        action = "portal_profile_connected" if state == "connected" else "portal_profile_setup_opened"
        _audit(
            conn,
            action,
            site_key,
            "success",
            {
                "connection_state": state,
                "resume_document_id": updates["resume_document_id"],
                "profile_snapshot_hash": snapshot_hash,
            },
        )
        updated = conn.execute(select(table).where(table.c.id == row["id"])).mappings().one()

    return _serialize_row(updated)


def disconnect_portal_profile(
    site_key: str,
    *,
    engine=None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Transition a portal profile to 'disconnected' and record an audit log entry."""
    engine = engine or make_engine()
    table = metadata.tables["portal_profiles"]
    now = datetime.now(timezone.utc)

    with engine.begin() as conn:
        row = conn.execute(select(table).where(table.c.site_key == site_key)).mappings().first()
        if not row:
            raise PortalRegistryError(f"Unknown portal site_key: {site_key}")

        updates: dict[str, Any] = {
            "connection_state": "disconnected",
            "disconnected_at": now,
            "last_verified_at": now,
        }
        if notes is not None:
            updates["notes"] = notes

        conn.execute(update(table).where(table.c.id == row["id"]).values(**updates))
        _audit(
            conn,
            "portal_profile_disconnected",
            site_key,
            "success",
            {"connection_state": "disconnected"},
        )
        updated = conn.execute(select(table).where(table.c.id == row["id"])).mappings().one()

    return _serialize_row(updated)
