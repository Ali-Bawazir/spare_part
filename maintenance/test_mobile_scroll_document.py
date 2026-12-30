"""Regression: on a phone the document scrolls, and the content box does not.

The desktop layout scrolls inside a fixed box (`.mms-content`), so on a
desktop that box is the scroller and the document never moves. On a
phone the document is the scroller instead, and every box between the
finger and the document has to be an ordinary box.

`.mms-content` used to keep the desktop's `overflow-y: auto` and
`overscroll-behavior: contain` on a phone. It was therefore still a
scroll container, so the browser handed the swipe to it instead of to
the document. It had nothing to scroll, and `contain` stopped the
gesture from chaining up to the page, so the page stood still while
the document was 12,000px tall.

Measured on a 390x844 phone, a swipe over a card:

    before   scrollY = 0        (the page did not move at all)
    after    scrollY = 589      (the document scrolls)

The same page, the same swipe, over the top bar rather than a card,
scrolled in both cases. That is what located the sink: the box the
swipe landed in decided whether the page moved.

The sideways overflow still has to be contained, and it is, by
`overflow-x: clip`. `clip` and not `hidden`, because `hidden` on one
axis forces the other axis's `visible` to compute as `auto`, which
would make this box a scroll container again.

These tests read the effective value of the cascade at phone width,
not the declarations the phone tier happens to make. A phone rule that
only sets `overflow-x` still leaves the desktop's `overflow-y: auto`
in force, and that is the bug this file exists to catch.

Regression: the phone tier must leave `.mms-content` an ordinary box
Found by the operator on 2026-12-30
"""
from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

# The phone tier. The desktop rules for `.mms-content` live outside
# every media query, so they are what a phone gets unless the phone
# tier overrides them.
PHONE_TIER = "max-width: 1023.98px"

# The values that make a box scrollable on the vertical axis.
VERTICAL_SCROLLERS = {"auto", "scroll", "hidden"}

# `hidden` on the sideways axis forces the vertical axis's `visible`
# to compute as `auto`, which makes the box a scroll container again.
# `clip` cuts without that side effect.
SIDEWAYS_CUTTERS = {"clip", "visible"}

# The values that stop a gesture from chaining up to the document.
OVERSCROLL_CONTAINERS = {"contain", "none"}

COMPILED = re.compile(r"/\*.*?\*/", re.DOTALL)


class _Rule:
    """One rule in a stylesheet, with the place it appeared."""

    def __init__(self, selector: str, declarations: dict[str, str], media: str, offset: int):
        self.selector = selector
        self.declarations = declarations
        self.media = media
        self.offset = offset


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
    ids = len(re.findall(r"#[\w-]+", selector))
    classes = len(re.findall(r"\.[\w-]+", selector))
    elements = len(re.findall(r"(?:^|[\s>+~])([a-zA-Z][\w-]*)", selector))
    return ids, classes, elements


def _targets(selector: str, target: str) -> bool:
    """Whether a selector's last compound names the given class."""
    selector = selector.strip()
    if not selector or selector.startswith("@"):
        return False
    compound = re.split(r"[\s>+~]", selector)[-1]
    classes = set(re.findall(r"\.([\w-]+)", compound))
    return target in classes


def _rules(css: str, base: int = 0, media_stack: tuple[str, ...] = ()) -> list[_Rule]:
    """Every rule in the stylesheet, in source order.

    `base` is the source offset the stylesheet starts at, so that rules
    inside a media query keep their place in the whole sheet. Order
    decides which of two equally specific rules wins, so it has to be
    the order of the source and not the order of a nested list.
    """
    css = COMPILED.sub(" ", css)
    rules: list[_Rule] = []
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
                    _Rule(selector, declarations, " ".join(media_stack), base + index)
                )
        index = end + 1
    return rules


def _effective(css: str, target: str, properties: tuple[str, ...]) -> dict[str, str]:
    """The value each property has for the target at phone width.

    The phone tier is the media query the phone sees, plus the rules
    outside every media query. The winner is the most specific rule,
    and among equally specific rules the last one.
    """
    winners: dict[str, tuple[tuple[int, int, int], int, str]] = {}
    for rule in _rules(css):
        if rule.media and PHONE_TIER not in rule.media:
            continue
        if not _targets(rule.selector, target):
            continue
        rank = (_specificity(rule.selector), rule.offset)
        for prop in properties:
            if prop in rule.declarations:
                current = winners.get(prop)
                if current is None or rank >= (current[0], current[1]):
                    winners[prop] = (rank[0], rank[1], rule.declarations[prop])
    return {prop: value[2] for prop, value in winners.items()}


class MobileDocumentScrollTests(SimpleTestCase):
    """The document is the scroller on a phone, not the content box."""

    def setUp(self):
        self.css = (
            Path(settings.BASE_DIR) / "static" / "css" / "mms.css"
        ).read_text(encoding="utf-8")

    def test_the_content_box_does_not_scroll_vertically_on_a_phone(self):
        effective = _effective(self.css, "mms-content", ("overflow-y",))
        self.assertNotIn(
            effective.get("overflow-y"),
            VERTICAL_SCROLLERS,
            "the effective `overflow-y` of `.mms-content` on a phone is "
            f"{effective.get('overflow-y')!r}, so the browser hands the "
            "swipe to that box instead of to the document. The box has "
            "nothing to scroll, so the page stands still",
        )

    def test_the_content_box_does_not_contain_the_overscroll_on_a_phone(self):
        effective = _effective(
            self.css, "mms-content", ("overscroll-behavior-y", "overscroll-behavior")
        )
        value = effective.get("overscroll-behavior-y") or effective.get(
            "overscroll-behavior"
        )
        self.assertNotIn(
            value,
            OVERSCROLL_CONTAINERS,
            "the effective `overscroll-behavior-y` of `.mms-content` on a "
            f"phone is {value!r}, so a swipe that reaches its boundary "
            "stops there instead of chaining up to the document",
        )

    def test_the_sideways_overflow_is_cut_without_a_scroller_on_a_phone(self):
        """`hidden` would force the vertical axis back to `auto`."""
        effective = _effective(self.css, "mms-content", ("overflow-x",))
        self.assertIn(
            effective.get("overflow-x"),
            SIDEWAYS_CUTTERS,
            "the effective `overflow-x` of `.mms-content` on a phone is "
            f"{effective.get('overflow-x')!r}. It has to be `clip` or "
            "`visible`: `hidden` on the sideways axis forces the "
            "vertical axis's `visible` to compute as `auto`, which makes "
            "this box a scroll container again and the page stops moving",
        )

    def test_the_phone_tier_does_not_skip_unrendered_cards(self):
        """Off-screen cards must not be collapsed to a guess.

        `content-visibility: auto` with `contain-intrinsic-size` made
        the page lie about its own length, and the length changed while
        the page was scrolled.
        """
        effective = _effective(
            self.css, "mms-card", ("content-visibility", "contain-intrinsic-size")
        )
        offenders = [
            f"{prop}: {value}"
            for prop, value in sorted(effective.items())
            if prop == "content-visibility" and value in {"auto", "hidden"}
            or prop == "contain-intrinsic-size"
        ]
        self.assertEqual(
            offenders,
            [],
            "the phone tier skips rendering off-screen cards, so the page "
            "reports a length that is not the length it has, and the "
            "length moves while the page is scrolled: "
            + ", ".join(offenders),
        )
