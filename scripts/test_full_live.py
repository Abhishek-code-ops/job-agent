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

    routes = [
        "/",
        "/jobs",
        "/sources",
        "/companies",
        "/applications",
        "/cvs",
        "/inbox",
        "/networking",
        "/freelance",
        "/interviews",
        "/career",
        "/offers",
        "/analytics",
        "/calendar",
        "/settings",
        "/approvals",
        "/profile",
        "/manual",
    ]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            page_errors: list[str] = []
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            hz = page.request.get("http://127.0.0.1:8766/healthz")
            assert hz.status == 200
            print("HEALTHZ:", hz.json(), flush=True)

            for path in routes:
                resp = page.goto(f"http://127.0.0.1:8766{path}", wait_until="domcontentloaded")
                assert resp is not None and resp.status == 200, f"{path} -> {resp}"
                print(f"OK {path:15s} -> {resp.status} | {page.title()}", flush=True)

            # Verify interactive tab click on /applications
            page.goto("http://127.0.0.1:8766/applications", wait_until="domcontentloaded")
            page.locator('button[data-tab-group="applications"][data-tab="assisted"]').click()
            assert "active" in (page.locator('section[data-panel="assisted"]').get_attribute("class") or "")
            page.screenshot(path=str(shots / "full_live_applications_assisted.png"), full_page=True)
            print("OK /applications [tab=assisted] -> full_live_applications_assisted.png", flush=True)

            assert not page_errors, f"JS errors observed: {page_errors}"
            print("ALL 18 ROUTES + /healthz + TABS PASSED WITH 0 JS ERRORS", flush=True)
            browser.close()
    finally:
        srv.should_exit = True
        t.join(timeout=3)


if __name__ == "__main__":
    main()
