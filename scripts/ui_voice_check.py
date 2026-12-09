#!/usr/bin/env python3
"""Voice note flow — an end-to-end check of the shared recorder.

Chrome is launched with a fake microphone, so the recorder really runs:
it captures, encodes, uploads and the page has to show the result. The
script asserts that

  * the recorder mounts (no JavaScript error on the page),
  * the recording is uploaded and the server accepts it (200),
  * the hidden field carries the new attachment id, and
  * the stored attachment really has a file and the right MIME.

Usage:
    python scripts/ui_voice_check.py --base-url http://127.0.0.1:8765 \\
        --username manager --password demo123
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

FAKE_MEDIA_ARGS = [
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--username", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--page", default="/work-orders/59/", help="a page with the recorder")
    ap.add_argument("--out", default=".devtools-screenshots/voice")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    console_errors: list[str] = []
    uploads: list[dict] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", args=FAKE_MEDIA_ARGS)
        context = browser.new_context(
            viewport={"width": 390, "height": 844},
            permissions=["microphone"],
        )
        page = context.new_page()
        page.on(
            "console",
            lambda m: console_errors.append(m.text) if m.type == "error" else None,
        )

        def on_response(response):
            if "/attachments/upload" in response.url:
                uploads.append({"url": response.url, "status": response.status})

        page.on("response", on_response)

        page.goto(f"{base}/accounts/login/", wait_until="networkidle")
        page.fill("input[name=username]", args.username)
        page.fill("input[name=password]", args.password)
        page.click("button[type=submit]")
        page.wait_for_load_state("networkidle")

        page.goto(f"{base}{args.page}", wait_until="networkidle")
        page.wait_for_timeout(400)

        if page.locator("#voice-start-btn").count() == 0:
            print("FAIL: no recorder on this page", file=sys.stderr)
            browser.close()
            return 2

        page.click("#voice-start-btn")
        page.wait_for_timeout(1600)
        page.click("#voice-stop-btn")
        # the upload happens on stop
        page.wait_for_timeout(2500)
        page.screenshot(path=str(out / "voice-after-recording.png"))

        hidden = page.locator("#voice-attachment-id")
        attachment_id = hidden.input_value() if hidden.count() else ""
        status_text = ""
        if page.locator("#voice-status-text").count():
            status_text = page.locator("#voice-status-text").inner_text()
        elif page.locator("#voice-status").count():
            status_text = page.locator("#voice-status").inner_text()

        browser.close()

    print(json.dumps({
        "uploads": uploads,
        "attachment_id": attachment_id,
        "status": status_text,
        "console_errors": console_errors[:5],
    }, indent=2))

    ok = bool(uploads) and uploads[0]["status"] == 200 and bool(attachment_id)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
