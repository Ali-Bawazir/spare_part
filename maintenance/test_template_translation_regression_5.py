"""Regression: a translated string must not carry the punctuation the page prints.

`maintenance/_wo_blockers_panel.html` had

    {% trans "🚧 Active Blockers (" %}({{ active_blockers|length }})

The translated string ended in the bracket, and the template printed one
too, so the heading read "🚧 Active Blockers ((0)".

The lesson is structural: the bracket belongs to the template, which is the
part that knows there is a count to wrap. A string that ends in a bracket
means the page prints it twice.

Regression: no translated string may end in an opening bracket
Found by an independent verification pass on 2026-12-30
"""
from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TRANS_STRING = re.compile(r"\{%\s*trans\s+(['\"])(?P<text>.*?)\1\s*%\}", re.DOTALL)


class TemplateTranslationTextTests(SimpleTestCase):
    """A translated string may not carry punctuation the template prints."""

    def test_no_translated_string_ends_in_an_opening_bracket(self):
        offenders = []
        for directory in settings.TEMPLATES[0]["DIRS"]:
            for path in sorted(Path(directory).rglob("*.html")):
                text = path.read_text(encoding="utf-8", errors="ignore")
                for match in TRANS_STRING.finditer(text):
                    if match.group("text").rstrip().endswith("("):
                        line = text.count("\n", 0, match.start()) + 1
                        offenders.append(
                            f"{path}:{line} ({match.group('text')!r})"
                        )
        self.assertEqual(
            offenders,
            [],
            "these translated strings end in an opening bracket, and the "
            "template prints one too, so the page shows it twice: "
            + ", ".join(offenders),
        )
