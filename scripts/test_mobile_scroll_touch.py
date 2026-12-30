#!/usr/bin/env python3
"""Phone touch scrolling — the real gesture, checked against a running app.

The phone layout scrolls the document, and a swipe over a card has to
move the page. That is what this script checks, with a real touch
gesture dispatched to the browser's compositor, not a synthetic wheel
event and not a computed style.

It was added because the page was measured as scrollable and still
would not move. The document was 12,965px tall, and a swipe over a
card left `window.scrollY` at 0. The reason was the box the swipe
landed in: `.mms-content` was still a scroll container on a phone, so
the browser handed the gesture to it instead of to the document. It
had nothing to scroll, and `overscroll-behavior: contain` stopped the
gesture from chaining up to the page.

A computed-style check cannot see that. It sees a document that is
tall enough and calls it fixed. Only the gesture tells the truth, so
this script drives the gesture.

The script checks four things:

  1. A swipe over a card moves the document.
  2. Further swipes keep moving it, so scrolling continues.
  3. A long page scrolls the whole way down.
  4. The open drawer locks the page behind it, and closing the drawer
     releases the lock.

Every failure exits non-zero. A sign-in that did not work, a page
that did not load, a card that was not on the page, a page too short
to scroll, a gesture that did not move anything: each of these is a
failure, not a pass. A script that cannot test the thing reports
nothing and lets a broken phone look fixed.

The drawer needs an account whose role opens the drawer: the
hamburger is hidden for operator and technician, who get the bottom
navigation instead. Manager, procurement, supervisor and super_admin
open the drawer. With `--skip-drawer` the drawer check is left out
and the rest still runs.

Usage:
    python scripts/test_mobile_scroll_touch.py --base-url http://127..0.0.1:8765 \\
        --username manager --password demo123

    python scripts/test_mobile_scroll_touch.py --base-url https://example.com \\
        --username manager --password "$MMS_PASSWORD" --skip-drawer

The password is read from the environment when `--password` is not
given, so it need not appear in the shell history.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import sys

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

# A phone. The height matters: the page has to be taller than the
# screen for there to be anything to scroll.
VIEWPORT = {"width": 390, "height": 844}

# How far one swipe travels, and how long the page has to be for the
# script to be able to tell that it scrolled.
SWIPE_DISTANCE = 400
SWIPE_FROM_Y = 700
MIN_SCROLL = 50

# Pages to try, in order. The first one that is taller than the
# screen and carries a card is used. A role is sent to the page it
# belongs to: an operator asking for the work order list lands on the
# dashboard instead, so the list of candidates is tried rather than
# one page.
CANDIDATE_PAGES = [
    "/work-orders/",
    "/issues/",
    "/my-work-orders/",
    "/",
]


class Failure(Exception):
    """Something the script could not do, or that did not work."""


def _swipe(page, x: int, y_from: int, y_to: int) -> None:
    """Dispatch a real touch gesture to the browser.

    The touch points go through the same path a finger takes, so the
    compositor decides what scrolls, exactly as it does on a phone.
    """
    session = page.context.new_cdp_session(page)

    def point(y: int) -> list[dict]:
        return [{"x": x, "y": y, "radiusX": 12, "radiusY": 12, "force": 1, "id": 1}]

    session.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": point(y_from)})
    steps = 12
    for step in range(1, steps + 1):
        y = y_from + (y_to - y_from) * step / steps
        session.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": point(y)})
        page.wait_for_timeout(16)
    session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    session.detach()
    page.wait_for_timeout(450)


def _scroll_y(page) -> int:
    return page.evaluate("() => window.scrollY")


def _document_height(page) -> int:
    return page.evaluate("() => document.documentElement.scrollHeight")


def _sign_in(page, base: str, username: str, password: str) -> None:
    """Sign in through the real form."""
    response = page.goto(f"{base}/accounts/login/", wait_until="networkidle")
    if response is not None and response.status >= 400:
        raise Failure(f"the sign-in page answered {response.status}")
    page.fill("input[name=username]", username)
    page.fill("input[name=password]", password)
    page.click("button[type=submit], input[type=submit]")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)
    if "/accounts/login/" in page.url:
        raise Failure(
            f"signing in as {username!r} did not work, the sign-in page is "
            "still showing. Check the credentials and that the account is "
            "active"
        )


def _open_page(page, base: str, path: str) -> None:
    response = page.goto(f"{base}{path}", wait_until="networkidle")
    if response is None:
        raise Failure(f"{path} did not answer at all")
    if response.status >= 400:
        raise Failure(f"{path} answered {response.status}")
    page.wait_for_timeout(300)


def _card_box(page) -> dict:
    """A card that is on the screen right now, and where to swipe over it.

    The swipe has to land on a card, because a card is what the bug was
    about: a swipe over the top bar scrolled the page even when the
    page was broken.

    The card has to be on the screen, and the swipe has to land on the
    part of it that is. A card can be taller than the screen, a list
    of work orders is one card holding a whole table, so the middle of
    the card is not where the finger can reach.
    """
    box = page.evaluate(
        """() => {
          const height = window.innerHeight;
          const candidates = [];
          for (const card of document.querySelectorAll('.mms-card')) {
            const rect = card.getBoundingClientRect();
            if (rect.width < 40) continue;
            const top = Math.max(rect.top, 0);
            const bottom = Math.min(rect.bottom, height);
            if (bottom - top < 60) continue;
            // Below the card's header, so the swipe cannot land on a
            // button or a link, and inside the part on the screen.
            const y = Math.min(bottom - 20, top + 40);
            if (y <= 0 || y >= height - 10) continue;
            candidates.push({x: Math.round(rect.x), y: Math.round(y),
                             w: Math.round(rect.width),
                             visible: Math.round(bottom - top)});
          }
          if (!candidates.length) return null;
          // The card with the most of it on the screen, so the swipe
          // lands on the card and not on the edge of it.
          candidates.sort((a, b) => b.visible - a.visible);
          return candidates[0];
        }"""
    )
    if box is None:
        raise Failure(
            "the page has no `.mms-card` on the screen, so there is no card "
            "to swipe over. This script cannot test the thing it was "
            "written for"
        )
    return box


def _swipe_over_card(page) -> int:
    """Swipe up over a card and report where the document ended up."""
    box = _card_box(page)
    x = box["x"] + box["w"] // 2
    y = box["y"]
    _swipe(page, x, y, y - SWIPE_DISTANCE)
    return _scroll_y(page)


def _find_a_long_page(page, base: str, candidates: list[str]) -> str:
    """The candidate page with the most to scroll.

    The account's role decides which pages it can open. An operator
    asking for the work order list is sent to the dashboard instead,
    so the candidates are tried rather than one page.

    The page with the most scroll range is used, not the first one
    that is taller than the screen. A page that is only a little
    taller than the screen can be swiped once and then it is at the
    end, which cannot tell whether scrolling continues.
    """
    measured = []
    for path in candidates:
        response = page.goto(f"{base}{path}", wait_until="networkidle")
        status = response.status if response is not None else 0
        if status >= 400:
            # A role cannot open every page. A page that is not there
            # for this account is not a failure, it is the next
            # candidate.
            measured.append((-1, path, 0, 0))
            continue
        height = _document_height(page)
        cards = page.evaluate("() => document.querySelectorAll('.mms-card').length")
        measured.append((height - VIEWPORT["height"], path, height, cards))

    roomy = [entry for entry in measured if entry[0] > MIN_SCROLL and entry[3]]
    if not roomy:
        raise Failure(
            "no page was taller than the screen with a card on it, so "
            "there is nothing to scroll. The pages that were tried: "
            + ", ".join(f"{path} ({height}px, {cards} cards)" for _, path, height, cards in measured)
        )
    _, path, height, _ = max(roomy)
    print(f"  using {path} ({height}px)")
    return path


def check_the_page_scrolls(page, base: str, candidates: list[str]) -> None:
    """1, 2 and 3: the swipe moves the document, and keeps moving it."""
    long_page = _find_a_long_page(page, base, candidates)

    _open_page(page, base, long_page)
    height = _document_height(page)
    if height <= VIEWPORT["height"] + MIN_SCROLL:
        raise Failure(
            f"the page is {height}px tall and the screen is "
            f"{VIEWPORT['height']}px, so there is nothing to scroll. The "
            "script would pass without testing anything"
        )

    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(150)

    first = _swipe_over_card(page)
    if first < MIN_SCROLL:
        raise Failure(
            f"a swipe over a card left the document at scrollY {first}, so "
            "the page did not scroll. This is the bug this script was "
            "written for"
        )

    # Further swipes have to keep moving the document, or the page
    # scrolls once and then stops.
    positions = [first]
    for _ in range(3):
        positions.append(_swipe_over_card(page))
    if positions[-1] <= positions[0]:
        raise Failure(
            f"repeated swipes over a card moved the document from "
            f"{positions[0]} to {positions[-1]}, so scrolling did not "
            "continue"
        )

    # A long page has to scroll the whole way down. The number of
    # swipes follows the length of the page, so the check does not
    # quietly give up on a page that is taller than a fixed count.
    _open_page(page, base, long_page)
    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(150)
    bottom = _document_height(page) - VIEWPORT["height"]
    swipes_needed = bottom // max(SWIPE_DISTANCE // 2, 1) + 3
    for _ in range(min(swipes_needed, 200)):
        if _scroll_y(page) >= bottom - 10:
            break
        _swipe_over_card(page)
    end = _scroll_y(page)
    if end < bottom - 10:
        raise Failure(
            f"the page is {bottom + VIEWPORT['height']}px tall and the "
            f"document only reached {end}px, so it did not scroll to the "
            "end"
        )

    print(f"  scrolls over a card: {first}px, then {positions[-1]}px")
    print(f"  scrolls the long page to the end: {end}px of {bottom + VIEWPORT['height']}px")


def check_the_drawer_locks_the_page(page, base: str, candidates: list[str]) -> None:
    """4: the open drawer holds the page still, and closing it lets go."""
    long_page = _find_a_long_page(page, base, candidates)
    _open_page(page, base, long_page)
    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(150)

    hamburger = page.query_selector("#mms-nav-toggle")
    if hamburger is None or not hamburger.is_visible():
        raise Failure(
            "the page has no visible hamburger button, so the drawer cannot "
            "be opened and the lock cannot be checked. This needs an "
            "account whose role opens the drawer: manager, procurement, "
            "supervisor or super_admin. Operator and technician get the "
            "bottom navigation instead. Use --skip-drawer to leave this "
            "check out"
        )

    hamburger.click()
    page.wait_for_timeout(400)
    if "mms-nav-locked" not in (page.evaluate("() => document.body.className") or ""):
        raise Failure(
            "the hamburger was clicked but the body did not get the "
            "`mms-nav-locked` class, so the drawer did not open"
        )

    locked_from = _scroll_y(page)
    _swipe(page, VIEWPORT["width"] // 2, SWIPE_FROM_Y, SWIPE_FROM_Y - SWIPE_DISTANCE)
    locked_to = _scroll_y(page)
    if abs(locked_to - locked_from) > 2:
        raise Failure(
            f"the drawer was open and a swipe moved the document from "
            f"{locked_from} to {locked_to}, so the page scrolls behind the "
            "open drawer"
        )

    # The drawer's own list keeps scrolling, or the drawer is unusable.
    nav = page.evaluate(
        """() => {
          const list = document.querySelector('.mms-nav');
          if (!list) return null;
          list.scrollTop = 120;
          return list.scrollTop;
        }"""
    )
    if nav is None:
        raise Failure("the drawer has no `.mms-nav` list to scroll")
    if nav <= 0:
        raise Failure(
            "the drawer is open but its own link list cannot scroll, so "
            "the lock reached the drawer too"
        )

    # Closing the drawer has to release the page. The open drawer
    # covers the button that opened it, so the drawer is closed the way
    # a person closes it, with Escape.
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)
    if "mms-nav-locked" in (page.evaluate("() => document.body.className") or ""):
        raise Failure("the drawer was closed but the body is still locked")
    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(150)
    released = _swipe_over_card(page)
    if released < MIN_SCROLL:
        raise Failure(
            f"after closing the drawer a swipe left the document at "
            f"{released}, so the page stayed locked"
        )

    print(f"  open drawer holds the page at {locked_to}px")
    print(f"  closing the drawer releases it: {released}px")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-url", required=True, help="the running application")
    ap.add_argument("--username", required=True, help="an ordinary account")
    ap.add_argument(
        "--password",
        default=os.environ.get("MMS_PASSWORD"),
        help="defaults to the MMS_PASSWORD environment variable",
    )
    ap.add_argument(
        "--drawer-username",
        help=(
            "an account whose role opens the drawer: manager, procurement, "
            "supervisor or super_admin. Without it the drawer check runs "
            "with --username, and fails if that account cannot open a "
            "drawer"
        ),
    )
    ap.add_argument(
        "--drawer-password",
        default=os.environ.get("MMS_DRAWER_PASSWORD"),
        help="defaults to the MMS_DRAWER_PASSWORD environment variable",
    )
    ap.add_argument(
        "--page",
        action="append",
        dest="pages",
        help=(
            "a page to try, may be given more than once. The first one "
            "taller than the screen with a card on it is used"
        ),
    )
    ap.add_argument(
        "--skip-drawer",
        action="store_true",
        help="leave the drawer lock check out (for an operator or technician account)",
    )
    args = ap.parse_args()

    if not args.password:
        print("no password: pass --password or set MMS_PASSWORD", file=sys.stderr)
        return 2
    if args.drawer_username and not args.drawer_password:
        print(
            "no password for --drawer-username: pass --drawer-password or "
            "set MMS_DRAWER_PASSWORD",
            file=sys.stderr,
        )
        return 2

    base = args.base_url.rstrip("/")
    pages = args.pages or CANDIDATE_PAGES
    drawer_account = (args.drawer_username, args.drawer_password or args.password)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            try:
                print(f"checking {base} as {args.username}")
                context = browser.new_context(
                    viewport=VIEWPORT, is_mobile=True, has_touch=True, device_scale_factor=1
                )
                page = context.new_page()
                _sign_in(page, base, args.username, args.password)
                print("  signed in")
                check_the_page_scrolls(page, base, pages)

                if args.skip_drawer:
                    print("  drawer lock: skipped")
                else:
                    if args.drawer_username:
                        # A role that opens the drawer is a separate
                        # account, so the general scrolling test does not
                        # depend on manager permissions.
                        drawer_context = browser.new_context(
                            viewport=VIEWPORT,
                            is_mobile=True,
                            has_touch=True,
                            device_scale_factor=1,
                        )
                        drawer_page = drawer_context.new_page()
                        _sign_in(drawer_page, base, drawer_account[0], drawer_account[1])
                        check_the_drawer_locks_the_page(drawer_page, base, pages)
                        drawer_context.close()
                    else:
                        check_the_drawer_locks_the_page(page, base, pages)
            finally:
                browser.close()
    except Failure as failure:
        print(f"FAILED: {failure}", file=sys.stderr)
        return 1
    except PlaywrightError as error:
        print(f"FAILED: the browser could not run the page: {error}", file=sys.stderr)
        return 1

    print("PASSED: the phone scrolls, and the drawer holds the page still")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
