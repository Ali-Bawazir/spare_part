"""The locks the app takes.

PostgreSQL refuses to lock the nullable side of an outer join:

    FOR UPDATE cannot be applied to the nullable side of an outer join

A nullable relation plus ``select_related`` makes a LEFT OUTER JOIN,
so a query that locks rows *and* joins a nullable relation fails on
PostgreSQL — while SQLite ignores FOR UPDATE entirely and passes. That
is how every goods receipt could answer 500 for days with a green test
suite.

These tests compile the queries with the PostgreSQL backend — no server
needed — and check the lock clause.
"""
from __future__ import annotations

import pathlib
import re

from django.test import TestCase


def postgres_sql(queryset) -> str:
    """Compile a queryset with the PostgreSQL backend, without a server.

    The backend is built directly instead of through the connection
    handler, so nothing in the test setup or teardown touches it.
    """
    from django.db.backends.postgresql.base import (
        DatabaseWrapper as PostgresWrapper,
    )

    connection = PostgresWrapper(
        {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "compile-only", "USER": "", "PASSWORD": "",
            "HOST": "", "PORT": "", "OPTIONS": {}, "TIME_ZONE": None,
            "CONN_HEALTH_CHECKS": False, "CONN_MAX_AGE": 0,
            "AUTOCOMMIT": True, "ATOMIC_REQUESTS": False,
        },
        alias="pg_compile_only",
    )
    # Inside a transaction, and without a server to ask.
    connection.get_autocommit = lambda: False
    connection.in_atomic_block = True
    return queryset.query.get_compiler(connection=connection).as_sql()[0]


class ReceiveLockTests(TestCase):
    def test_the_receipt_locks_the_lines_and_not_the_joined_part(self):
        from procurement.views import _locked_po_items

        sql = postgres_sql(_locked_po_items(1))
        self.assertIn("FOR UPDATE OF", sql, sql)
        self.assertIn('FOR UPDATE OF "procurement_purchaseorderitem"', sql)
        self.assertNotIn('FOR UPDATE OF "inventory_sparepart"', sql)

    def test_a_lock_over_an_outer_join_is_always_named(self):
        """The rule PostgreSQL enforces, checked on the real query."""
        from procurement.views import _locked_po_items

        sql = postgres_sql(_locked_po_items(1))
        if "LEFT OUTER JOIN" in sql:
            self.assertIn(
                "FOR UPDATE OF", sql,
                "a lock over an outer join must name the table it locks",
            )


class KnownLocksTests(TestCase):
    """Every place in the app that locks rows and joins another table."""

    def locks(self):
        from inventory.models import PartIssueLine
        from procurement.views import _locked_po_items

        return {
            "the receipt's lines": _locked_po_items(1),
            # Both relations are not nullable, so the join is an inner
            # one and PostgreSQL allows the lock.
            "the warehouse issue line": (
                PartIssueLine.objects
                .select_for_update()
                .select_related("part", "work_order")
            ),
        }

    def test_no_lock_reaches_the_nullable_side_of_a_join(self):
        for name, queryset in self.locks().items():
            sql = postgres_sql(queryset)
            if "LEFT OUTER JOIN" not in sql:
                continue
            self.assertIn(
                "FOR UPDATE OF", sql,
                "%s locks rows over an outer join without naming the table "
                "it locks; PostgreSQL refuses that" % name,
            )

    def test_the_warehouse_issue_line_joins_inner(self):
        from inventory.models import PartIssueLine

        sql = postgres_sql(
            PartIssueLine.objects.select_for_update().select_related("part", "work_order")
        )
        self.assertNotIn("LEFT OUTER JOIN", sql)


class NoUnnamedLockOverAnOuterJoinTests(TestCase):
    """A sweep over the source: no lock over a joined relation without
    naming the table.

    The sweep looks for the pattern in the code, so the next one cannot
    slip in. The places that are known to be safe are listed with the
    reason.
    """

    SKIP_DIRS = {".git", "node_modules", "staticfiles", "media", "__pycache__"}

    # file:line -> why it is safe
    SAFE = {
        "inventory/services.py:2377": "both relations are not nullable: the join is an inner one",
    }

    # Keyed by the statement's own text rather than its line number, so a
    # safe lock stays safe when unrelated code above it is edited.
    # file -> distinctive snippet of the statement
    SAFE_BY_TEXT = {
        "inventory/services.py": [
            'PartIssueLine.objects\n            .select_for_update()\n'
            '            .select_related("part", "work_order")',
        ],
    }

    def _python_files(self):
        for path in pathlib.Path(__file__).resolve().parent.parent.rglob("*.py"):
            if any(part in self.SKIP_DIRS for part in path.parts):
                continue
            if path.name.startswith("test_") or "tests" in path.parts:
                continue
            if "migrations" in path.parts:
                continue
            yield path

    def test_no_lock_over_a_joined_relation_without_of(self):
        offenders = []
        pattern = re.compile(r"select_for_update\(([^)]*)\)")
        for path in self._python_files():
            text = path.read_text(encoding="utf-8", errors="ignore")
            for match in pattern.finditer(text):
                if "of=" in match.group(1):
                    continue
                window = text[match.end():match.end() + 300]
                statement = window.split("\n\n")[0]
                if "select_related(" not in statement:
                    continue
                line = text[:match.start()].count("\n") + 1
                key = "%s:%d" % (path.relative_to(
                    pathlib.Path(__file__).resolve().parent.parent), line)
                if key in self.SAFE:
                    continue
                rel = str(path.relative_to(
                    pathlib.Path(__file__).resolve().parent.parent))
                # The text anchor is matched against the statement INCLUDING
                # the lock call itself, so a snippet names the whole
                # statement and not just what follows it.
                full = text[match.start():match.end() + 300].split("\n\n")[0]
                if any(snippet in full
                       for snippet in self.SAFE_BY_TEXT.get(rel, [])):
                    continue
                offenders.append(key)
        self.assertEqual(
            offenders, [],
            "these locks join a relation without naming the table they lock; "
            "PostgreSQL refuses them (nullable side of an outer join): "
            + ", ".join(offenders),
        )
