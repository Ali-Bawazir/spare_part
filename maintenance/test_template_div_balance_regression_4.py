"""Regression: a template must balance its divs.

Two templates did not. `maintenance/preventive/execute.html` closed two
divs it never opened, so the "Complete Maintenance" button and the
Photos card fell out of `#mms-app` and became children of the body —
on a phone the button then sat under the fixed bottom navigation.
`procurement/pr_form.html` opened one div it never closed, so the
"Photos & Attachments" card nested inside the form card.

The browser repairs broken nesting by closing elements where it
reaches them, so the page renders, but not the way the template says.

Regression: the templates must open as many divs as they close
Found by /qa on 2026-12-30
"""
from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class TemplateDivBalanceTests(SimpleTestCase):
    """No template may open more divs than it closes, or the other way."""

    def test_div_tags_are_balanced(self):
        offenders = []
        for directory in settings.TEMPLATES[0]["DIRS"]:
            for path in sorted(Path(directory).rglob("*.html")):
                text = path.read_text(encoding="utf-8", errors="ignore")
                opened = len(re.findall(r"<div\b", text))
                closed = text.count("</div>")
                if opened != closed:
                    offenders.append(f"{path} ({opened} <div> vs {closed} </div>)")
        self.assertEqual(
            offenders,
            [],
            "these templates do not balance their divs, so the browser "
            "closes the wrong elements and the page breaks: "
            + ", ".join(offenders),
        )
