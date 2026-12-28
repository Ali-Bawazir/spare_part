"""Regression: a template must never show its own source.

Django's tag pattern has no DOTALL, so `{# ... #}` cannot span lines:
a comment that does is not a comment at all — the text between the
`{#` and the first `#}` is rendered as ordinary text, and the person
reading the page sees the template's source where the explanation
should be.

Six comments did that, on four procurement pages, and the pages printed
them: "… — the prices, one per line … — #}" in the middle of the
table. `{% comment %}` … `{% endcomment %}` spans lines, so that is
what a comment that needs more than one line has to be.

Regression: ISSUE-003 — the pages printed their own template source
Found by /qa on 2026-12-28
Report: .gstack/qa-reports/run-20261228T201404Z/
"""
from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class TemplateCommentTests(SimpleTestCase):
    """No template may hold a comment that Django cannot read."""

    def test_no_comment_spans_lines(self):
        broken = []
        for directory in settings.TEMPLATES[0]["DIRS"]:
            for path in sorted(Path(directory).rglob("*.html")):
                text = path.read_text(encoding="utf-8", errors="ignore")
                for match in re.finditer(r"\{#", text):
                    line_end = text.find("\n", match.start())
                    close = text.find("#}", match.start())
                    if close == -1 or (line_end != -1 and close > line_end):
                        broken.append(
                            f"{path}:{text.count(chr(10), 0, match.start()) + 1}"
                        )
        self.assertEqual(
            broken, [],
            "these comments span lines, so Django renders them as text "
            "and the page shows its own source — use {% comment %} … "
            "{% endcomment %} instead: " + ", ".join(broken),
        )
