from __future__ import annotations

from typing import Any

from .base import FillResult, PlatformFiller
from .profile import VerifiedProfile


class WorkableFiller(PlatformFiller):
    platform_name = "workable"

    def open_application_form(self, page: Any) -> None:
        apply_btn = page.locator("a:has-text('Apply for this job'), button:has-text('Apply for this job')").first
        try:
            if apply_btn.count() > 0 and apply_btn.is_visible():
                apply_btn.click()
                page.wait_for_timeout(1200)
        except Exception:
            pass

    def fill_platform_form(self, page: Any, profile: VerifiedProfile, result: FillResult) -> None:
        self.fill_if_present(
            page,
            ["input[name='firstname']", "input[data-ui='firstname']", "input[autocomplete='given-name']"],
            profile.first_name,
            "first_name",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='lastname']", "input[data-ui='lastname']", "input[autocomplete='family-name']"],
            profile.last_name,
            "last_name",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='email']", "input[data-ui='email']", "input[type='email']"],
            profile.email,
            "email",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='phone']", "input[data-ui='phone']", "input[type='tel']"],
            profile.phone,
            "phone",
            result,
        )
        self.upload_resume_if_present(
            page,
            ["input[type='file'][data-ui='resume']", "input[type='file']"],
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
        self.collect_unanswered_questions(
            page,
            "form label, [data-ui='question'] label",
            result,
        )
