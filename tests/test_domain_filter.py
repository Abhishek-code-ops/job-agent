from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from job_agent.db import metadata
from job_agent.domain_filter import (
    DomainProfile,
    assess_job_domain,
    load_domain_profile,
)


def _memory_engine():
    engine = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(engine)
    return engine


def _seed_verified_candidate(engine) -> None:
    pf = metadata.tables["profile_fields"]
    fb = metadata.tables["fact_bank"]
    rf = metadata.tables["role_families"]
    with engine.begin() as conn:
        conn.execute(
            insert(pf),
            [
                {"field_key": "full_name", "value_json": "Abhishek Sharma", "verification_state": "confirmed"},
                {"field_key": "location", "value_json": "Faridabad, Haryana, India", "verification_state": "confirmed"},
                {"field_key": "graduation_year", "value_json": 2026, "verification_state": "confirmed"},
                {
                    "field_key": "degree",
                    "value_json": "B.Tech, Computer Science & Engineering (AI/ML Specialization)",
                    "verification_state": "confirmed",
                },
                {"field_key": "institution", "value_json": "Lingaya's Vidyapeeth", "verification_state": "confirmed"},
            ],
        )
        conn.execute(
            insert(fb),
            [
                {
                    "category": "resume_fact",
                    "statement": "AI/ML Engineer | Generative AI & MLOps | Backend Development (Python, FastAPI)",
                    "source_text": "AI/ML Engineer | Generative AI & MLOps | Backend Development (Python, FastAPI)",
                    "fact_status": "verified",
                    "verification_state": "confirmed",
                },
                {
                    "category": "resume_fact",
                    "statement": "AI Engineer Intern: built NLP summarization, QA, sentiment APIs in Python, FastAPI, Pandas, NumPy",
                    "source_text": "AI Engineer Intern: built NLP summarization, QA, sentiment APIs in Python, FastAPI, Pandas, NumPy",
                    "fact_status": "verified",
                    "verification_state": "confirmed",
                },
                {
                    "category": "resume_fact",
                    "statement": "Fine-Tuning & RAG Pipeline for Open-Source LLMs using Hugging Face, PEFT (LoRA/QLoRA), LangChain, FAISS, Transformers, Docker",
                    "source_text": "Fine-Tuning & RAG Pipeline for Open-Source LLMs using Hugging Face, PEFT (LoRA/QLoRA), LangChain, FAISS, Transformers, Docker",
                    "fact_status": "verified",
                    "verification_state": "confirmed",
                },
                {
                    "category": "resume_fact",
                    "statement": "MLOps pipeline with MLflow, DVC, Kubernetes, GitHub Actions CI/CD, AWS (EC2, S3), PyTorch, TensorFlow, SQL, MongoDB",
                    "source_text": "MLOps pipeline with MLflow, DVC, Kubernetes, GitHub Actions CI/CD, AWS (EC2, S3), PyTorch, TensorFlow, SQL, MongoDB",
                    "fact_status": "verified",
                    "verification_state": "confirmed",
                },
                {
                    "category": "resume_fact",
                    "statement": "Feature Engineering, Matplotlib, Seaborn, CNNs, RNNs, Prompt Engineering, Azure AI Services, GCP / Vertex AI",
                    "source_text": "Feature Engineering, Matplotlib, Seaborn, CNNs, RNNs, Prompt Engineering, Azure AI Services, GCP / Vertex AI",
                    "fact_status": "verified",
                    "verification_state": "confirmed",
                },
            ],
        )
        conn.execute(
            insert(rf),
            [
                {"name": "AI/ML Engineer", "description": "ML engineering", "enabled": True},
                {"name": "Generative AI / LLM Engineer", "description": "GenAI and RAG", "enabled": True},
                {"name": "NLP Engineer", "description": "NLP systems", "enabled": True},
                {"name": "MLOps Engineer", "description": "MLOps pipelines", "enabled": True},
                {"name": "Python Backend (FastAPI) Developer", "description": "FastAPI services", "enabled": True},
                {"name": "Data Analyst / Data Scientist", "description": "Data science and analytics", "enabled": True},
            ],
        )


