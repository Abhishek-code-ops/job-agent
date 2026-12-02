from __future__ import annotations

from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import uvicorn
from playwright.sync_api import sync_playwright

from job_agent.dashboard import app


def main() -> None:
    shots = ROOT / "data" / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)

    cfg = uvicorn.Config(app, host="127.0.0.1", port=8766, log_level="warning")
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(40):
        if srv.started:
            break
        time.sleep(0.2)
    if not srv.started:
        raise RuntimeError("uvicorn failed to start on 127.0.0.1:8766")

    pages = [
        ("/", "today"),
        ("/jobs", "jobs"),
        ("/sources", "sources"),
        ("/companies", "companies"),
        ("/applications", "applications"),
        ("/cvs", "cvs"),
        ("/inbox", "inbox"),
        ("/networking", "networking"),
        ("/freelance", "freelance"),
        ("/interviews", "interviews"),
        ("/career", "career"),
        ("/offers", "offers"),
        ("/analytics", "analytics"),
        ("/calendar", "calendar"),
        ("/settings", "settings"),
        ("/approvals", "approvals"),
        ("/profile", "profile"),
        ("/manual", "manual"),
        ("/notifications", "notifications"),
    ]

    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            page.on(
                "console",
                lambda msg: console_errors.append(f"{page.url}: {msg.text}")
                if msg.type == "error"
                else None,
            )
            page.on("pageerror", lambda err: page_errors.append(f"{page.url}: {err}"))
            page.on(
                "response",
                lambda resp: bad_responses.append(f"{resp.status} {resp.url}")
                if resp.status >= 400 and "favicon" not in resp.url
                else None,
            )

            for path, name in pages:
                resp = page.goto(f"http://127.0.0.1:8766{path}", wait_until="domcontentloaded")
                status = resp.status if resp else 0
                assert status == 200, f"{path} returned {status}"

                # Click every tab on the page
                tab_btns = page.locator("button.tab-btn")
                tab_count = tab_btns.count()
                for i in range(tab_count):
                    btn = tab_btns.nth(i)
                    tab_key = btn.get_attribute("data-tab")
                    group = btn.get_attribute("data-tab-group")
                    btn.click()
                    panel = page.locator(f'section[data-panel-group="{group}"][data-panel="{tab_key}"]')
                    assert "active" in (panel.get_attribute("class") or ""), f"{path} tab {tab_key} failed to activate"

                # Reset to first tab for clean page screenshot
                if tab_count > 0:
                    tab_btns.nth(0).click()

                shot_path = shots / f"audit_{name}.png"
                page.screenshot(path=str(shot_path), full_page=True)
                print(f"OK {path:15s} status={status} tabs={tab_count} shot={shot_path.name}", flush=True)

            # Interactive filter test on /jobs
            page.goto("http://127.0.0.1:8766/jobs", wait_until="domcontentloaded")
            page.locator('input[name="q"]').first.fill("Python")
            page.locator('form button[type="submit"]').first.click()
            page.wait_for_load_state("domcontentloaded")
            assert "q=Python" in page.url
            print("OK /jobs filter submit ->", page.url, flush=True)

            # Interactive cost compare test on /settings
            page.goto("http://127.0.0.1:8766/settings?tab=deploy", wait_until="domcontentloaded")
            page.locator('input[name="local_kwh"]').fill("15")
            page.locator('input[name="electricity_rate"]').fill("8")
            page.locator('input[name="cloud_monthly"]').fill("500")
            page.locator('form[action="/settings"] button[type="submit"]').click()
            page.wait_for_load_state("domcontentloaded")
            assert "120.0 INR" in page.content()
            print("OK /settings cost compare submit -> 120.0 INR", flush=True)

            # Interactive error handling check on /career invalid GitHub URL
            page.goto("http://127.0.0.1:8766/career?tab=github", wait_until="domcontentloaded")
            page.locator('input[name="github_url"]').fill("https://example.com/not-github")
            page.locator('form[action="/career"] button[type="submit"]').click()
            page.wait_for_load_state("domcontentloaded")
            assert page.locator(".error-state").is_visible()
            print("OK /career invalid URL -> error-state visible", flush=True)

            print("CONSOLE_ERRORS:", console_errors, flush=True)
            print("PAGE_ERRORS:", page_errors, flush=True)
            print("BAD_RESPONSES:", bad_responses, flush=True)
            browser.close()
    finally:
        srv.should_exit = True
        t.join(timeout=3)


if __name__ == "__main__":
    main()
