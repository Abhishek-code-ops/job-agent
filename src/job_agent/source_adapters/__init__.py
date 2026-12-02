"""Isolated, read-only adapters for permitted public job sources.

Each adapter module exposes the same ``fetch(country, category, app_id, api_key)``
entry point and returns the normalized dictionaries consumed by
``job_agent.sources.fetch_aggregator``.  No adapter logs in, submits an
application, or bypasses a site's access controls.
"""
from __future__ import annotations

from . import himalayas, remoteok, remotive, weworkremotely

ADAPTERS = {
    module.NAME: module
    for module in (remoteok, weworkremotely, remotive, himalayas)
}

__all__ = ["ADAPTERS", "himalayas", "remoteok", "remotive", "weworkremotely"]
