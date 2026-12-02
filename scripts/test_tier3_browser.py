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

    cfg = uvicorn.Config(app, host="127.0.0.1", port=8769, log_level="warning")
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(40):
        if srv.started:
            break
        time.sleep(0.2)
    if not srv.started:
        raise RuntimeError("uvicorn failed to start on 127.0.0.1:8769")

    pages_and_tabs = [
        ("/freelance", "freelance", ["projects", "proposals", "tracking", "revenue"]),
        ("/career", "career", ["gaps", "roadmap", "github"]),
    ]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 860})

            for path, group, tabs in pages_and_tabs:
                resp = page.goto(f"http://127.0.0.1:8769{path}", wait_until="domcontentloaded")
                assert resp is not None and resp.status == 200, f"{path} failed: {resp}"
                for tab_name in tabs:
                    btn = page.locator(f'button[data-tab-group="{group}"][data-tab="{tab_name}"]')
                    btn.click()
                    panel = page.locator(f'section[data-panel-group="{group}"][data-panel="{tab_name}"]')
                    assert "active" in (panel.get_attribute("class") or ""), f"{group}/{tab_name} did not activate"
                    shot_path = shots / f"tier3_{group}_{tab_name}.png"
                    page.screenshot(path=str(shot_path), full_page=True)
                    print(f"PASS {path} [tab={tab_name}] -> {shot_path.name}", flush=True)

            # Loading and error states
            resp_load = page.goto("http://127.0.0.1:8769/freelance?state=loading", wait_until="domcontentloaded")
            assert resp_load is not None and resp_load.status == 200
            assert page.locator("#loading-banner").is_visible()
            page.screenshot(path=str(shots / "tier3_loading.png"), full_page=True)
            print("PASS /freelance?state=loading -> tier3_loading.png", flush=True)

            resp_err = page.goto("http://127.0.0.1:8769/career?state=error", wait_until="domcontentloaded")
            assert resp_err is not None and resp_err.status == 200
            assert page.locator(".error-state").is_visible()
            page.screenshot(path=str(shots / "tier3_error.png"), full_page=True)
            print("PASS /career?state=error -> tier3_error.png", flush=True)

            browser.close()
    finally:
        srv.should_exit = True
        t.join(timeout=3)


if __name__ == "__main__":
    main()