def test_load_domain_profile_strictly_filters_confirmed_verified_enabled():
    engine = _memory_engine()
    pf = metadata.tables["profile_fields"]
    fb = metadata.tables["fact_bank"]
    rf = metadata.tables["role_families"]
    with engine.begin() as conn:
        conn.execute(
            insert(pf),
            [
                {"field_key": "full_name", "value_json": "Abhishek Sharma", "verification_state": "confirmed"},
                {"field_key": "location", "value_json": "Faridabad, Haryana, India", "verification_state": "confirmed"},
                {"field_key": "graduation_year", "value_json": 2026, "verification_state": "confirmed"},
                {"field_key": "unconfirmed_city", "value_json": "Berlin, Germany", "verification_state": "pending"},
            ],
        )
        conn.execute(
            insert(fb),
            [
                {
                    "category": "skill",
                    "statement": "Python and FastAPI backend services",
                    "source_text": "Python and FastAPI backend services",
                    "fact_status": "verified",
                    "verification_state": "confirmed",
                },
                {
                    "category": "skill",
                    "statement": "Rust and Kubernetes systems",
                    "source_text": "Rust and Kubernetes systems",
                    "fact_status": "unverified",
                    "verification_state": "confirmed",
                },
                {
                    "category": "skill",
                    "statement": "Salesforce Apex CRM",
                    "source_text": "Salesforce Apex CRM",
                    "fact_status": "verified",
                    "verification_state": "pending",
                },
            ],
        )
        conn.execute(
            insert(rf),
            [
                {"name": "Python Backend (FastAPI) Developer", "description": "FastAPI", "enabled": True},
                {"name": "NLP Engineer", "description": "NLP", "enabled": False},
            ],
        )

    with Session(engine) as session:
        profile = load_domain_profile(session)

    assert profile.full_name == "Abhishek Sharma"
    assert profile.city == "Faridabad"
    assert profile.state == "Haryana"
    assert profile.country == "India"
    assert profile.graduation_year == 2026
    assert "unconfirmed_city" not in profile.confirmed_profile
    assert len(profile.verified_facts) == 1
    assert profile.enabled_role_families == ["Python Backend (FastAPI) Developer"]
    assert set(profile.verified_skills) == {"python", "fastapi"}
    assert "rust" not in profile.verified_skills
    assert "salesforce" not in profile.verified_skills

    # Disabled role family must not be assigned
    nlp_check = assess_job_domain(
        "Junior NLP Engineer",
        "Work on NLP and Python",
        "Bengaluru, India",
        domain_profile=profile,
    )
    assert nlp_check.in_domain is False
    assert nlp_check.role_family is None


def test_all_six_role_families_eligible_and_scored():
    engine = _memory_engine()
    _seed_verified_candidate(engine)
    profile = load_domain_profile(engine)

    cases = [
        (
            "Junior AI/ML Engineer",
            "Build PyTorch and TensorFlow machine learning models with Python, Docker, and Kubernetes.",
            "Bengaluru, India",
            "AI/ML Engineer",
        ),
        (
            "Generative AI / LLM Engineer (Fresher)",
            "Develop RAG pipelines using LangChain, Hugging Face, PEFT LoRA, FAISS, and Databricks.",
            "Remote - Worldwide",
            "Generative AI / LLM Engineer",
        ),
        (
            "NLP Engineer Intern",
            "Train Transformers for text classification and summarization using Python and FastAPI.",
            "Hyderabad, Telangana, India",
            "NLP Engineer",
        ),
        (
            "MLOps Engineer (Entry Level)",
            "Maintain MLflow, DVC, Docker, Kubernetes, and GitHub Actions CI/CD pipelines on AWS.",
            "Pune, Maharashtra, India",
            "MLOps Engineer",
        ),
        (
            "Python Backend (FastAPI) Developer",
            "Build REST APIs with Python, FastAPI, SQL, MongoDB, and Docker. 0-2 years experience.",
            "Gurugram, Haryana, India",
            "Python Backend (FastAPI) Developer",
        ),
        (
            "Junior Data Analyst / Data Scientist",
            "Analyze datasets with Python, SQL, Pandas, NumPy, Matplotlib, Seaborn, and Tableau.",
            "Remote",
            "Data Analyst / Data Scientist",
        ),
    ]

    for title, desc, loc, expected_family in cases:
        res = assess_job_domain(title, desc, loc, domain_profile=profile)
        assert res.in_domain is True, f"Expected eligible for {title}: {res}"
        assert res.role_family == expected_family
        assert res.location_eligible is True
        assert res.seniority_eligible is True
        assert res.score >= 60
        assert len(res.matched_skills) >= 2
        d = res.to_dict()
        assert d["in_domain"] is True and d["role_family"] == expected_family

    # Check gap reporting on a job asking for an unverified skill
    gap_res = assess_job_domain(
        "Generative AI Engineer",
        "Build RAG systems using Python, LangChain, and ChromaDB.",
        "India",
        domain_profile=profile,
    )
    assert gap_res.in_domain is True
    assert "chromadb" in gap_res.missing_skills
    assert "langchain" in gap_res.matched_skills


