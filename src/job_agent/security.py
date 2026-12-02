"""Single-user dashboard tokens, role checks and per-process request limits."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import insert

from .config import ROOT
from .db import make_engine, metadata

ROLES = {"owner", "operator", "viewer"}
_rate_lock = threading.Lock()
_rate_windows: dict[str, list[float]] = {}


def _state_path(path=None):
    return Path(path) if path else ROOT / "data" / "security_tokens.json"


def _read(path=None):
    target = _state_path(path)
    if not target.exists(): return {"auth_required": False, "tokens": []}
    return json.loads(target.read_text(encoding="utf-8"))


def _write(value, path=None):
    target = _state_path(path); target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="security-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream: json.dump(value, stream, indent=2)
        os.replace(name, target)
    finally: Path(name).unlink(missing_ok=True)


def _audit(action, outcome, details, engine=None):
    engine = engine or make_engine(); table = metadata.tables["audit_log"]
    with engine.begin() as conn:
        conn.execute(insert(table).values(actor="local_user", action=action, entity_type="security", occurred_at=datetime.now(timezone.utc), outcome=outcome, details_redacted_json=details))


def auth_required(path=None): return bool(_read(path).get("auth_required"))


def issue_token(role="owner", expires_days=30, *, now=None, path=None, engine=None):
    if role not in ROLES: raise ValueError("role must be owner, operator, or viewer")
    if not 1 <= int(expires_days) <= 3650: raise ValueError("token expiry must be between 1 and 3650 days")
    now = now or datetime.now(timezone.utc)
    token_id, token = secrets.token_hex(8), secrets.token_urlsafe(32)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(token.encode(), salt=salt, n=2**14, r=8, p=1)
    state = _read(path)
    state["auth_required"] = True
    state.setdefault("tokens", []).append({"id": token_id, "role": role, "salt": base64.b64encode(salt).decode(), "digest": base64.b64encode(digest).decode(), "created_at": now.astimezone(timezone.utc).isoformat(), "expires_at": (now + timedelta(days=int(expires_days))).astimezone(timezone.utc).isoformat(), "revoked_at": None})
    _write(state, path)
    _audit("security_token_issued", "success", {"token_id": token_id, "role": role}, engine)
    return {"token_id": token_id, "token": token, "role": role, "expires_at": state["tokens"][-1]["expires_at"]}


def list_tokens(*, now=None, path=None):
    now = now or datetime.now(timezone.utc); results = []
    for row in _read(path).get("tokens", []):
        status = "revoked" if row.get("revoked_at") else "expired" if datetime.fromisoformat(row["expires_at"]) <= now else "active"
        results.append({"id": row["id"], "role": row["role"], "created_at": row["created_at"], "expires_at": row["expires_at"], "status": status})
    return results


def revoke_token(token_id: str, *, now=None, path=None, engine=None):
    state = _read(path); row = next((x for x in state.get("tokens", []) if x["id"] == token_id), None)
    if not row: raise ValueError("token not found")
    if not row.get("revoked_at"):
        row["revoked_at"] = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(); _write(state, path)
        _audit("security_token_revoked", "success", {"token_id": token_id}, engine)
    return True


def authenticate(token_id: str, token: str, *, method="GET", now=None, state_path=None, route_path=""):
    state = _read(state_path); row = next((x for x in state.get("tokens", []) if x["id"] == token_id), None)
    now = now or datetime.now(timezone.utc)
    if not state.get("auth_required") or not row or row.get("revoked_at") or datetime.fromisoformat(row["expires_at"]) <= now: return None
    salt = base64.b64decode(row["salt"]); expected = base64.b64decode(row["digest"])
    actual = hashlib.scrypt(token.encode(), salt=salt, n=2**14, r=8, p=1)
    if not hmac.compare_digest(actual, expected): return None
    role = row["role"]
    if role == "viewer" and method.upper() not in {"GET", "HEAD", "OPTIONS"}: return None
    if role == "operator" and method.upper() not in {"GET", "HEAD", "OPTIONS"} and ("/approvals" in route_path or route_path.startswith("/settings")): return None
    return role


def rate_limit_allowed(identity: str, *, limit=60, window_seconds=60, now=None):
    if limit < 1 or window_seconds <= 0: raise ValueError("rate limit settings must be positive")
    now = time.monotonic() if now is None else now
    with _rate_lock:
        values = [x for x in _rate_windows.get(identity, []) if x > now-window_seconds]
        if len(values) >= limit:
            _rate_windows[identity] = values; return False
        values.append(now); _rate_windows[identity] = values
        return True


def security_status(path=None):
    return {"auth_required": auth_required(path), "tokens": list_tokens(path=path), "rate_limit": "60 requests per token per process-minute", "token_store": str(_state_path(path)), "recovery": "issue a replacement token with the local CLI if all tokens expire or are revoked"}


def record_security_event(action: str, outcome: str, details: dict | None = None, engine=None):
    _audit(action, outcome, details or {}, engine)
