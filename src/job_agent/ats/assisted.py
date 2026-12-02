from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
from urllib.parse import urlparse

from .base import FillResult, detect_blocker, detect_confirmation
from .profile import VerifiedProfile, _resolve_db_path

SUPPORTED_ASSISTED_SITES = (
    "naukri",
    "indeed",
    "foundit",
    "wellfound",
    "internshala",
    "linkedin",
    "company",
)

DEFAULT_DAILY_CAP = 10
LINKEDIN_DAILY_CAP = 5


@dataclass(frozen=True)
class AssistedFillSettings:
    cdp_url: str = "http://127.0.0.1:9333"
    linkedin_enabled: bool = False  # OFF by default
    daily_cap_default: int = DEFAULT_DAILY_CAP
    daily_cap_linkedin: int = LINKEDIN_DAILY_CAP
    typing_delay_ms: int = 45


def normalize_site_key(url: str) -> str:
    host = urlparse(url).netloc.lower()
    for site in ("naukri", "indeed", "foundit", "wellfound", "internshala", "linkedin"):
        if site in host:
            return site
    return "company"


def load_assisted_settings(database_url: str | None = None) -> AssistedFillSettings:
    db_path = _resolve_db_path(database_url)
    if not db_path.exists():
        return AssistedFillSettings()

    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT key, value_json FROM settings WHERE key IN (?, ?, ?)",
            (
                "assisted_fill.linkedin_enabled",
                "assisted_fill.daily_cap_default",
                "assisted_fill.daily_cap_linkedin",
            ),
        ).fetchall()
        vals: dict[str, Any] = {}
        for k, v in rows:
            try:
                vals[k] = json.loads(v) if v is not None else None
            except (TypeError, json.JSONDecodeError):
                vals[k] = v
        return AssistedFillSettings(
            linkedin_enabled=bool(vals.get("assisted_fill.linkedin_enabled", False)),
            daily_cap_default=int(vals.get("assisted_fill.daily_cap_default", DEFAULT_DAILY_CAP)),
            daily_cap_linkedin=int(vals.get("assisted_fill.daily_cap_linkedin", LINKEDIN_DAILY_CAP)),
        )
    finally:
        conn.close()


