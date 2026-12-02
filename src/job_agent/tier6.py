"""Local reliability controls: task queue, health report and verified backups."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import insert, select, update, func

from .config import ROOT
from .db import make_engine, metadata
from .tier2 import _audit


def compare_monthly_cost(local_kwh: float, electricity_rate: float, cloud_monthly: float, currency: str):
    values = (local_kwh, electricity_rate, cloud_monthly)
    if any(float(x) < 0 for x in values): raise ValueError("cost inputs must be non-negative")
    local = round(float(local_kwh) * float(electricity_rate), 2)
    cloud = round(float(cloud_monthly), 2)
    if not currency.strip(): raise ValueError("currency is required")
    return {"local_electricity_monthly": local, "cloud_monthly": cloud, "local_minus_cloud": round(local-cloud, 2),
        "currency": currency.strip().upper(), "basis": "all price inputs supplied by the user; excludes hardware, tax, storage, domain and support"}


@contextmanager
def _queue_lock(engine):
    database = engine.url.database
    if not database or database == ":memory:":
        yield
        return
    lock_path = Path(database).resolve().with_suffix(Path(database).suffix + ".task-lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0: lock.write(b"0"); lock.flush()
            lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try: yield
            finally:
                lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


class TaskQueue:
    """SQLite-backed single-worker queue using existing task_runs and file lock."""
    def __init__(self, engine=None): self.engine = engine or make_engine()

    def enqueue(self, task_type: str, payload: dict, idempotency_key: str):
        if not task_type.strip() or not idempotency_key.strip(): raise ValueError("task_type and idempotency_key are required")
        table = metadata.tables["task_runs"]
        with _queue_lock(self.engine), self.engine.begin() as conn:
            existing = conn.execute(select(table.c.id).where(table.c.idempotency_key == idempotency_key)).scalar_one_or_none()
            if existing is not None: return {"id": existing, "deduplicated": True}
            row_id = conn.execute(insert(table).values(task_type=task_type, status="queued", idempotency_key=idempotency_key, input_json=payload, result_json=None)).inserted_primary_key[0]
        _audit(self.engine, "task_enqueued", "task_run", row_id, details={"task_type": task_type})
        return {"id": row_id, "deduplicated": False}

    def cancel(self, task_id: int):
        table = metadata.tables["task_runs"]
        with _queue_lock(self.engine), self.engine.begin() as conn:
            result = conn.execute(update(table).where(table.c.id == task_id, table.c.status == "queued").values(status="cancelled", finished_at=datetime.now(timezone.utc)))
        if result.rowcount != 1: return False
        _audit(self.engine, "task_cancelled", "task_run", task_id)
        return True

    def status(self, task_id: int | None = None):
        table = metadata.tables["task_runs"]; query = select(table).order_by(table.c.id.desc())
        if task_id is not None: query = query.where(table.c.id == task_id)
        with self.engine.connect() as conn: return [dict(x) for x in conn.execute(query).mappings()]

    def run_once(self, handlers: dict):
        table = metadata.tables["task_runs"]
        with _queue_lock(self.engine), self.engine.begin() as conn:
            row = conn.execute(select(table).where(table.c.status == "queued").order_by(table.c.id).limit(1)).mappings().first()
            if not row: return {"status": "idle"}
            conn.execute(update(table).where(table.c.id == row["id"], table.c.status == "queued").values(status="running", started_at=datetime.now(timezone.utc)))
        handler = handlers.get(row["task_type"])
        try:
            if handler is None: raise ValueError(f"No handler registered for task type: {row['task_type']}")
            result = handler(row["input_json"] or {})
            with self.engine.begin() as conn:
                conn.execute(update(table).where(table.c.id == row["id"], table.c.status == "running").values(status="succeeded", finished_at=datetime.now(timezone.utc), result_json=result))
            _audit(self.engine, "task_finished", "task_run", row["id"], details={"task_type": row["task_type"], "status": "succeeded"})
            return {"id": row["id"], "status": "succeeded", "result": result}
        except Exception as exc:
            with self.engine.begin() as conn:
                conn.execute(update(table).where(table.c.id == row["id"], table.c.status == "running").values(status="failed", finished_at=datetime.now(timezone.utc), error_code=type(exc).__name__))
            _audit(self.engine, "task_finished", "task_run", row["id"], outcome="failed", details={"task_type": row["task_type"], "error_type": type(exc).__name__})
            return {"id": row["id"], "status": "failed", "error": type(exc).__name__}


def health_report(engine=None, *, audit=True):
    engine = engine or make_engine(); url = engine.url
    with engine.connect() as conn:
        integrity = conn.exec_driver_sql("PRAGMA quick_check").scalar_one() if url.get_backend_name() == "sqlite" else "unsupported backend"
        t = metadata.tables["task_runs"]
        counts = {status: count for status, count in conn.execute(select(t.c.status, func.count(t.c.id)).group_by(t.c.status)).all()}
    db_path = Path(url.database) if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:" else None
    report = {"status": "healthy" if integrity == "ok" else "degraded", "database_integrity": integrity, "task_counts": counts,
        "database_size_bytes": db_path.stat().st_size if db_path and db_path.exists() else None, "generated_at": datetime.now(timezone.utc).isoformat()}
    if audit: _audit(engine, "health_report_generated", "system", None, outcome=report["status"], details={"task_counts": counts, "database_integrity": integrity})
    return report


def _dpapi(data: bytes, decrypt=False):
    if os.name != "nt": raise RuntimeError("DPAPI backup encryption is supported on Windows only")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    destination = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt.CryptProtectData.argtypes = [ctypes.POINTER(Blob), wintypes.LPCWSTR, ctypes.POINTER(Blob), wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(Blob)]
    crypt.CryptUnprotectData.argtypes = [ctypes.POINTER(Blob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(Blob), wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(Blob)]
    crypt.CryptProtectData.restype = wintypes.BOOL
    crypt.CryptUnprotectData.restype = wintypes.BOOL
    kernel.LocalFree.restype = ctypes.c_void_p
    if decrypt:
        ok = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(destination))
    else:
        ok = crypt.CryptProtectData(ctypes.byref(source), "Local Job Agent database backup", None, None, None, 0x1, ctypes.byref(destination))
    if not ok: raise OSError(ctypes.get_last_error(), "Windows DPAPI operation failed")
    try: return ctypes.string_at(destination.pbData, destination.cbData)
    finally: kernel.LocalFree(destination.pbData)


def _manifest_path(path: Path): return Path(str(path) + ".manifest.json")


def backup_database(engine=None, output: str | Path | None = None):
    engine = engine or make_engine(); url = engine.url
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:": raise ValueError("verified backups currently require a file-backed SQLite database")
    source = Path(url.database).resolve()
    if not source.exists(): raise FileNotFoundError(source)
    destination = Path(output) if output else ROOT / "data" / "backups" / f"job_agent_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.sqlite.dpapi"
    destination = destination.resolve(); manifest = _manifest_path(destination)
    if destination.exists() or manifest.exists(): raise FileExistsError("backup target or manifest already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(suffix=".sqlite", dir=destination.parent); os.close(fd)
    try:
        src = sqlite3.connect(source); dst = sqlite3.connect(temp_name)
        try: src.backup(dst)
        finally: dst.close(); src.close()
        plain = Path(temp_name).read_bytes(); encrypted = _dpapi(plain)
        destination.write_bytes(encrypted)
        record = {"format": "sqlite-dpapi-v1", "created_at": datetime.now(timezone.utc).isoformat(), "sha256": hashlib.sha256(encrypted).hexdigest(), "size_bytes": len(encrypted), "protection": "Windows DPAPI current user"}
        manifest.write_text(json.dumps(record, indent=2), encoding="utf-8")
    except Exception:
        destination.unlink(missing_ok=True); manifest.unlink(missing_ok=True); raise
    finally: Path(temp_name).unlink(missing_ok=True)
    _audit(engine, "database_backup_created", "backup", None, details={"sha256": record["sha256"], "size_bytes": record["size_bytes"]})
    return {"path": str(destination), "manifest": str(manifest), "sha256": record["sha256"], "encrypted": True}


def verify_backup(path: str | Path, engine=None):
    source = Path(path); manifest_path = _manifest_path(source)
    record = json.loads(manifest_path.read_text(encoding="utf-8"))
    encrypted = source.read_bytes()
    digest = hashlib.sha256(encrypted).hexdigest()
    if digest != record.get("sha256") or len(encrypted) != record.get("size_bytes"): raise ValueError("backup checksum or size does not match its manifest")
    plain = _dpapi(encrypted, decrypt=True)
    fd, name = tempfile.mkstemp(suffix=".sqlite"); os.close(fd)
    try:
        Path(name).write_bytes(plain)
        conn = sqlite3.connect(name)
        try: integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally: conn.close()
    finally: Path(name).unlink(missing_ok=True)
    if integrity != "ok": raise ValueError(f"backup SQLite integrity check failed: {integrity}")
    result = {"valid": True, "sha256": digest, "database_integrity": integrity, "protection": record["protection"]}
    if engine is not None: _audit(engine, "database_backup_verified", "backup", None, details={"sha256": digest, "integrity": integrity})
    return result


def restore_backup(path: str | Path, destination: str | Path, engine=None):
    engine = engine or make_engine(); target = Path(destination).resolve()
    if target.exists(): raise FileExistsError("restore destination already exists; choose a new path")
    verification = verify_backup(path, engine)
    encrypted = Path(path).read_bytes(); plain = _dpapi(encrypted, decrypt=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".restore.tmp")
    try:
        temp.write_bytes(plain)
        conn = sqlite3.connect(temp)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok": raise ValueError("restored database failed integrity check")
        finally: conn.close()
        temp.replace(target)
    finally: temp.unlink(missing_ok=True)
    _audit(engine, "database_backup_restored", "backup", None, details={"sha256": verification["sha256"], "destination_name": target.name})
    return {"path": str(target), "verified": True, "sha256": verification["sha256"]}


def cloud_worker_allowed(platform: str, action: str, *, cookies_present=False, private_data=False, explicitly_approved=False):
    platform = platform.strip().lower()
    allowed = {"greenhouse", "lever", "ashby", "workable"}
    if action != "auto-submit" or platform not in allowed or cookies_present or private_data or not explicitly_approved:
        return {"allowed": False, "reason": "Cloud execution is disabled unless a supported platform, explicit approval, and public-only non-cookie data are confirmed."}
    return {"allowed": False, "reason": "No cloud worker is deployed or enabled in this local-only build."}
