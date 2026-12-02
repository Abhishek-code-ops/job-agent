from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any

from .profile import VerifiedProfile

BLOCKER_TEXT_PATTERNS = (
    r"verify you are human",
    r"i'm not a robot",
    r"two-factor",
    r"2fa",
    r"verification code",
    r"authenticator",
    r"sign in to continue",
    r"log in to apply",
)

BLOCKER_HTML_PATTERNS = (
    r"<div[^>]*class=['\"][^'\"]*(?:g-recaptcha(?!-badge)|h-captcha|cf-turnstile)[^>]*>(?![^<]*invisible)",
    r"iframe[^>]+(?:recaptcha/api2/bframe|hcaptcha\.com/captcha|challenges\.cloudflare\.com)",
)

CONFIRMATION_PATTERNS = (
    r"thank you for applying",
    r"thanks for applying",
    r"application (?:has been )?(?:submitted|received)",
    r"we have received your application",
    r"your application was submitted",
    r"application confirmation",
)

CONFIRMATION_ID_RE = re.compile(
    r"(?:confirmation|reference|application)\s*(?:id|number|code|#)\s*[:#]?\s*([A-Za-z0-9-]{4,32})",
    re.IGNORECASE,
)

SENSITIVE_KEYWORDS = (
    "salary",
    "compensation",
    "pay",
    "work authorization",
    "authorized to work",
    "visa",
    "sponsorship",
    "citizen",
    "gender",
    "race",
    "ethnicity",
    "veteran",
    "disability",
    "hispanic",
    "latino",
    "pronoun",
    "sexual orientation",
    "demographic",
    "criminal",
    "conviction",
    "background check",
    "agree",
    "consent",
    "privacy policy",
)


@dataclass
class FillResult:
    platform: str
    url: str
    status: str  # ready_for_review | manual action required | applied | unconfirmed | error
    filled_fields: dict[str, str] = field(default_factory=dict)
    needs_my_answer: list[str] = field(default_factory=list)
    screenshot_path: str | None = None
    confirmation_text: str | None = None
    confirmation_id: str | None = None
    blocker_reason: str | None = None
    error: str | None = None


def detect_blocker(page: Any) -> str | None:
    """Return a human-readable blocker reason if a visible CAPTCHA challenge, login wall, or MFA is present."""
    try:
        html = page.content().lower()
    except Exception:
        html = ""
    try:
        body_text = page.inner_text("body").lower()
    except Exception:
        body_text = ""

    if hasattr(page, "evaluate"):
        try:
            visible_captcha = page.evaluate(
                """() => {
                    const els = document.querySelectorAll('.g-recaptcha:not(.g-recaptcha-badge), .h-captcha, .cf-turnstile');
                    for (const el of els) {
                        if (el.getAttribute('data-size') === 'invisible') continue;
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) return el.className || el.id || 'captcha';
                    }
                    const frames = document.querySelectorAll("iframe[src*='recaptcha/api2/bframe'], iframe[src*='challenges.cloudflare.com']");
                    for (const f of frames) {
                        const r = f.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) return 'captcha-challenge-frame';
                    }
                    return null;
                }"""
            )
            if visible_captcha:
                return f"Detected visible CAPTCHA widget ({visible_captcha})"
        except Exception:
            pass
    else:
        for pattern in BLOCKER_HTML_PATTERNS:
            m = re.search(pattern, html)
            if m:
                snippet = html[m.start() : m.start() + 180]
                if "invisible" in snippet:
                    continue
                return f"Detected CAPTCHA widget matching '{pattern}'"

    for pattern in BLOCKER_TEXT_PATTERNS:
        if re.search(pattern, body_text):
            return f"Detected blocker matching '{pattern}'"

    try:
        if page.locator("input[type='password']").count() > 0:
            return "Detected login wall (password input present)"
    except Exception:
        pass
    return None


POST_SUBMIT_ERROR_PATTERNS = (
    r"captcha(?: verification)? failed",
    r"please complete the captcha",
    r"security check failed",
    r"unable to submit",
    r"submission failed",
    r"error submitting",
    r"something went wrong",
    r"please try again",
)


def detect_post_submit_error(page: Any) -> str | None:
    """Detect post-submit challenge or validation/submission error text on the page."""
    blocker = detect_blocker(page)
    if blocker:
        return blocker
    try:
        body_text = page.inner_text("body").lower()
    except Exception:
        return None
    for pattern in POST_SUBMIT_ERROR_PATTERNS:
        if re.search(pattern, body_text):
            return f"Post-submit error or challenge matching '{pattern}'"
    return None


def apply_post_submit_outcome(page: Any, result: FillResult) -> FillResult:
    """Evaluate the page once after an approved submit click; never retries automatically."""
    challenge_or_err = detect_post_submit_error(page)
    if challenge_or_err:
        result.status = "manual action required"
        result.blocker_reason = challenge_or_err
        return result

    confirmed, conf_text, conf_id = detect_confirmation(page)
    if confirmed:
        result.status = "applied"
        result.confirmation_text = conf_text
        result.confirmation_id = conf_id
    else:
        result.status = "unconfirmed"
    return result