def test_off_domain_roles_rejected_with_none_family():
    engine = _memory_engine()
    _seed_verified_candidate(engine)
    profile = load_domain_profile(engine)

    off_domain_titles = [
        ("GTM Academy (AI x Greentech)", "Go-to-market strategy and sales operations with AI tools", "India"),
        ("Business Development Manager (AI Data Solutions)", "Enterprise sales and partnerships", "India"),
        ("Account Executive - AI Platform", "Quota carrying enterprise sales role", "Remote"),
        ("Technical Recruiter", "Full-cycle recruiting for engineering teams", "Bengaluru, India"),
        ("Clinical Trial Manager", "Healthcare and clinical research operations", "India"),
        ("Legal Counsel - AI Compliance", "Corporate legal compliance and GDPR attorney", "India"),
        ("Mechanical Engineer", "CAD design and manufacturing systems", "Pune, India"),
        ("Product Manager - AI", "Roadmap ownership and stakeholder alignment", "Bengaluru, India"),
        ("Product Designer - AI Products", "Figma UX/UI design for consumer apps", "India"),
        ("Frontend React Developer", "Build React.js and CSS user interfaces", "Bengaluru, India"),
        ("iOS Mobile Developer", "Swift and SwiftUI mobile development", "India"),
        ("Senior SAP Analytics & AI Consultant (m/w/d)", "SAP S/4HANA consulting", "India"),
        ("Cybersecurity Engineer", "SOC monitoring, SIEM, and GRC compliance", "India"),
        ("QA Engineer (SDET)", "Selenium and Cypress UI testing", "India"),
        ("Software Engineer", "Build Java Spring Boot microservices and Oracle billing ledgers", "Bengaluru, India"),
    ]

    for title, desc, loc in off_domain_titles:
        res = assess_job_domain(title, desc, loc, domain_profile=profile)
        assert res.in_domain is False, f"Expected rejection for {title}"
        assert res.role_family is None, f"Expected role_family=None for {title}, got {res.role_family}"
        assert res.score == 0


def test_location_eligibility_india_and_unrestricted_remote_vs_geolocks():
    engine = _memory_engine()
    _seed_verified_candidate(engine)
    profile = load_domain_profile(engine)

    eligible_locations = [
        ("Faridabad, Haryana, India", "Python and FastAPI developer"),
        ("Bengaluru, Karnataka", "ML engineering role"),
        ("Noida, NCR", "GenAI engineer role"),
        ("Hyderabad", "AI/ML role"),
        ("APAC - Remote", "Remote across APAC"),
        ("Remote", "Work from anywhere on Python and ML"),
        ("Worldwide", "Global remote role"),
        ("Anywhere", "Fully remote global team"),
        ({"country": "India", "city": "Pune"}, "India office role"),
    ]
    for loc, desc in eligible_locations:
        res = assess_job_domain("Junior AI/ML Engineer", desc, loc, domain_profile=profile)
        assert res.location_eligible is True, f"Expected location_eligible for {loc}: {res}"
        assert res.in_domain is True

    ineligible_cases = [
        ("US Only", "Python ML role"),
        ("Remote - US Only", "Python ML role"),
        ("UK Only", "Python ML role"),
        ("EU Only", "Python ML role"),
        ("Berlin", "Python ML role"),
        ("Schiphol-Rijk", "Python ML role"),
        ("London / Remote", "Python ML role"),
        ("Amsterdam", "Python ML role"),
        ("Remote (North America)", "Python ML role"),
        ("Remote - DACH", "Python ML role"),
        ("Remote", "Candidates must have US work authorization and work PST/EST hours only."),
        ("Remote", "Must reside in the United Kingdom."),
        ("", "Unspecified location without remote or India"),
        (None, "Missing location without remote or India"),
    ]
    for loc, desc in ineligible_cases:
        res = assess_job_domain("Junior AI/ML Engineer", desc, loc, domain_profile=profile)
        assert res.location_eligible is False, f"Expected location_eligible=False for {loc!r} / {desc!r}"
        assert res.in_domain is False
        assert res.score <= 45


