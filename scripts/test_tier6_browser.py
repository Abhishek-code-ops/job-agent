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

    cfg = uvicorn.Config(app, host="127.0.0.1", port=8772, log_level="warning")
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(40):
        if srv.started:
            break
        time.sleep(0.2)
    if not srv.started:
        raise RuntimeError("uvicorn failed to start on 127.0.0.1:8772")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 860})

            hz_resp = page.request.get("http://127.0.0.1:8772/healthz")
            assert hz_resp.status == 200
            hz_json = hz_resp.json()
            assert hz_json["status"] == "healthy"
            print("PASS /healthz ->", hz_json["status"], hz_json["database_integrity"], flush=True)

            resp = page.goto("http://127.0.0.1:8772/settings", wait_until="domcontentloaded")
            assert resp is not None and resp.status == 200
            for tab_name in ("health", "deploy", "audit", "stop"):
                btn = page.locator(f'button[data-tab-group="settings"][data-tab="{tab_name}"]')
                btn.click()
                panel = page.locator(f'section[data-panel-group="settings"][data-panel="{tab_name}"]')
                assert "active" in (panel.get_attribute("class") or ""), f"settings/{tab_name} did not activate"
                shot_path = shots / f"tier6_settings_{tab_name}.png"
                page.screenshot(path=str(shot_path), full_page=True)
                print(f"PASS /settings [tab={tab_name}] -> {shot_path.name}", flush=True)

            # Test hosting cost calculator on deploy tab
            resp_cost = page.goto(
                "http://127.0.0.1:8772/settings?tab=deploy&local_kwh=12&electricity_rate=8&cloud_monthly=500&currency=INR",
                wait_until="domcontentloaded",
            )
            assert resp_cost is not None and resp_cost.status == 200
            assert "96.0 INR" in page.content()
            page.screenshot(path=str(shots / "tier6_settings_deploy_cost.png"), full_page=True)
            print("PASS /settings?tab=deploy&cost -> tier6_settings_deploy_cost.png", flush=True)

            # Loading and error states
            resp_load = page.goto("http://127.0.0.1:8772/settings?state=loading", wait_until="domcontentloaded")
            assert resp_load is not None and resp_load.status == 200
            assert page.locator("#loading-banner").is_visible()
            page.screenshot(path=str(shots / "tier6_loading.png"), full_page=True)
            print("PASS /settings?state=loading -> tier6_loading.png", flush=True)

            resp_err = page.goto("http://127.0.0.1:8772/settings?state=error", wait_until="domcontentloaded")
            assert resp_err is not None and resp_err.status == 200
            assert page.locator(".error-state").is_visible()
            page.screenshot(path=str(shots / "tier6_error.png"), full_page=True)
            print("PASS /settings?state=error -> tier6_error.png", flush=True)

            browser.close()
    finally:
        srv.should_exit = True
        t.join(timeout=3)


if __name__ == "__main__":
    main()
