"""Regression: the open-blockers badge must be a badge, not visible source.

The badge was written as one line that split the element across the
template's branches:

    {% if count >= 3 %}<span class="mms-badge mms-badge--danger{% elif
    count >= 1 %}mms-badge--warning{% else %}mms-badge--success{% endif %}">

Django puts the text between `{% if %}` and `{% elif %}` inside the
if-branch, so for a count below 3 the `<span` was never emitted. The
page then showed the literal text `mms-badge--warning">` (or
`mms-badge--success">`) followed by the number — the template's own
source, where a badge should have been.

Regression: the badge must render as a complete element for every count
Found by /qa on 2026-12-30
"""
from __future__ import annotations

import re

from django.template.loader import render_to_string
from django.test import SimpleTestCase

TEMPLATE = "maintenance/_wo_health_card.html"


def _health_card(open_blockers_count):
    return {
        "risk": "LOW",
        "priority": "medium",
        "lifecycle_status": "in_progress",
        "operational_status": "active",
        "open_blockers_count": open_blockers_count,
        "waiting_days": 5,
        "total_cost": 0,
        "is_emergency": False,
        "notes": None,
    }


class WoHealthCardBadgeTests(SimpleTestCase):
    """The open-blockers count must sit inside a badge element."""

    def _render(self, open_blockers_count):
        return render_to_string(
            TEMPLATE,
            {
                "health_card": _health_card(open_blockers_count),
                "wo": None,
                "can_see_cost": False,
                "pending_returned_ero": False,
            },
        )

    def test_open_blockers_count_renders_inside_a_badge(self):
        for count in (0, 2, 4):
            html = self._render(count)
            with self.subTest(open_blockers_count=count):
                self.assertRegex(
                    html,
                    r'<span class="mms-badge[^"]*">\s*' + str(count) + r"\s*</span>",
                    f"the open blockers count {count} is not inside a "
                    "mms-badge span",
                )

    def test_no_badge_class_appears_as_visible_text(self):
        for count in (0, 2, 4):
            html = self._render(count)
            visible = re.sub(r"<[^>]+>", " ", html)
            with self.subTest(open_blockers_count=count):
                self.assertNotIn(
                    "mms-badge--",
                    visible,
                    f"the page shows the template's own class name as text "
                    f"for {count} open blockers — the badge element was "
                    "never emitted",
                )
