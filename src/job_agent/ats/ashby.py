from __future__ import annotations

from typing import Any

from .base import FillResult, PlatformFiller
from .profile import VerifiedProfile


class AshbyFiller(PlatformFiller):
    platform_name = "ashby"

    def open_application_form(self, page: Any) -> None:
        apply_btn = page.locator("button:has-text('Apply for this Job'), a:has-text('Apply for this Job')").first
        try:
            if apply_btn.count() > 0 and apply_btn.is_visible():
                apply_btn.click()
                page.wait_for_timeout(1200)
        except Exception:
            pass

    def fill_platform_form(self, page: Any, profile: VerifiedProfile, result: FillResult) -> None:
        self.fill_if_present(
            page,
            ["input[name='_systemfield_name']", "input[aria-label*='Name' i]", "input[placeholder*='Type here' i]"],
            profile.full_name,
            "full_name",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='_systemfield_email']", "input[type='email']", "input[aria-label*='Email' i]"],
            profile.email,
            "email",
            result,
        )
        self.fill_if_present(
            page,
            ["input[type='tel']", "input[aria-label*='Phone' i]"],
            profile.phone,
            "phone",
            result,
        )
        self.upload_resume_if_present(
            page,
            ["input[type='file']"],
            profile,
            result,
        )
        self.fill_if_present(
            page,
            ["input[aria-label*='LinkedIn' i]", "input[name*='linkedin' i]"],
            profile.linkedin_url,
            "linkedin_url",
            result,
        )
        self.fill_if_present(
            page,
            ["input[aria-label*='GitHub' i]", "input[name*='github' i]"],
            profile.github_url,
            "github_url",
            result,
        )
        self.collect_unanswered_questions(
            page,
            "form label, [class*='ashby-application-form-field'] label",
            result,
        )
