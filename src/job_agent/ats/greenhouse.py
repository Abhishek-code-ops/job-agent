from __future__ import annotations

from typing import Any

from .base import FillResult, PlatformFiller
from .profile import VerifiedProfile


class GreenhouseFiller(PlatformFiller):
    platform_name = "greenhouse"

    def open_application_form(self, page: Any) -> None:
        apply_btn = page.locator("a:has-text('Apply for this job'), button:has-text('Apply')").first
        try:
            if apply_btn.count() > 0 and apply_btn.is_visible():
                apply_btn.click()
                page.wait_for_timeout(1000)
        except Exception:
            pass

    def fill_platform_form(self, page: Any, profile: VerifiedProfile, result: FillResult) -> None:
        self.fill_if_present(
            page,
            ["input#first_name", "input[name='first_name']", "input[autocomplete='given-name']"],
            profile.first_name,
            "first_name",
            result,
        )
        self.fill_if_present(
            page,
            ["input#last_name", "input[name='last_name']", "input[autocomplete='family-name']"],
            profile.last_name,
            "last_name",
            result,
        )
        self.fill_if_present(
            page,
            ["input#email", "input[name='email']", "input[type='email']"],
            profile.email,
            "email",
            result,
        )
        self.fill_if_present(
            page,
            ["input#phone", "input[name='phone']", "input[type='tel']"],
            profile.phone,
            "phone",
            result,
        )
        self.upload_resume_if_present(
            page,
            ["input#resume", "input[type='file'][name*='resume']", "input[type='file']"],
            profile,
            result,
        )
        self.fill_if_present(
            page,
            ["input[name*='linkedin' i]", "input[aria-label*='LinkedIn' i]"],
            profile.linkedin_url,
            "linkedin_url",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name*='github' i]", "input[aria-label*='GitHub' i]"],
            profile.github_url,
            "github_url",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name*='website' i]", "input[aria-label*='Website' i]"],
            profile.website_url,
            "website_url",
            result,
        )
        self.collect_unanswered_questions(
            page,
            "#application_form .field label, form .field label, form label",
            result,
        )
