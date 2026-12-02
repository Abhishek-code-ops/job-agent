import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pypdf import PdfReader
from sqlalchemy import create_engine, insert, select

from job_agent import custom_cv
from job_agent.db import metadata
from job_agent.resume import draft_facts


class LocalFakeOllama:
    is_local = True

    def generate(self, prompt, **_kwargs):
        if "SELECTED FACTS:" in prompt:
            selected = json.loads(prompt.split("SELECTED FACTS:\n", 1)[1])
            return {"response": json.dumps({"rewrites": [{"fact_id": x["fact_id"], "text": x["source_text"]} for x in selected]})}
        catalog = json.loads(prompt.split("FACT BANK:\n", 1)[1])
        return {"response": json.dumps({"fact_ids": [int(x["id"]) for x in catalog]})}


def _engine():
    engine = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(engine)
    return engine


def _seed_confirmed_facts(engine):
    fields = metadata.tables["profile_fields"]
    facts = metadata.tables["fact_bank"]
    with engine.begin() as conn:
        conn.execute(insert(fields).values(field_key="full_name", value_json="A. Candidate", source="user_supplied", verification_state="confirmed"))
        for category, text in (
            ("skill", "Python FastAPI pandas SQL"),
            ("project", "Built a project using Python FastAPI and SQL"),
            ("education", "B.Tech Computer Science, 2022 - 2026"),
        ):
            conn.execute(insert(facts).values(category=category, statement=text, source_text=text, fact_status="verified", verification_state="confirmed", provenance="test_confirmed"))


def test_unverified_facts_and_unsupported_skills_or_numbers_block_export():
    facts = [
        {"id": 1, "category": "skill", "source_text": "Python FastAPI", "fact_status": "verified", "verification_state": "confirmed"},
        {"id": 2, "category": "project", "source_text": "Built a Python FastAPI project", "fact_status": "unverified", "verification_state": "pending"},
    ]
    injected = {"sections": [{"heading": "Skills", "items": [{"text": "Python FastAPI Kubernetes Rust 99%", "fact_ids": [1]}]}]}
    report = custom_cv.verify_cv_content(injected, facts)
    assert not report["passed"]
    assert any("Kubernetes" in error and "Rust" in error and "99" in error for error in report["errors"])
    unverified = {"sections": [{"heading": "Projects", "items": [{"text": "Built a Python FastAPI project", "fact_ids": [2]}]}]}
    assert not custom_cv.verify_cv_content(unverified, facts)["passed"]


def test_job_gap_report_keeps_rust_and_kubernetes_out_of_cv_and_exports(tmp_path, monkeypatch):
    engine = _engine()
    _seed_confirmed_facts(engine)
    custom_cv.seed_role_families(engine)
    monkeypatch.setattr(custom_cv, "ROOT", tmp_path)
    llm = LocalFakeOllama()
    families = metadata.tables["role_families"]
    with engine.connect() as conn:
        family_id = conn.execute(select(families.c.id).where(families.c.name == "Python Backend (FastAPI) Developer")).scalar_one()
    base = custom_cv.generate_base_cv(family_id, engine, llm)
    assert base["verification"]["passed"]
    assert base["id"]
    custom_cv.approve_cv(base["id"], engine)

    companies, jobs, apps = metadata.tables["companies"], metadata.tables["jobs"], metadata.tables["applications"]
    with engine.begin() as conn:
        company_id = conn.execute(insert(companies).values(name="Example Co")).inserted_primary_key[0]
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Python Backend Developer", description="Requirements: Python FastAPI SQL pandas Kubernetes Rust", status="open")).inserted_primary_key[0]
        conn.execute(insert(apps).values(job_id=job_id, status="draft"))

    tailored = custom_cv.generate_job_cv(job_id, threshold=65, engine=engine, llm=llm)
    assert tailored["status"] == "pending approval"
    assert {"kubernetes", "rust"}.issubset({x.lower() for x in tailored["gaps"]})
    with engine.connect() as conn:
        cv = conn.execute(select(metadata.tables["cvs"]).where(metadata.tables["cvs"].c.id == tailored["id"])).mappings().one()
    output_lines = [text for _, text in custom_cv._render_lines(cv["structured_content_json"])]
    output_text = " ".join(output_lines).lower()
    assert "kubernetes" not in output_text and "rust" not in output_text
    assert custom_cv.verify_cv_content(cv["structured_content_json"], custom_cv.allowed_facts(engine))["passed"]
    with engine.connect() as conn:
        application_id = conn.execute(select(apps.c.id).where(apps.c.job_id == job_id)).scalar_one()
    try:
        custom_cv.attach_cv_to_application(tailored["id"], application_id, engine)
    except custom_cv.CVPolicyError:
        pass
    else:
        raise AssertionError("pending CVs must not be attached to applications")

    approved = custom_cv.approve_cv(tailored["id"], engine)
    assert Path(approved["exports"]["docx"]).exists()
    pdf = PdfReader(str(approved["exports"]["pdf"]))
    assert len(pdf.pages) == 1
    assert "A. Candidate" in pdf.pages[0].extract_text()
    with zipfile.ZipFile(approved["exports"]["docx"]) as docx:
        xml = docx.read("word/document.xml").decode("utf-8")
        assert "Python" in xml and "<w:tbl" not in xml
    with engine.begin() as conn:
        conn.execute(apps.update().where(apps.c.id == application_id).values(cv_id=None))
    custom_cv.attach_cv_to_application(tailored["id"], application_id, engine)
    with engine.connect() as conn:
        app_cv_id = conn.execute(select(apps.c.cv_id).where(apps.c.job_id == job_id)).scalar_one()
    assert app_cv_id == tailored["id"]
    audit = metadata.tables["audit_log"]
    with engine.connect() as conn:
        events = conn.execute(select(audit.c.action, audit.c.details_redacted_json)).all()
    actions = {event.action for event in events}
    assert {"cv_generated", "cv_approved_exported", "cv_profile_facts_synced"}.issubset(actions)
    serialized_events = json.dumps([event.details_redacted_json for event in events])
    assert "Python FastAPI pandas SQL" not in serialized_events and "A. Candidate" not in serialized_events


