"""Regression: the drawer locks the page behind it, on a phone.

The drawer is a full-screen overlay on a phone. While it is open the
page behind it must not scroll, otherwise the content moves under a
panel the person is reading.

The lock is `body.mms-nav-locked { overflow: hidden }`. The root's
overflow is `visible` on a phone, so the body's is the one the
viewport takes, and the phone tier's own `body.mms-body { overflow:
visible }` would otherwise undo the lock. The rule therefore has to
be stated inside the phone tier, after that one.

The drawer is the one place where a component owns its own scrolling:
its link list scrolls while the page behind it does not. The list has
to keep working, so the lock must not reach it.

Regression: the phone tier must keep the drawer's lock
Found by the operator on 2026-12-30
"""
from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

PHONE_TIER = "max-width: 1023.98px"

COMPILED = re.compile(r"/\*.*?\*/", re.DOTALL)


def _split_top_level(text: str, separator: str = ",") -> list[str]:
    """Split on a separator, ignoring the ones inside brackets."""
    parts, depth, current = [], 0, []
    for char in text:
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        if char == separator and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _specificity(selector: str) -> tuple[int, int, int]:
    """The (ids, classes, elements) specificity of one selector."""
    selector = re.sub(r":(?!:)[a-zA-Z-]+(\([^)]*\))?", " ", selector)
    return (
        len(re.findall(r"#[\w-]+", selector)),
        len(re.findall(r"\.[\w-]+", selector)),
        len(re.findall(r"(?:^|[\s>+~])([a-zA-Z][\w-]*)", selector)),
    )


def _rules(
    css: str, base: int = 0, media_stack: tuple[str, ...] = ()
) -> list[tuple[str, dict[str, str], str, int]]:
    """Every rule in the stylesheet, in source order."""
    css = COMPILED.sub(" ", css)
    rules: list[tuple[str, dict[str, str], str, int]] = []
    index = 0

    while index < len(css):
        brace = css.find("{", index)
        if brace == -1:
            break
        prelude = css[index:brace].strip()
        depth = 0
        end = None
        for position in range(brace, len(css)):
            if css[position] == "{":
                depth += 1
            elif css[position] == "}":
                depth -= 1
                if depth == 0:
                    end = position
                    break
        if end is None:
            break

        body = css[brace + 1:end]
        if prelude.startswith("@media"):
            rules.extend(
                _rules(body, base + brace + 1, media_stack + (prelude,))
            )
        elif prelude.startswith("@"):
            rules.extend(_rules(body, base + brace + 1, media_stack))
        else:
            declarations = {}
            for match in re.finditer(r"([-a-z]+)\s*:\s*([^;}]+)", body):
                declarations[match.group(1).strip()] = match.group(2).strip().lower()
            for selector in _split_top_level(prelude):
                rules.append(
                    (selector, declarations, " ".join(media_stack), base + index)
                )
        index = end + 1
    return rules


class MobileDrawerLockTests(SimpleTestCase):
    """The drawer must lock the page behind it on a phone."""

    def setUp(self):
        self.css = (
            Path(settings.BASE_DIR) / "static" / "css" / "mms.css"
        ).read_text(encoding="utf-8")

    def _lock_rules(self):
        """Every rule that styles the locked body, with its media and place."""
        return [
            (selector, declarations, media, offset)
            for selector, declarations, media, offset in _rules(self.css)
            if ".mms-nav-locked" in selector
        ]
    def test_the_phone_tier_locks_the_page_behind_the_drawer(self):
        rules = [
            (selector, declarations)
            for selector, declarations, media, _ in self._lock_rules()
            if PHONE_TIER in media
            and "overflow" in declarations
            and declarations["overflow"] != "visible"
        ]
        self.assertTrue(
            rules,
            "the phone tier does not lock the page while the drawer is "
            "open, so the content moves under the panel the person is "
            "reading. The phone tier sets `body.mms-body { overflow: "
            "visible }`, and the root's overflow is visible too, so the "
            "body's is the one the viewport takes and the lock has to "
            "be stated here",
        )

    def test_the_lock_sits_after_the_phone_tier_undoes_it(self):
        """Two rules of equal specificity: the later one wins."""
        undo = [
            offset
            for selector, declarations, media, offset in _rules(self.css)
            if PHONE_TIER in media
            and "mms-body" in selector
            and declarations.get("overflow") == "visible"
        ]
        lock = [
            offset
            for selector, declarations, media, offset in _rules(self.css)
            if PHONE_TIER in media
            and ".mms-nav-locked" in selector
            and declarations.get("overflow") == "hidden"
        ]
        self.assertTrue(
            undo,
            "the phone tier no longer sets the body's overflow to visible, "
            "so this test can no longer tell whether the lock survives",
        )
        self.assertTrue(
            lock,
            "the phone tier does not lock the page while the drawer is open",
        )
        self.assertGreater(
            max(lock),
            max(undo),
            "the phone tier's lock comes before the rule that sets the "
            "body's overflow back to visible, so the lock is undone and "
            "the page scrolls behind the open drawer",
        )