def test_seniority_eligibility_gates_and_experience_year_edge_cases():
    engine = _memory_engine()
    _seed_verified_candidate(engine)
    profile = load_domain_profile(engine)

    eligible_cases = [
        ("AI/ML Engineer Intern", "Summer internship in Python and PyTorch."),
        ("Fresher AI Engineer", "Entry level role for 2026 graduates. 0-2 years experience."),
        ("Junior NLP Engineer", "1-2 years of experience in NLP and Transformers."),
        ("Graduate ML Engineer", "Our company offers a 2-year rotational mentorship program."),
        (
            "Associate Generative AI Engineer",
            "We have spent the last 15 years building enterprise software. Seeking 0-1 years of Python experience.",
        ),
    ]
    for title, desc in eligible_cases:
        res = assess_job_domain(title, desc, "Bengaluru, India", domain_profile=profile)
        assert res.seniority_eligible is True, f"Expected seniority_eligible=True for {title}: {res}"
        assert res.in_domain is True

    ineligible_cases = [
        ("Senior AI/ML Engineer", "Build ML models."),
        ("Sr. Machine Learning Engineer", "Build ML models."),
        ("Staff LLM Engineer", "LLM systems."),
        ("Principal Data Scientist", "Data science."),
        ("AI Engineering Lead", "Lead team."),
        ("Director of Machine Learning", "Leadership."),
        ("VP of AI", "Executive."),
        ("Head of Data Science", "Leadership."),
        ("ML Engineering Manager", "Manage team."),
        ("AI Solutions Architect", "Enterprise architecture."),
        ("Postdoc Researcher in NLP", "Academic research."),
        ("AI/ML Engineer", "Requires 5+ years of experience with PyTorch."),
        ("Python Backend Developer", "Minimum 4 years of experience in FastAPI."),
        ("NLP Engineer", "3-5 years of industry experience required."),
        ("MLOps Engineer", "Requires 3+ years Kubernetes experience."),
    ]
    for title, desc in ineligible_cases:
        res = assess_job_domain(title, desc, "Bengaluru, India", domain_profile=profile)
        assert res.seniority_eligible is False, f"Expected seniority_eligible=False for {title} / {desc}"
        assert res.in_domain is False
        assert res.score <= 45


def test_real_polluted_db_samples_rejected():
    engine = _memory_engine()
    _seed_verified_candidate(engine)
    profile = load_domain_profile(engine)

    polluted_samples = [
        ("GTM Academy (AI x Greentech)", "&lt;p&gt;Join our GTM team in Europe&lt;/p&gt;", "Berlin"),
        ("Staff Product Designer - AI Products", "<p>We spent the last 15 years designing tools.</p>", "Remote"),
        ("Agentic Commerce Lead", "Lead our AI commerce partnerships across DACH.", "Munich"),
        ("Business Development Manager (AI Data Solutions)", "Enterprise sales role.", "Amsterdam"),
        ("Director, Sales - Retail Merchandising Analytics", "Drive retail sales in North America.", "US Only"),
        ("Senior SAP Analytics & AI Consultant (m/w/d)", "SAP S/4HANA analytics consulting.", "Hamburg"),
        ("Project Planner (Data Centres)", "Construction planning and MEP coordination.", "London"),
        ("Data Entry medewerker", "Administrative data entry.", "Schiphol-Rijk"),
        ("Customer Support, GPU Infrastructure", "Tier 1 customer support specialist.", "Remote - US Only"),
        ("Junior Engineer (Typescript / Python / DevOps / AI / Data)", "3+ years experience.", "Berlin"),
        ("Junior Mechanical Engineer", "Mechanical CAD design.", "Zürich"),
        ("Junior AI Software Developer & Mendix Consultant (w/m/d)", "Low-code Mendix development.", "Munich"),
        ("AI Enablement Intern", "Internal AI enablement internship in Switzerland.", "Dübendorf"),
    ]

    for title, desc, loc in polluted_samples:
        res = assess_job_domain(title, desc, loc, domain_profile=profile)
        assert res.in_domain is False, f"Polluted sample must be rejected: {title} ({loc}) -> {res}"


def test_generic_tech_title_requires_verified_anchor_skills():
    engine = _memory_engine()
    _seed_verified_candidate(engine)
    profile = load_domain_profile(engine)

    # Generic title with verified AI/ML/Python anchor skills -> eligible
    good = assess_job_domain(
        "Graduate Software Engineer",
        "Build Python and FastAPI microservices integrated with LangChain and RAG pipelines.",
        "Bengaluru, India",
        domain_profile=profile,
    )
    assert good.in_domain is True
    assert good.role_family in profile.enabled_role_families

    # Generic title with no AI/ML/Python signals -> rejected
    bad = assess_job_domain(
        "Software Engineer",
        "Develop desktop ERP workflows using COBOL and AS/400.",
        "Bengaluru, India",
        domain_profile=profile,
    )
    assert bad.in_domain is False
    assert bad.role_family is None