def test_match_score_and_role_family_selection():
    facts = [{"category": "skill", "source_text": "Python FastAPI SQL", "fact_status": "verified"}]
    score, gaps = custom_cv.match_score_and_gaps("Python FastAPI SQL Kubernetes Rust", facts)
    assert score == 60
    assert set(gaps) == {"kubernetes", "rust"}
    assert custom_cv.role_family_for_title("Generative AI LLM Engineer") == "Generative AI / LLM Engineer"


def test_resume_fact_import_keeps_source_line_even_without_keyword():
    facts = draft_facts("TECHNICAL SKILLS\nCollaborated with colleagues on model evaluation\nEnglish: Professional")
    assert [f["source_text"] for f in facts] == ["Collaborated with colleagues on model evaluation", "English: Professional"]
    assert all(f["fact_status"] == "unverified" for f in facts)


def test_unconfirmed_fact_cannot_be_marked_self_reported():
    engine = _engine()
    table = metadata.tables["fact_bank"]
    with engine.begin() as conn:
        fact_id = conn.execute(insert(table).values(category="skill", statement="Rust", source_text="Rust", fact_status="unverified", verification_state="pending")).inserted_primary_key[0]
    try:
        custom_cv.set_fact_status(fact_id, "self-reported", engine)
    except custom_cv.CVPolicyError:
        pass
    else:
        raise AssertionError("pending facts must not be promoted to an allowed CV status")


def test_pipeline_application_preparation_uses_verified_cv_facts(tmp_path, monkeypatch):
    engine = _engine()
    _seed_confirmed_facts(engine)
    custom_cv.seed_role_families(engine)
    monkeypatch.setattr(custom_cv, "ROOT", tmp_path)
    families = metadata.tables["role_families"]
    with engine.connect() as conn:
        family_id = conn.execute(select(families.c.id).where(families.c.name == "Python Backend (FastAPI) Developer")).scalar_one()
    base = custom_cv.generate_base_cv(family_id, engine, LocalFakeOllama())
    custom_cv.approve_cv(base["id"], engine)
    companies, jobs = metadata.tables["companies"], metadata.tables["jobs"]
    with engine.begin() as conn:
        company_id = conn.execute(insert(companies).values(name="Example Co", domain="example.com")).inserted_primary_key[0]
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Python FastAPI Developer",
            description="Python FastAPI backend role", canonical_url="https://jobs.example.com/1", status="open")).inserted_primary_key[0]
    cv = custom_cv.generate_job_cv(job_id, threshold=50, engine=engine, llm=LocalFakeOllama())
    assert cv["status"] == "pending approval" and cv["verification"]["passed"]
    prepared = custom_cv.prepare_application_for_cv(cv["id"], engine)
    assert prepared["status"] == "draft"
    assert prepared["verification"]["passed"]
    app = metadata.tables["applications"]
    with engine.connect() as conn:
        row = conn.execute(select(app).where(app.c.id == prepared["application_id"])).mappings().one()
        doc = conn.execute(select(metadata.tables["documents"]).where(metadata.tables["documents"].c.id == row["cover_letter_document_id"])).mappings().one()
    assert row["status"] == "draft" and row["cv_id"] is None
    assert (tmp_path / doc["storage_path"]).exists()
    mapping_path = tmp_path / doc["extracted_text_ref"]
    assert '"verified": true' in mapping_path.read_text(encoding="utf-8")
    with engine.connect() as conn:
        actions = set(conn.execute(select(metadata.tables["audit_log"].c.action)).scalars())
    assert {"cv_generated", "application_prepared"} <= actions


