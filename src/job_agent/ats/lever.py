from __future__ import annotations

from typing import Any

from .base import FillResult, PlatformFiller
from .profile import VerifiedProfile


class LeverFiller(PlatformFiller):
    platform_name = "lever"

    def open_application_form(self, page: Any) -> None:
        apply_btn = page.locator("a.postings-btn:has-text('Apply'), a:has-text('Apply for this job')").first
        try:
            if apply_btn.count() > 0 and apply_btn.is_visible():
                apply_btn.click()
                page.wait_for_timeout(1000)
        except Exception:
            pass

    def fill_platform_form(self, page: Any, profile: VerifiedProfile, result: FillResult) -> None:
        self.fill_if_present(
            page,
            ["input[name='name']", "input[placeholder*='Full name' i]"],
            profile.full_name,
            "full_name",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='email']", "input[type='email']"],
            profile.email,
            "email",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='phone']", "input[type='tel']"],
            profile.phone,
            "phone",
            result,
        )
        self._fill_location_autocomplete(page, profile.location, result)
        self.upload_resume_if_present(
            page,
            ["input[name='resume']", "input[type='file']"],
            profile,
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='urls[LinkedIn]']", "input[name*='linkedin' i]"],
            profile.linkedin_url,
            "linkedin_url",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='urls[GitHub]']", "input[name*='github' i]"],
            profile.github_url,
            "github_url",
            result,
        )
        self.fill_if_present(
            page,
            ["input[name='urls[Portfolio]']", "input[name='urls[Other]']"],
            profile.website_url,
            "website_url",
            result,
        )
        self.collect_unanswered_questions(
            page,
            ".application-question .application-label, form label",
            result,
        )

    def _fill_location_autocomplete(self, page: Any, location: str, result: FillResult) -> bool:
        if not location:
            return False
        for sel in ("#location-input", "input.location-input", "input[name='location']", "input[placeholder*='Location' i]"):
            loc = page.locator(sel).first
            try:
                if loc.count() == 0 or not loc.is_visible():
                    continue
                loc.click()
                loc.fill("")
                loc.type(location, delay=40)
                opt = page.locator(".dropdown-results .dropdown-location, #location-0").first
                opt.wait_for(state="visible", timeout=3500)
                selected_text = opt.inner_text().strip()
                opt.click()
                page.wait_for_timeout(300)
                val = loc.input_value().strip()
                valid = bool(loc.evaluate("el => el.checkValidity()"))
                if val and valid:
                    result.filled_fields["location"] = val or selected_text
                    return True
            except Exception:
                continue
        return False
