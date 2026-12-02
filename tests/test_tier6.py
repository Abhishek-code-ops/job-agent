import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, insert, select

from job_agent.db import metadata
from job_agent import security, tier6


@pytest.fixture
def engine(tmp_path):
    path = tmp_path / "t6.sqlite"
    e = create_engine(f"sqlite:///{path.as_posix()}", future=True)
    metadata.create_all(e)
    return e


def test_cost_estimate_uses_only_user_supplied_inputs():
    result = tier6.compare_monthly_cost(120, 7.5, 900, "INR")
    assert result["local_electricity_monthly"] == 900 and result["local_minus_cloud"] == 0 and result["currency"] == "INR"
    with pytest.raises(ValueError): tier6.compare_monthly_cost(-1, 7.5, 900, "INR")


def test_task_queue_deduplicates_runs_cancels_and_isolates_failure(engine):
    queue = tier6.TaskQueue(engine)
    one = queue.enqueue("echo", {"value": 3}, "daily:one")
    assert queue.enqueue("echo", {"value": 9}, "daily:one") == {"id": one["id"], "deduplicated": True}
    result = queue.run_once({"echo": lambda payload: payload})
    assert result["status"] == "succeeded" and result["result"] == {"value": 3}
    failed = queue.enqueue("bad", {}, "daily:bad")
    assert queue.run_once({})["status"] == "failed"
    assert queue.status(failed["id"])[0]["error_code"] == "ValueError"
    cancelled = queue.enqueue("echo", {}, "daily:cancel")
    assert queue.cancel(cancelled["id"]) and queue.status(cancelled["id"])[0]["status"] == "cancelled"
    assert tier6.health_report(engine)["database_integrity"] == "ok"


def test_dpapi_encrypted_backup_verification_and_non_overwrite_restore(engine, tmp_path):
    source = Path(engine.url.database)
    with engine.begin() as conn: conn.execute(insert(metadata.tables["jobs"]).values(title="Backup sentinel", status="open"))
    backup = tmp_path / "daily.sqlite.dpapi"
    result = tier6.backup_database(engine, backup)
    assert result["encrypted"] and backup.exists() and Path(str(backup) + ".manifest.json").exists()
    assert tier6.verify_backup(backup, engine)["valid"]
    target = tmp_path / "restored.sqlite"
    restored = tier6.restore_backup(backup, target, engine)
    assert restored["verified"]
    with sqlite3.connect(target) as conn:
        assert conn.execute("SELECT title FROM jobs").fetchone()[0] == "Backup sentinel"
    with pytest.raises(FileExistsError): tier6.restore_backup(backup, target, engine)
    content = bytearray(backup.read_bytes()); content[-1] ^= 0xFF; backup.write_bytes(content)
    with pytest.raises(ValueError, match="checksum"):
        tier6.verify_backup(backup, engine)


def test_local_token_expiry_revoke_roles_rate_limit_and_auth_recovery(tmp_path, engine):
    path = tmp_path / "tokens.json"; now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    owner = security.issue_token("owner", 2, now=now, path=path, engine=engine)
    viewer = security.issue_token("viewer", 2, now=now, path=path, engine=engine)
    assert security.auth_required(path)
    assert security.authenticate(owner["token_id"], owner["token"], method="POST", state_path=path, route_path="/approvals") == "owner"
    assert security.authenticate(viewer["token_id"], viewer["token"], method="POST", state_path=path, route_path="/calendar/add") is None
    assert security.authenticate(owner["token_id"], owner["token"], now=now+timedelta(days=3), state_path=path) is None
    security.revoke_token(owner["token_id"], now=now, path=path, engine=engine)
    assert security.authenticate(owner["token_id"], owner["token"], state_path=path) is None
    assert security.list_tokens(now=now, path=path)[0]["status"] == "revoked"
    assert security.rate_limit_allowed("test-identity", limit=2, now=100)
    assert security.rate_limit_allowed("test-identity", limit=2, now=101)
    assert not security.rate_limit_allowed("test-identity", limit=2, now=102)
    assert "replacement token" in security.security_status(path)["recovery"]


def test_cloud_worker_fails_closed_and_sqlite_backup_dpapi_is_user_scoped():
    assert tier6.cloud_worker_allowed("greenhouse", "auto-submit", explicitly_approved=True)["allowed"] is False
    assert tier6.cloud_worker_allowed("unsupported", "auto-submit", explicitly_approved=True)["allowed"] is False
    if __import__("os").name != "nt":
        with pytest.raises(RuntimeError): tier6._dpapi(b"test")
    else:
        secret = b"personal backup sentinel"
        ciphertext = tier6._dpapi(secret)
        assert ciphertext != secret and tier6._dpapi(ciphertext, decrypt=True) == secret