def test_custom_cv_dashboard_lists_families_and_fact_bank(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import importlib
    import job_agent.config as config_module
    import job_agent.dashboard as dashboard_module

    database = tmp_path / "dashboard.db"
    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)
    metadata.create_all(engine)
    facts = metadata.tables["fact_bank"]
    with engine.begin() as conn:
        conn.execute(insert(facts).values(category="skill", statement="Python", source_text="Python", fact_status="verified", verification_state="confirmed"))
    monkeypatch.setattr(config_module, "config", config_module.Config(database_url=f"sqlite:///{database.as_posix()}"))
    importlib.reload(dashboard_module)
    response = TestClient(dashboard_module.app).get("/cvs")
    assert response.status_code == 200
    assert "Custom CVs" in response.text and "Python" in response.text
    assert "No CV drafts yet" in response.text
    with engine.connect() as conn:
        assert conn.execute(select(metadata.tables["role_families"].c.id)).first() is None
    response = TestClient(dashboard_module.app).post("/cvs/bootstrap", follow_redirects=False)
    assert response.status_code == 303
    response = TestClient(dashboard_module.app).get("/cvs")
    assert "AI/ML Engineer" in response.text


def test_ollama_refuses_remote_personal_data():
    class Remote:
        is_local = False
    try:
        custom_cv._rank_fact_ids([{"id": 1, "category": "skill", "source_text": "Python"}], "personal", Remote())
    except PermissionError:
        pass
    else:
        raise AssertionError("CV ranking must reject nonlocal model clients")



def test_synonym_rewrite_reverts_to_verbatim_confirmed_fact(tmp_path, monkeypatch):
    class SynonymOllama(LocalFakeOllama):
        def generate(self, prompt, **kwargs):
            if "SELECTED FACTS:" in prompt:
                selected = json.loads(prompt.split("SELECTED FACTS:\n", 1)[1])
                rewrites = []
                for item in selected:
                    txt = item["source_text"].replace("Built", "Developed")
                    rewrites.append({"fact_id": item["fact_id"], "text": txt})
                return {"response": json.dumps({"rewrites": rewrites})}
            return super().generate(prompt, **kwargs)

    engine = _engine()
    _seed_confirmed_facts(engine)
    custom_cv.seed_role_families(engine)
    monkeypatch.setattr(custom_cv, "ROOT", tmp_path)
    llm = SynonymOllama()
    families = metadata.tables["role_families"]
    with engine.connect() as conn:
        family_id = conn.execute(select(families.c.id).where(families.c.name == "Python Backend (FastAPI) Developer")).scalar_one()
    base = custom_cv.generate_base_cv(family_id, engine, llm)
    custom_cv.approve_cv(base["id"], engine)
    companies, jobs = metadata.tables["companies"], metadata.tables["jobs"]
    with engine.begin() as conn:
        company_id = conn.execute(insert(companies).values(name="Example Co")).inserted_primary_key[0]
        job_id = conn.execute(insert(jobs).values(company_id=company_id, title="Python Backend Developer", description="Python FastAPI SQL", status="open")).inserted_primary_key[0]

    tailored = custom_cv.generate_job_cv(job_id, threshold=65, engine=engine, llm=llm)
    assert tailored["status"] == "pending approval"
    assert tailored["verification"]["passed"]