def detect_confirmation(page: Any) -> tuple[bool, str | None, str | None]:
    """Check if the page shows a real application confirmation. Returns (confirmed, text, id)."""
    try:
        body_text = page.inner_text("body")
    except Exception:
        return False, None, None

    lowered = body_text.lower()
    for pattern in CONFIRMATION_PATTERNS:
        match = re.search(pattern, lowered)
        if match:
            id_match = CONFIRMATION_ID_RE.search(body_text)
            conf_id = id_match.group(1) if id_match else None
            snippet = body_text[max(0, match.start() - 40) : match.end() + 120].strip()
            return True, snippet, conf_id
    return False, None, None


def is_sensitive_question(label: str) -> bool:
    lowered = label.lower()
    return any(kw in lowered for kw in SENSITIVE_KEYWORDS)


class PlatformFiller:
    """Base Playwright form filler for public ATS application forms."""

    platform_name: str = "base"

    def run(
        self,
        url: str,
        profile: VerifiedProfile,
        screenshot_dir: Path,
        *,
        approved: bool = False,
        headless: bool = True,
        timeout_ms: int = 25000,
        engine=None,
    ) -> FillResult:
        from playwright.sync_api import sync_playwright
        from ..db import make_engine
        from ..tier2 import _audit

        audit_engine = engine or make_engine()
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        shot_path = screenshot_dir / f"{self.platform_name}_{stamp}.png"

        result = FillResult(platform=self.platform_name, url=url, status="error")
        _audit(audit_engine, "form_fill_started", "ats_application", None, details={"platform": self.platform_name})
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context()
            page = context.new_page()
            page.set_default_timeout(timeout_ms)
            page.set_default_navigation_timeout(timeout_ms)
            try:
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                self.open_application_form(page)

                blocker = detect_blocker(page)
                if blocker:
                    page.screenshot(path=str(shot_path), full_page=True)
                    result.status = "manual action required"
                    result.blocker_reason = blocker
                    result.screenshot_path = str(shot_path)
                    _audit(audit_engine, "form_fill_blocked", "ats_application", None, outcome="manual_action_required", details={"platform": self.platform_name, "blocker": type(blocker).__name__})
                    return result

                self.fill_platform_form(page, profile, result)
                _audit(audit_engine, "form_filled", "ats_application", None, outcome="ready_for_review", details={"platform": self.platform_name, "field_count": len(result.filled_fields)})

                page.screenshot(path=str(shot_path), full_page=True)
                result.screenshot_path = str(shot_path)

                if not approved:
                    result.status = "ready_for_review"
                    return result

                _audit(audit_engine, "application_submission_started", "ats_application", None, outcome="approved", details={"platform": self.platform_name})
                self.submit_form(page)
                page.wait_for_timeout(2000)

                apply_post_submit_outcome(page, result)
                _audit(audit_engine, "application_submitted", "ats_application", None, outcome=result.status, details={"platform": self.platform_name, "confirmation_detected": result.status == "applied"})
                return result
            except Exception as exc:
                result.status = "error"
                result.error = str(exc)
                try:
                    page.screenshot(path=str(shot_path), full_page=True)
                    result.screenshot_path = str(shot_path)
                except Exception:
                    pass
                _audit(audit_engine, "form_fill_failed", "ats_application", None, outcome="failed", details={"platform": self.platform_name, "error_type": type(exc).__name__})
                return result
            finally:
                browser.close()

    def open_application_form(self, page: Any) -> None:
        """Navigate or click into the application form if it's behind an Apply button."""
        pass

    def fill_platform_form(self, page: Any, profile: VerifiedProfile, result: FillResult) -> None:
        raise NotImplementedError

    def submit_form(self, page: Any) -> None:
        submit_btn = page.locator("button[type='submit'], input[type='submit']").first
        submit_btn.click()

    def fill_if_present(
        self, page: Any, selectors: list[str], value: str, field_name: str, result: FillResult
    ) -> bool:
        if not value:
            return False
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if loc.count() > 0 and loc.is_visible():
                    loc.fill(value)
                    result.filled_fields[field_name] = value
                    return True
            except Exception:
                continue
        return False

    def upload_resume_if_present(
        self, page: Any, selectors: list[str], profile: VerifiedProfile, result: FillResult
    ) -> bool:
        if not profile.resume_path or not profile.resume_path.exists():
            return False
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if loc.count() > 0:
                    loc.set_input_files(str(profile.resume_path))
                    result.filled_fields["resume"] = str(profile.resume_path)
                    return True
            except Exception:
                continue
        return False

    def collect_unanswered_questions(
        self, page: Any, container_selector: str, result: FillResult
    ) -> None:
        """Scan visible form labels/questions and record any unanswered ones under needs_my_answer."""
        try:
            labels = page.locator(container_selector).all_inner_texts()
        except Exception:
            return
        seen = set(result.needs_my_answer)
        for raw in labels:
            text = " ".join(raw.split()).strip()
            if not text or len(text) > 220:
                continue
            lowered = text.lower()
            if any(
                k in lowered
                for k in (
                    "first name",
                    "last name",
                    "full name",
                    "email",
                    "phone",
                    "resume",
                    "cv",
                    "linkedin",
                    "github",
                    "portfolio",
                    "website",
                )
            ):
                continue
            if text not in seen:
                seen.add(text)
                result.needs_my_answer.append(text)
