import logging
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, insert, inspect, select, text
from sqlalchemy.orm import Session

from job_agent.db import (
    PortalProfile,
    make_engine,
    metadata,
    purge_unverified_and_offdomain_data,
)
from job_agent.portal_registry import (
    PORTAL_CATALOG,
    PortalRegistryError,
    compute_profile_snapshot_hash,
    connect_portal_profile,
    disconnect_portal_profile,
    get_portal_profile,
    list_portal_profiles,
    seed_portal_profiles,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _alembic_cfg(db_path: Path) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def _seed_candidate_and_resume(engine) -> int:
    pf = metadata.tables["profile_fields"]
    docs = metadata.tables["documents"]
    with engine.begin() as conn:
        doc_id = conn.execute(
            insert(docs).values(
                kind="resume_source",
                filename="Abhishek Sharma Resume.pdf",
                mime_type="application/pdf",
                storage_path="inputs/Abhishek Sharma Resume.pdf",
                checksum="a" * 64,
                sensitivity="personal",
            )
        ).inserted_primary_key[0]
        conn.execute(
            insert(pf),
            [
                {"field_key": "full_name", "value_json": "Abhishek Sharma", "verification_state": "confirmed"},
                {"field_key": "email", "value_json": "asharma.workid@gmail.com", "verification_state": "confirmed"},
                {"field_key": "location", "value_json": "Faridabad, Haryana, India", "verification_state": "confirmed"},
            ],
        )
    return doc_id


def test_migration_0009_upgrade_and_downgrade(tmp_path):
    db_path = tmp_path / "mig_0009.db"
    cfg = _alembic_cfg(db_path)

    command.upgrade(cfg, "0008_tier4_offer_documents")
    engine = create_engine(f"sqlite:///{db_path.as_posix()}", future=True)
    # Remove portal_profiles if 0001 created it from live metadata, to simulate upgrading an existing 0008 DB
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS portal_profiles"))
    assert "portal_profiles" not in inspect(engine).get_table_names()

    command.upgrade(cfg, "0009_portal_profiles")
    insp = inspect(engine)
    assert "portal_profiles" in insp.get_table_names()
    col_names = {col["name"] for col in insp.get_columns("portal_profiles")}
    expected_cols = {
        "id",
        "created_at",
        "updated_at",
        "site_key",
        "display_name",
        "category",
        "tier",
        "portal_url",
        "profile_setup_url",
        "connection_state",
        "supports_assisted_fill",
        "resume_document_id",
        "profile_snapshot_hash",
        "connected_at",
        "disconnected_at",
        "last_verified_at",
        "notes",
    }
    assert expected_cols <= col_names
    fks = insp.get_foreign_keys("portal_profiles")
    assert any(fk["referred_table"] == "documents" and fk["constrained_columns"] == ["resume_document_id"] for fk in fks)
    uniques = insp.get_unique_constraints("portal_profiles")
    assert any(u["column_names"] == ["site_key"] for u in uniques)

    # Verify ORM model compatibility
    with Session(engine) as session:
        assert session.execute(select(PortalProfile)).all() == []

    # Downgrade -> 0008 drops portal_profiles; upgrade -> head restores it
    command.downgrade(cfg, "0008_tier4_offer_documents")
    assert "portal_profiles" not in inspect(engine).get_table_names()

    command.upgrade(cfg, "head")
    assert "portal_profiles" in inspect(engine).get_table_names()


def test_alembic_upgrade_preserves_existing_daily_logger(tmp_path):
    db_path = tmp_path / "logging_check.db"
    log_path = tmp_path / "daily_test.log"
    logger_name = f"job_agent.daily.test_logger_{id(tmp_path)}"
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(handler)

    try:
        logger.info("START daily_run")
        cfg = _alembic_cfg(db_path)
        command.upgrade(cfg, "head")
        assert logger.disabled is False
        logger.info("DONE daily_run")
    finally:
        handler.flush()
        handler.close()
        logger.removeHandler(handler)

    contents = log_path.read_text(encoding="utf-8")
    assert "START daily_run" in contents
    assert "DONE daily_run" in contents


def test_seed_portal_profiles_catalog_and_idempotency(tmp_path):
    db_path = tmp_path / "seed_portals.db"
    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    metadata.create_all(engine)
    resume_doc_id = _seed_candidate_and_resume(engine)

    first = seed_portal_profiles(engine)
    assert first["inserted"] == len(PORTAL_CATALOG)
    assert first["total"] == len(PORTAL_CATALOG)

    india = list_portal_profiles(engine, category="india_portal")
    aiml = list_portal_profiles(engine, category="aiml_board")
    company = list_portal_profiles(engine, category="company_career")
    assert len(india) == 20
    assert len(aiml) == 13
    assert len(company) >= 23
    assert all(p["connection_state"] == "disconnected" for p in india + aiml + company)
    assert all(p["resume_document_id"] == resume_doc_id for p in india + aiml + company)

    # Connect one portal, then re-seed: connected state and timestamp must be preserved
    connected = connect_portal_profile("naukri", engine=engine, state="connected")
    second = seed_portal_profiles(engine)
    assert second["inserted"] == 0
    assert second["existing"] == len(PORTAL_CATALOG)
    assert second["total"] == len(PORTAL_CATALOG)

    naukri = get_portal_profile("naukri", engine)
    assert naukri is not None
    assert naukri["connection_state"] == "connected"
    assert naukri["connected_at"] == connected["connected_at"]


def test_connect_setup_opened_and_disconnect_audit_and_links(tmp_path):
    db_path = tmp_path / "connect_portals.db"
    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    metadata.create_all(engine)
    resume_doc_id = _seed_candidate_and_resume(engine)
    seed_portal_profiles(engine)
    expected_hash = compute_profile_snapshot_hash(engine)
    assert len(expected_hash) == 64

    opened = connect_portal_profile("linkedin", engine=engine, state="setup_opened", notes="Opened setup tab")
    assert opened["connection_state"] == "setup_opened"
    assert opened["resume_document_id"] == resume_doc_id
    assert opened["profile_snapshot_hash"] == expected_hash
    assert opened["connected_at"] is None
    assert opened["last_verified_at"] is not None

    connected = connect_portal_profile("linkedin", engine=engine, state="connected", notes="Profile confirmed")
    assert connected["connection_state"] == "connected"
    assert connected["connected_at"] is not None
    assert connected["disconnected_at"] is None

    connected_list = list_portal_profiles(engine, connection_state="connected")
    assert [p["site_key"] for p in connected_list] == ["linkedin"]

    disconnected = disconnect_portal_profile("linkedin", engine=engine, notes="User disconnected")
    assert disconnected["connection_state"] == "disconnected"
    assert disconnected["disconnected_at"] is not None
    assert disconnected["notes"] == "User disconnected"

    audit_t = metadata.tables["audit_log"]
    with engine.connect() as conn:
        actions = conn.execute(
            select(audit_t.c.action, audit_t.c.entity_id)
            .where(audit_t.c.entity_type == "portal_profile")
            .order_by(audit_t.c.id)
        ).all()
    assert ("portal_profile_setup_opened", "linkedin") in actions
    assert ("portal_profile_connected", "linkedin") in actions
    assert ("portal_profile_disconnected", "linkedin") in actions

    # Invalid inputs rejected
    for bad_call in (
        lambda: connect_portal_profile("nonexistent_site", engine=engine),
        lambda: connect_portal_profile("linkedin", engine=engine, state="invalid_state"),
        lambda: disconnect_portal_profile("nonexistent_site", engine=engine),
        lambda: list_portal_profiles(engine, category="invalid_cat"),
        lambda: list_portal_profiles(engine, connection_state="invalid_state"),
    ):
        try:
            bad_call()
        except PortalRegistryError:
            pass
        else:
            raise AssertionError("Expected PortalRegistryError")


def test_zero_credential_storage_invariant():
    forbidden = ("password", "cookie", "token", "secret", "auth")
    cols = {col.name.lower() for col in metadata.tables["portal_profiles"].columns}
    for col in cols:
        for word in forbidden:
            assert word not in col, f"Forbidden credential word {word!r} found in column {col!r}"

    for entry in PORTAL_CATALOG:
        for key, val in entry.items():
            key_lower = str(key).lower()
            val_lower = str(val).lower()
            for word in forbidden:
                assert word not in key_lower, f"Forbidden word {word!r} in catalog key {key!r}"
                assert word not in val_lower, f"Forbidden word {word!r} in catalog value {val!r} ({entry['site_key']})"


def test_purge_unverified_and_offdomain_data_preserves_base_and_is_repeatable(tmp_path):
    db_path = tmp_path / "purge_test.db"
    engine = make_engine(f"sqlite:///{db_path.as_posix()}")
    metadata.create_all(engine)

    # Create filesystem fixtures inside tmp_path
    cover_dir = tmp_path / "data" / "cover_letters"
    custom_dir = tmp_path / "data" / "custom_cvs" / "1_v1"
    inputs_dir = tmp_path / "inputs"
    cover_dir.mkdir(parents=True)
    custom_dir.mkdir(parents=True)
    inputs_dir.mkdir(parents=True)

    cl_txt = cover_dir / "job_1_cv_2.txt"
    cl_json = cover_dir / "job_1_cv_2.verification.json"
    cl_txt.write_text("cover letter", encoding="utf-8")
    cl_json.write_text("{}", encoding="utf-8")
    base_cv_file = custom_dir / "Abhishek_Sharma_Base_Base.pdf"
    base_cv_file.write_bytes(b"%PDF-1.4")
    resume_file = inputs_dir / "Abhishek Sharma Resume.pdf"
    resume_file.write_bytes(b"%PDF-1.4")

    docs_t = metadata.tables["documents"]
    pf_t = metadata.tables["profile_fields"]
    fb_t = metadata.tables["fact_bank"]
    cvs_t = metadata.tables["cvs"]
    rf_t = metadata.tables["role_families"]
    ab_t = metadata.tables["answer_bank"]
    settings_t = metadata.tables["settings"]
    sources_t = metadata.tables["sources"]
    jobs_t = metadata.tables["jobs"]
    apps_t = metadata.tables["applications"]
    app_events_t = metadata.tables["application_events"]

    with engine.begin() as conn:
        # Preserved documents 1..3 (resume + base docx/pdf)
        res_doc_id = conn.execute(
            insert(docs_t).values(kind="resume_source", filename="Abhishek Sharma Resume.pdf", storage_path="inputs/Abhishek Sharma Resume.pdf", checksum="r" * 64)
        ).inserted_primary_key[0]
        base_docx_id = conn.execute(
            insert(docs_t).values(kind="custom_cv_docx", filename="Base.docx", storage_path="data/custom_cvs/1_v1/Abhishek_Sharma_Base_Base.docx")
        ).inserted_primary_key[0]
        base_pdf_id = conn.execute(
            insert(docs_t).values(kind="custom_cv_pdf", filename="Base.pdf", storage_path="data/custom_cvs/1_v1/Abhishek_Sharma_Base_Base.pdf")
        ).inserted_primary_key[0]

        conn.execute(
            insert(pf_t),
            [
                {"field_key": "full_name", "value_json": "Abhishek Sharma", "verification_state": "confirmed"},
                {"field_key": "location", "value_json": "Faridabad, Haryana, India", "verification_state": "confirmed"},
                {"field_key": "graduation_year", "value_json": 2026, "verification_state": "confirmed"},
            ],
        )
        conn.execute(
            insert(fb_t).values(
                category="resume_fact",
                statement="AI/ML Engineer using Python, FastAPI, PyTorch, RAG, LangChain",
                source_text="AI/ML Engineer using Python, FastAPI, PyTorch, RAG, LangChain",
                fact_status="verified",
                evidence_document_id=res_doc_id,
                verification_state="confirmed",
            )
        )
        base_cv_id = conn.execute(
            insert(cvs_t).values(
                document_id=base_docx_id,
                label="Base AI/ML",
                version=1,
                structured_content_json={"_exports": {"docx_document_id": base_docx_id, "pdf_document_id": base_pdf_id}},
                approval_status="approved",
            )
        ).inserted_primary_key[0]
        conn.execute(
            insert(rf_t).values(name="AI/ML Engineer", description="ML", enabled=True, base_cv_id=base_cv_id)
        )
        conn.execute(
            insert(ab_t).values(question_fingerprint="q" * 64, question="Notice period?", category="profile_required", verification_state="pending")
        )
        conn.execute(insert(settings_t).values(key="auto_mode.enabled", value_json=False, scope="local"))

        # Sources: Arbeitnow, stale browser remoteok.com, clean API Remotive
        arb_id = conn.execute(
            insert(sources_t).values(name="Arbeitnow", kind="api", base_url="https://www.arbeitnow.com/api/job-board-api", enabled=True, health="healthy", jobs_found=1)
        ).inserted_primary_key[0]
        stale_browser_id = conn.execute(
            insert(sources_t).values(name="remoteok.com", kind="browser", base_url="https://remoteok.com/api", enabled=True, health="healthy", jobs_found=1)
        ).inserted_primary_key[0]
        clean_api_id = conn.execute(
            insert(sources_t).values(name="Remotive", kind="api", base_url="https://remotive.com/api/remote-jobs", enabled=True, health="healthy", jobs_found=2)
        ).inserted_primary_key[0]

        # Polluted jobs + 1 valid in-domain job from clean API
        arb_job_id = conn.execute(
            insert(jobs_t).values(source_id=arb_id, external_id="arb1", title="GTM Academy (AI x Greentech)", description="Sales GTM", location_json={"display": "Berlin"}, status="open")
        ).inserted_primary_key[0]
        stale_job_id = conn.execute(
            insert(jobs_t).values(source_id=stale_browser_id, external_id="rok1", title="Senior Staff Engineer", description="10+ years", location_json={"display": "US Only"}, status="open")
        ).inserted_primary_key[0]
        offdomain_clean_src_job_id = conn.execute(
            insert(jobs_t).values(source_id=clean_api_id, external_id="rem_bad", title="Business Development Manager", description="B2B sales", location_json={"display": "Remote"}, status="open")
        ).inserted_primary_key[0]
        valid_job_id = conn.execute(
            insert(jobs_t).values(source_id=clean_api_id, external_id="rem_good", title="Junior AI/ML Engineer", description="Python, PyTorch, RAG, LangChain entry-level role.", location_json={"display": "Bengaluru, India"}, status="open")
        ).inserted_primary_key[0]

        # Polluted job CV, application, application_event, cover_letter document
        job_cv_id = conn.execute(
            insert(cvs_t).values(label="Tailored", version=1, source_cv_id=base_cv_id, job_id=arb_job_id, approval_status="pending approval")
        ).inserted_primary_key[0]
        cl_doc_id = conn.execute(
            insert(docs_t).values(
                kind="cover_letter",
                filename="job_1_cv_2.txt",
                storage_path="data/cover_letters/job_1_cv_2.txt",
                extracted_text_ref="data/cover_letters/job_1_cv_2.verification.json",
            )
        ).inserted_primary_key[0]
        app_id = conn.execute(
            insert(apps_t).values(job_id=arb_job_id, status="draft", cv_id=None, cover_letter_document_id=cl_doc_id)
        ).inserted_primary_key[0]
        conn.execute(
            insert(app_events_t).values(application_id=app_id, event_type="prepared_for_review", details_json={"cv_id": job_cv_id})
        )

    first = purge_unverified_and_offdomain_data(engine, root_dir=tmp_path, delete_files=True)
    assert first["jobs_deleted"] == 3  # arb + stale_browser + offdomain_clean_src
    assert first["cvs_deleted"] == 1
    assert first["applications_deleted"] == 1
    assert first["application_events_deleted"] == 1
    assert first["documents_deleted"] == 1
    assert first["files_deleted"] == 2
    assert first["sources_disabled"] == 1
    assert first["sources_deleted"] == 1
    assert first["preserved"] == {
        "profile_fields": 3,
        "fact_bank": 1,
        "role_families": 1,
        "cvs": 1,
        "documents": 3,
        "answer_bank": 1,
        "settings": 1,
    }

    assert not cl_txt.exists()
    assert not cl_json.exists()
    assert base_cv_file.exists()
    assert resume_file.exists()

    with engine.connect() as conn:
        remaining_jobs = conn.execute(select(jobs_t.c.id)).scalars().all()
        assert remaining_jobs == [valid_job_id]
        arb_enabled = conn.execute(select(sources_t.c.enabled).where(sources_t.c.id == arb_id)).scalar_one()
        assert arb_enabled is False
        assert conn.execute(select(sources_t.c.id).where(sources_t.c.id == stale_browser_id)).first() is None
        assert offdomain_clean_src_job_id not in remaining_jobs
        assert stale_job_id not in remaining_jobs

    # Repeatability check (idempotent on second run)
    second = purge_unverified_and_offdomain_data(engine, root_dir=tmp_path, delete_files=True)
    assert second["jobs_deleted"] == 0
    assert second["cvs_deleted"] == 0
    assert second["applications_deleted"] == 0
    assert second["application_events_deleted"] == 0
    assert second["documents_deleted"] == 0
    assert second["files_deleted"] == 0
    assert second["sources_disabled"] == 0
    assert second["sources_deleted"] == 0
    assert second["preserved"] == first["preserved"]
