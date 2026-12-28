"""The compiled catalogue must be in step with its source.

The Arabic catalogue is two files: `django.po` (the source, which is
edited) and `django.mo` (the compiled form, which is what Django
reads). The image does not compile them — the compiled file is
committed — so a catalogue that is edited and not compiled is a
catalogue that never reaches the interface.

This test reads both and compares them: every string the source
translates must be translated in the compiled form too.
"""
from __future__ import annotations

import gettext
import pathlib

from django.test import SimpleTestCase

LOCALE = pathlib.Path(__file__).resolve().parent.parent / "locale" / "ar" / "LC_MESSAGES"


class CompiledCatalogueTests(SimpleTestCase):
    def test_the_compiled_catalogue_matches_its_source(self):
        po_path = LOCALE / "django.po"
        mo_path = LOCALE / "django.mo"
        self.assertTrue(po_path.exists(), "there is no Arabic catalogue")
        self.assertTrue(mo_path.exists(), "the Arabic catalogue is not compiled")

        try:
            import polib
        except ImportError:  # pragma: no cover - polib ships with Django
            self.skipTest("polib is not installed")

        source = polib.pofile(str(po_path))
        with open(mo_path, "rb") as handle:
            compiled = gettext.GNUTranslations(handle)

        missing = []
        for entry in source:
            if not entry.msgid or "fuzzy" in entry.flags:
                # A fuzzy entry is a guess Django ignores, so it is not
                # a translation; the lint rule says so too.
                continue
            if entry.msgid_plural:
                # A plural entry: the compiled form holds the forms
                # under (msgid, n), and gettext() has no singular for
                # it — ngettext() is what reads it.
                if not any(entry.msgstr_plural.values()):
                    continue
                translated = compiled.ngettext(entry.msgid, entry.msgid_plural, 2)
                if translated == entry.msgid:
                    missing.append(entry.msgid)
                continue
            wanted = entry.msgstr
            if not wanted.strip():
                continue
            if compiled.gettext(entry.msgid) != wanted:
                missing.append(entry.msgid)

        self.assertEqual(
            missing, [],
            "these strings are translated in django.po but not in the "
            "compiled django.mo: run `manage.py compilemessages`",
        )