def get_daily_assisted_count(site_key: str, database_url: str | None = None) -> int:
    db_path = _resolve_db_path(database_url)
    if not db_path.exists():
        return 0
    today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) FROM audit_log
            WHERE action IN (?, ?) AND entity_type = ? AND entity_id = ?
              AND occurred_at >= ?
            """,
            ("assisted_fill", "form_filled", "ats_site", site_key, f"{today_prefix} 00:00:00"),
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def record_assisted_fill_event(
    site_key: str, url: str, outcome: str, database_url: str | None = None
) -> None:
    db_path = _resolve_db_path(database_url)
    if not db_path.exists():
        raise RuntimeError("Initialize the local database before Assisted Fill so the action can be audited")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO audit_log (actor, action, entity_type, entity_id, occurred_at, outcome, details_redacted_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "assisted_fill",
                {"ready_for_review": "form_filled", "started": "form_fill_started",
                 "blocked": "form_fill_blocked", "failed": "form_fill_failed"}.get(outcome, "form_fill_attempted"),
                "ats_site",
                site_key,
                now_str,
                outcome,
                json.dumps({"host": urlparse(url).hostname}),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def ensure_assisted_chrome(cdp_url: str = "http://127.0.0.1:9333") -> bool:
    """Return True if Chrome CDP is reachable, launching scripts/launch_assisted_chrome.bat if needed."""
    import subprocess
    import time
    import urllib.request

    version_url = f"{cdp_url.rstrip('/')}/json/version"
    try:
        with urllib.request.urlopen(version_url, timeout=1.5) as resp:
            if resp.status == 200:
                return True
    except Exception:
        pass

    bat_path = Path(__file__).resolve().parents[3] / "scripts" / "launch_assisted_chrome.bat"
    if not bat_path.exists():
        return False
    subprocess.Popen(
        ["cmd", "/c", str(bat_path)],
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(16):
        time.sleep(0.5)
        try:
            with urllib.request.urlopen(version_url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            continue
    return False


class AssistedFiller:
    """Attach to user's already-open Chrome via CDP (127.0.0.1:9222), fill verified fields, highlight unknowns, and STOP."""

    def __init__(self, settings: AssistedFillSettings | None = None):
        self.settings = settings or AssistedFillSettings()

    def fill_current_page(
        self,
        profile: VerifiedProfile,
        *,
        tailored_resume_path: Path | None = None,
        database_url: str | None = None,
        screenshot_dir: Path | None = None,
    ) -> FillResult:
        from playwright.sync_api import sync_playwright

        result = FillResult(platform="assisted", url="", status="error")
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(self.settings.cdp_url, timeout=10_000)
            if not browser.contexts or not browser.contexts[0].pages:
                result.error = "No open Chrome tab found on CDP 127.0.0.1:9222"
                return result

            pages = [
                pg
                for pg in browser.contexts[0].pages
                if pg.url.startswith(("http://", "https://"))
            ]
            page = pages[-1] if pages else browser.contexts[0].pages[-1]
            page.set_default_timeout(10_000)
            url = page.url
            result.url = url
            site_key = normalize_site_key(url)
            result.platform = f"assisted:{site_key}"
            record_assisted_fill_event(site_key, url, "started", database_url=database_url)

            if site_key == "linkedin" and not self.settings.linkedin_enabled:
                result.status = "manual action required"
                result.blocker_reason = "LinkedIn Assisted Fill is OFF by default in settings."
                record_assisted_fill_event(site_key, url, "blocked", database_url=database_url)
                return result

            cap = (
                self.settings.daily_cap_linkedin
                if site_key == "linkedin"
                else self.settings.daily_cap_default
            )
            used = get_daily_assisted_count(site_key, database_url=database_url)
            if used >= cap:
                result.status = "manual action required"
                result.blocker_reason = f"Daily cap reached for {site_key} ({used}/{cap})."
                record_assisted_fill_event(site_key, url, "blocked", database_url=database_url)
                return result

            blocker = detect_blocker(page)
            if blocker:
                result.status = "manual action required"
                result.blocker_reason = blocker
                record_assisted_fill_event(site_key, url, "blocked", database_url=database_url)
                return result

            self._fill_human_paced(page, profile, tailored_resume_path, result)
            self._highlight_unanswered(page, result)
            record_assisted_fill_event(site_key, url, "ready_for_review", database_url=database_url)

            if screenshot_dir is not None:
                screenshot_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                shot = screenshot_dir / f"assisted_{site_key}_{stamp}.png"
                page.screenshot(path=str(shot), full_page=True)
                result.screenshot_path = str(shot)

            # NEVER click Submit, Apply, Send, or final Next.
            result.status = "ready_for_review"
            return result

    def open_and_fill_url(
        self,
        url: str,
        profile: VerifiedProfile,
        *,
        tailored_resume_path: Path | None = None,
        database_url: str | None = None,
        screenshot_dir: Path | None = None,
    ) -> FillResult:
        """Ensure Assisted Chrome is running, open url in a new tab, and fill verified fields."""
        from playwright.sync_api import sync_playwright

        if not ensure_assisted_chrome(self.settings.cdp_url):
            return FillResult(
                platform="assisted",
                url=url,
                status="error",
                error=f"Assisted Chrome CDP is not reachable at {self.settings.cdp_url}. Run scripts/launch_assisted_chrome.bat.",
            )
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(self.settings.cdp_url, timeout=10_000)
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.new_page()
            page.set_default_timeout(15_000)
            page.goto(url, wait_until="domcontentloaded")
        return self.fill_current_page(
            profile,
            tailored_resume_path=tailored_resume_path,
            database_url=database_url,
            screenshot_dir=screenshot_dir,
        )

    def read_confirmation_only(self) -> tuple[bool, str | None, str | None]:
        """Read-only check of confirmation text on the currently open Chrome tab after user submits."""
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(self.settings.cdp_url, timeout=10_000)
            if not browser.contexts or not browser.contexts[0].pages:
                return False, None, None
            pages = [
                pg
                for pg in browser.contexts[0].pages
                if pg.url.startswith(("http://", "https://"))
            ]
            page = pages[-1] if pages else browser.contexts[0].pages[-1]
            return detect_confirmation(page)

    def _type_human(self, locator: Any, value: str) -> None:
        locator.click()
        locator.fill("")
        locator.type(value, delay=self.settings.typing_delay_ms)

    def _fill_human_paced(
        self,
        page: Any,
        profile: VerifiedProfile,
        tailored_resume_path: Path | None,
        result: FillResult,
    ) -> None:
        field_map = [
            ("full_name", profile.full_name, ["input[name*='name' i]", "input[placeholder*='Full name' i]"]),
            ("first_name", profile.first_name, ["input[name*='first' i]", "input[autocomplete='given-name']"]),
            ("last_name", profile.last_name, ["input[name*='last' i]", "input[autocomplete='family-name']"]),
            ("email", profile.email, ["input[type='email']", "input[name*='email' i]"]),
            ("phone", profile.phone, ["input[type='tel']", "input[name*='phone' i]", "input[name*='mobile' i]"]),
            ("location", profile.location, ["input[name*='location' i]", "input[name*='city' i]"]),
            ("linkedin_url", profile.linkedin_url, ["input[name*='linkedin' i]"]),
            ("github_url", profile.github_url, ["input[name*='github' i]"]),
            ("website_url", profile.website_url, ["input[name*='website' i]", "input[name*='portfolio' i]"]),
        ]
        for key, val, selectors in field_map:
            if not val:
                continue
            for sel in selectors:
                loc = page.locator(sel).first
                try:
                    if loc.count() > 0 and loc.is_visible():
                        self._type_human(loc, val)
                        page.wait_for_timeout(300)
                        result.filled_fields[key] = val
                        break
                except Exception:
                    continue

        resume = tailored_resume_path if tailored_resume_path and tailored_resume_path.exists() else profile.resume_path
        if resume and resume.exists():
            file_loc = page.locator("input[type='file']").first
            try:
                if file_loc.count() > 0:
                    file_loc.set_input_files(str(resume))
                    result.filled_fields["resume"] = str(resume)
            except Exception:
                pass

    def _highlight_unanswered(self, page: Any, result: FillResult) -> None:
        """Highlight empty required/visible inputs on the page and record them in needs_my_answer."""
        try:
            empty_labels = page.evaluate(
                """() => {
                    const out = [];
                    const inputs = document.querySelectorAll('input, textarea, select');
                    for (const el of inputs) {
                        if (el.type === 'hidden' || el.type === 'submit' || el.type === 'button' || el.type === 'file') continue;
                        const rect = el.getBoundingClientRect();
                        if (rect.width === 0 || rect.height === 0) continue;
                        const val = (el.value || '').trim();
                        if (!val) {
                            el.style.outline = '3px solid #f59e0b';
                            el.style.backgroundColor = '#fef3c7';
                            const label = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || el.id || 'Unnamed field';
                            out.push(label.trim());
                        }
                    }
                    return out;
                }"""
            )
            seen = set(result.needs_my_answer)
            for item in empty_labels or []:
                if item and item not in seen:
                    seen.add(item)
                    result.needs_my_answer.append(item)
        except Exception:
            pass
