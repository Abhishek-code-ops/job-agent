from __future__ import annotations

from urllib.parse import urlparse

from .ashby import AshbyFiller
from .base import FillResult, PlatformFiller
from .greenhouse import GreenhouseFiller
from .lever import LeverFiller
from .profile import VerifiedProfile, load_verified_profile
from .workable import WorkableFiller


def detect_platform(url: str) -> str | None:
    host = urlparse(url).netloc.lower()
    if "greenhouse.io" in host:
        return "greenhouse"
    if "lever.co" in host:
        return "lever"
    if "ashbyhq.com" in host:
        return "ashby"
    if "workable.com" in host:
        return "workable"
    return None


def get_filler(platform_or_url: str) -> PlatformFiller:
    key = detect_platform(platform_or_url) or platform_or_url.lower().strip()
    mapping: dict[str, type[PlatformFiller]] = {
        "greenhouse": GreenhouseFiller,
        "lever": LeverFiller,
        "ashby": AshbyFiller,
        "workable": WorkableFiller,
    }
    if key not in mapping:
        raise ValueError(f"Unsupported ATS platform: {platform_or_url}")
    return mapping[key]()


__all__ = [
    "AshbyFiller",
    "FillResult",
    "GreenhouseFiller",
    "LeverFiller",
    "PlatformFiller",
    "VerifiedProfile",
    "WorkableFiller",
    "detect_platform",
    "get_filler",
    "load_verified_profile",
]
