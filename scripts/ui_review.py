#!/usr/bin/env python3
"""UI review harness — screenshots + layout facts for the key pages.

Used for the E1–E3 production review and for the E10 QA pass. It signs in
once, visits every page of the review set at a desktop and a phone
width, and records for each page:

* a screenshot (desktop and phone),
* the HTTP status and the page title,
* the console errors and failed requests,
* whether the page scrolls sideways (the classic "a wide table inside a
  card with overflow:hidden" bug — the data is simply unreachable),
* the elements that stick out past the viewport.

Usage:
    python scripts/ui_review.py --base-url http://127.0.0.1:8765 \\
        --username manager --password demo123 --out .devtools-screenshots/review
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

# The pages the review covers. `name` becomes the file name.
PAGES = [
    ("dashboard", "/"),
    ("workorder-list", "/work-orders/"),
    ("workorder-detail", "/work-orders/59/"),
    ("issue-list", "/issues/"),
    ("issue-form", "/issues/new/"),
    ("issue-detail", "/issues/1/"),
    ("stock-dashboard", "/stock/"),
    ("consumables", "/consumables/"),
    ("pr-list", "/procurement/"),
    ("pr-detail", "/procurement/pr/1/"),
    ("po-list", "/procurement/purchase-orders/"),
    ("po-detail", "/procurement/purchase-orders/18/"),
    ("po-receive", "/procurement/purchase-orders/18/receive/"),
    ("pm-dashboard", "/pm/dashboard/"),
    ("reports", "/reports/"),
    ("kpi", "/kpis/"),
]

VIEWPORTS = [
    ("desktop", {"width": 1440, "height": 900}),
    ("phone", {"width": 390, "height": 844}),
]

OVERFLOW_JS = """
() => {
  const vw = document.documentElement.clientWidth;
  const bad = [];
  document.querySelectorAll('body *').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    if (r.right > vw + 2 || r.left < -2) {
      // only report the outermost offender of a chain
      const p = el.parentElement;
      if (p) {
        const pr = p.getBoundingClientRect();
        if (pr.right > vw + 2 || pr.left < -2) return;
      }
      bad.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className || '').toString().slice(0, 70),
        left: Math.round(r.left),
        right: Math.round(r.right),
      });
    }
  });
  return {
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: vw,
    horizontalScroll: document.documentElement.scrollWidth > vw + 1,
    offenders: bad.slice(0, 8),
  };
}
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--username", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--out", default=".devtools-screenshots/review")
    ap.add_argument("--only", help="comma separated page names to capture")
    args = ap.parse_args()

    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    only = set(args.only.split(",")) if args.only else None

    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        context = browser.new_context(
            viewport=VIEWPORTS[0][1],
            device_scale_factor=1,
            locale="en-US",
        )
        page = context.new_page()

        console_errors: list[str] = []
        failed_requests: list[str] = []
        page.on(
            "console",
            lambda m: console_errors.append(m.text) if m.type == "error" else None,
        )
        page.on(
            "requestfailed",
            lambda r: failed_requests.append(f"{r.method} {r.url} — {r.failure}"),
        )

        # --- sign in -----------------------------------------------------
        base = args.base_url.rstrip("/")
        page.goto(f"{base}/accounts/login/", wait_until="networkidle")
        page.fill("input[name=username]", args.username)
        page.fill("input[name=password]", args.password)
        page.click("button[type=submit], input[type=submit]")
        page.wait_for_load_state("networkidle")
        if "/accounts/login/" in page.url:
            print("ERROR: sign-in failed", file=sys.stderr)
            browser.close()
            return 2

        for name, path in PAGES:
            if only and name not in only:
                continue
            entry = {"name": name, "path": path, "viewports": {}}
            for vp_name, vp in VIEWPORTS:
                page.set_viewport_size(vp)
                console_errors.clear()
                failed_requests.clear()
                response = page.goto(f"{base}{path}", wait_until="networkidle")
                page.wait_for_timeout(350)
                shot = out_dir / f"{name}-{vp_name}.png"
                page.screenshot(path=str(shot), full_page=(vp_name == "desktop"))
                overflow = page.evaluate(OVERFLOW_JS)
                entry["viewports"][vp_name] = {
                    "status": response.status if response else None,
                    "title": page.title(),
                    "screenshot": str(shot),
                    "horizontal_scroll": overflow["horizontalScroll"],
                    "scroll_width": overflow["scrollWidth"],
                    "client_width": overflow["clientWidth"],
                    "offenders": overflow["offenders"],
                    "console_errors": list(console_errors)[:5],
                    "failed_requests": list(failed_requests)[:5],
                }
            results.append(entry)
            status = {
                vp: entry["viewports"][vp]["status"] for vp in entry["viewports"]
            }
            scroll = {
                vp: entry["viewports"][vp]["horizontal_scroll"]
                for vp in entry["viewports"]
            }
            print(f"{name:18s} {status}  sideways-scroll: {scroll}")

        browser.close()

    report = out_dir / "report.json"
    report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nreport: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
