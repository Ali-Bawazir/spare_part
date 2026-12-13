#!/usr/bin/env python3
"""Attachment flows — a browser check of the consolidated uploader.

Drives the pages that show attachments, uploads a file through each
profile and checks that the attachment really appears (and can be made
primary and deleted again).

    python scripts/ui_attachments_check.py --base-url http://127.0.0.1:8765 \\
        --username manager --password demo123
"""
from __future__ import annotations

import argparse
import io
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

from PIL import Image


def _png_bytes(color="orange") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), color).save(buf, format="PNG")
    return buf.getvalue()


# name, path, how the upload is triggered, does the page offer set-primary
CASES = [
    ("machine", "/machines/3/", "button", False),
    ("spare-part", "/stock/1/", "button", True),
    ("purchase-request", "/procurement/pr/35/", "change", False),
    ("purchase-order", "/procurement/purchase-orders/30/", "change", False),
    ("work-order", "/work-orders/59/", "form", False),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--username", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--out", default=".devtools-screenshots/attachments")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    upload_path = "/tmp/mms_attachment_check.png"
    pathlib.Path(upload_path).write_bytes(_png_bytes())

    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(f"{base}/accounts/login/")
        page.fill("input[name=username]", args.username)
        page.fill("input[name=password]", args.password)
        page.click("button[type=submit]")
        page.wait_for_load_state("networkidle")

        for name, path, trigger, has_primary in CASES:
            errors.clear()
            page.goto(f"{base}{path}", wait_until="networkidle")
            page.wait_for_timeout(500)

            before = page.locator(".attachment-item").count()
            file_input = page.locator("input[type=file][id^=attachment-file-input], #wo-attachment-file").first
            if file_input.count() == 0:
                results.append({"page": name, "status": "no file input on the page"})
                continue

            if trigger == "button":
                file_input.set_input_files(upload_path)
                page.locator("button[data-action=upload]").first.click()
            elif trigger == "change":
                file_input.set_input_files(upload_path)
            else:  # a real form
                file_input.set_input_files(upload_path)
                page.locator("#attachment-upload-form button[type=submit]").first.click()
                page.wait_for_timeout(1200)
            page.wait_for_timeout(1800)

            after = page.locator(".attachment-item").count()
            ok = after > before
            entry = {
                "page": name,
                "before": before,
                "after": after,
                "uploaded": ok,
                "page_errors": errors[:3],
            }

            if ok and has_primary:
                page.locator("[data-mms-action=set-primary]").first.click()
                page.wait_for_timeout(1200)
                entry["set_primary"] = page.locator(".mms-attachment-primary").count() > 0

            if ok and page.locator("[data-mms-action=delete]").count():
                page.on("dialog", lambda d: d.accept())
                page.locator("[data-mms-action=delete]").first.click()
                page.wait_for_timeout(1500)
                entry["deleted_back_to"] = page.locator(".attachment-item").count()

            page.screenshot(path=str(out / f"{name}.png"))
            results.append(entry)

        browser.close()

    print(json.dumps(results, indent=2))
    failed = [r for r in results if r.get("status") == "no file input on the page" or not r.get("uploaded")]
    print("RESULT:", "PASS" if not failed else "FAIL")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
