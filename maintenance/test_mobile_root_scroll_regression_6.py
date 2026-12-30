"""Regression: the root element must not scroll on a phone.

The phone layout used to put the app's scroll on the root element:
first on the body (`overflow-y: auto`), then on the root itself
(`overflow-x: clip; overflow-y: auto`). Both times the root stopped
being the plain document scroller, and the browser handed the touch
gesture to that box instead of to the page.

On a phone that reads as a screen that will not move. It first needed
two fingers, and after the second change it stopped moving at all, on
every page, including the sign-in page.

The root therefore carries no overflow. The sideways overflow is
contained by the app shell (`.mms-app`), which is an ordinary box.

The one exception is `body.mms-nav-locked`: the drawer is open, and
while it is open the page behind it must not scroll. That is a state
the script toggles, not the resting layout.

Regression: no media query may give `html` or `body` an overflow
Found by the operator on 2026-12-30
"""
from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

# A selector that styles the root element: `html`, `body`, `body.mms-body`.
# A class that merely ends in "body" (`.mms-body`) is not the root.
ROOT_SELECTOR = re.compile(r"(?<![\w-])(?:html|body)(?![\w-])")

OVERFLOW = re.compile(r"overflow(?:-[xy])?\s*:\s*([^;}]+)")

# The values that leave the root a plain box.
ALLOWED = {"visible"}

# A state that the script turns on while the drawer is open.
ALLOWED_SELECTORS = {".mms-nav-locked"}


COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def _rules(css: str):
    """Yield (selector, declarations, inside_a_media_query) for each rule."""
    css = COMMENT.sub(" ", css)
    stack: list[tuple[str, str]] = []
    buffer = ""
    for char in css:
        if char == "{":
            selector = buffer.strip()
            buffer = ""
            stack.append(("at" if selector.startswith("@") else "rule", selector))
        elif char == "}":
            kind, selector = stack.pop()
            if kind == "rule":
                in_media = any(
                    entry == "at" and name.startswith("@media") for entry, name in stack
                )
                yield selector, buffer, in_media
            buffer = ""
        else:
            buffer += char


class MobileRootScrollTests(SimpleTestCase):
    """The root element must not be a scroll container on a phone."""

    def _css_files(self) -> list[Path]:
        root = Path(settings.BASE_DIR) / "static" / "css"
        return sorted(root.glob("*.css"))

    def test_no_media_query_gives_the_root_an_overflow(self):
        offenders = []
        for path in self._css_files():
            css = path.read_text(encoding="utf-8", errors="ignore")
            for selector, body, in_media in _rules(css):
                if not in_media:
                    continue
                if not ROOT_SELECTOR.search(selector):
                    continue
                if any(state in selector for state in ALLOWED_SELECTORS):
                    continue
                for match in OVERFLOW.finditer(body):
                    value = match.group(1).strip().lower()
                    if value not in ALLOWED:
                        offenders.append(
                            f"{path.name}: {selector.strip()} -> overflow: {value}"
                        )
        self.assertEqual(
            offenders,
            [],
            "a media query gives the root element an overflow, so the root "
            "is not the plain document scroller and the browser hands the "
            "touch gesture to it instead of to the page — the phone then "
            "needs two fingers, or does not move at all: "
            + ", ".join(offenders),
        )
