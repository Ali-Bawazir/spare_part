"""The phone layout: one scroller, one gesture owner.

On a phone the page scrolls because the *document* scrolls. The desktop
layout scrolls inside a fixed box, so it never had to think about the
root's own overflow — but on a phone the root IS the scroller, and an
`overflow-x: hidden` root is a scroll container that can pan sideways.
On Android the swipe is then given to that box instead of to the page:
the page looks like it does not scroll at all, and only a two-finger
gesture moves it.

So the rules are written down here, and checked against the stylesheet.
They are CSS rules, so they are checked as CSS: the stylesheet is the
thing that decides what the browser does.
"""
from __future__ import annotations

import pathlib
import re

from django.test import SimpleTestCase

CSS = pathlib.Path(__file__).resolve().parent.parent / "static" / "css"


def _block(text, marker):
    """The body of the @media block that starts at marker."""
    start = text.index(marker)
    # The block ends at the closing brace of the @media rule.
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start:index]
    raise AssertionError("the @media block is not closed")


class PhoneScrollerTests(SimpleTestCase):
    """The root scroller does not pan sideways."""

    def setUp(self):
        self.mms = (CSS / "mms.css").read_text(encoding="utf-8")
        self.tables = (CSS / "mms-tables.css").read_text(encoding="utf-8")

    def test_the_phone_branch_clips_the_root_rather_than_hiding_it(self):
        """`clip` clips without making a scroll container; `hidden` does not."""
        phone = _block(self.mms, "@media (max-width: 1023.98px)")
        self.assertIn("overflow-x: clip", phone)
        self.assertNotIn(
            "overflow-x: hidden", phone,
            "a hidden root is a scroll container that can pan sideways",
        )

    def test_the_stacked_table_is_not_a_scroll_container(self):
        """The cells are stacked, so there is nothing to pan sideways."""
        phone = _block(self.tables, "@media (max-width: 640px)")
        table_rule = phone[phone.index(".mms-table {"):phone.index(".mms-table {") + 300]
        self.assertNotIn(
            "overflow-x: auto", table_rule,
            "a table that can pan sideways takes the vertical swipe with it",
        )
        self.assertIn("overflow: visible", table_rule)

    def test_the_wrapper_does_not_scroll_sideways_on_a_phone(self):
        phone = _block(self.tables, "@media (max-width: 640px)")
        self.assertIn(".mms-table-wrap", phone)
        wrap_rule = phone[phone.index(".mms-table-wrap {"):phone.index(".mms-table-wrap {") + 200]
        self.assertIn("overflow-x: visible", wrap_rule)

    def test_the_vertical_gesture_belongs_to_the_page(self):
        """A swipe up is the page's, whatever the finger lands on."""
        phone = _block(self.mms, "@media (max-width: 1023.98px)")
        self.assertIn("touch-action: pan-y", phone)

    def test_pull_to_refresh_does_not_swallow_the_first_swipe(self):
        phone = _block(self.mms, "@media (max-width: 1023.98px)")
        self.assertIn("overscroll-behavior-y: none", phone)

    def test_the_cards_off_screen_are_painted(self):
        """A work order is 7,000px tall on a phone.

        The cards used to be skipped with `content-visibility: auto`
        and a `contain-intrinsic-size` guess, so the page reported a
        length that was not the length it had, and the length moved
        while the page was scrolled. The phone now reports its real
        length.
        """
        phone = _block(self.mms, "@media (max-width: 1023.98px)")
        self.assertNotIn(
            "content-visibility", phone,
            "the phone skips rendering off-screen cards, so the page "
            "reports a length that is not the length it has",
        )
        self.assertNotIn(
            "contain-intrinsic-size", phone,
            "the phone guesses the size of off-screen cards, so the "
            "length of the page moves while the page is scrolled",
        )

    def test_the_tap_targets_are_a_thumb_sized(self):
        phone = _block(self.mms, "@media (max-width: 1023.98px)")
        rule = phone[phone.index(".mms-btn--sm {"):phone.index(".mms-btn--sm {") + 200]
        self.assertIn("min-height: 2.75rem", rule)
