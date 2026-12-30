"""Regression: a failed CSRF check must not dead-end the person.

Django's own CSRF failure page is a bare "Forbidden (403) CSRF
verification failed. Request aborted." screen, and this app had no 403
template of its own, so a person whose form was refused landed on
Django's dead end with no way back into the app.

A double tap on the login button is enough to get there: Django's
``login()`` calls ``rotate_token()``, which rotates the CSRF secret, so
the second post of the same rendered form carries a stale token and is
refused.

``mms.csrf.csrf_failure`` turns that refusal into a redirect — back to
the login page for an anonymous person, back into the app for a signed-in
one. These tests hold that behaviour in place: the second login post is
a 302 and never a 403, and the body never says "CSRF verification
failed".

Found by /qa on 2026-12-30
"""
from __future__ import annotations

import re
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

CSRF_TOKEN_RE = re.compile(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"')


class CsrfRecoveryTests(TestCase):
    """A refused CSRF check redirects instead of showing Django's 403."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.user, created = User.objects.get_or_create(
            username="technician",
            defaults={
                "email": "technician@local",
                "first_name": "Demo",
                "last_name": "Technician",
                "role": User.Role.TECHNICIAN,
            },
        )
        if created or not cls.user.has_usable_password():
            cls.user.set_password("demo123")
            cls.user.save(update_fields=["password"])

    def _login_token(self, client):
        page = client.get(reverse("login"))
        match = CSRF_TOKEN_RE.search(page.content.decode())
        self.assertIsNotNone(
            match,
            "the login page carries no csrfmiddlewaretoken, so the login "
            "form cannot be posted at all",
        )
        return match.group(1)

    def test_csrf_failure_view_is_wired(self):
        """The app must point Django at its own CSRF failure view."""
        self.assertEqual(
            settings.CSRF_FAILURE_VIEW,
            "mms.csrf.csrf_failure",
            "CSRF_FAILURE_VIEW must point at mms.csrf.csrf_failure, or "
            "Django renders its own dead-end 403 page",
        )

    def test_second_login_post_is_not_forbidden(self):
        """Posting the same rendered login form twice must not 403."""
        client = Client(enforce_csrf_checks=True)
        token = self._login_token(client)
        payload = {
            "username": "technician",
            "password": "demo123",
            "csrfmiddlewaretoken": token,
        }

        first = client.post(reverse("login"), payload)
        self.assertEqual(
            first.status_code,
            302,
            "the first login post must sign the person in and redirect, "
            f"got {first.status_code}",
        )

        second = client.post(reverse("login"), payload)
        self.assertNotEqual(
            second.status_code,
            403,
            "the second post of the same rendered login form was refused "
            "with Django's CSRF 403 instead of being recovered",
        )
        self.assertEqual(
            second.status_code,
            302,
            "the refused post must be recovered by a redirect, got "
            f"{second.status_code}",
        )
        self.assertNotIn(
            "CSRF verification failed",
            second.content.decode(),
            "the refused post must not render Django's CSRF failure page",
        )

    def test_second_login_post_is_the_one_the_csrf_check_refused(self):
        """The second post really is refused by the CSRF check.

        Without this the redirect above proves nothing: a second login
        that was accepted would also answer 302. The CSRF check must be
        the thing that refused it.
        """
        client = Client(enforce_csrf_checks=True)
        token = self._login_token(client)
        payload = {
            "username": "technician",
            "password": "demo123",
            "csrfmiddlewaretoken": token,
        }
        client.post(reverse("login"), payload)

        with self.assertLogs("django.security.csrf", level="INFO") as logs:
            client.post(reverse("login"), payload)
        self.assertTrue(
            any("CSRF token from POST incorrect" in line for line in logs.output),
            "the second post of the same rendered login form was not "
            "refused by the CSRF check at all, so this test proves "
            f"nothing: {logs.output}",
        )

    def test_anonymous_stale_post_goes_to_login_with_next(self):
        """An anonymous person is sent back to the login page."""
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse("dashboard"), {"csrfmiddlewaretoken": "stale"})

        self.assertEqual(
            response.status_code,
            302,
            "a refused anonymous post must redirect, got "
            f"{response.status_code}",
        )
        location = response["Location"]
        self.assertTrue(
            location.startswith(reverse("login")),
            f"an anonymous person must be sent to the login page, got {location}",
        )
        self.assertIn(
            "next=",
            location,
            f"the login redirect must carry the page they wanted, got {location}",
        )

    def test_authenticated_stale_post_is_redirected(self):
        """A signed-in person is sent back into the app, never a 403."""
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        response = client.post(reverse("dashboard"), {"csrfmiddlewaretoken": "stale"})

        self.assertNotIn(
            response.status_code,
            (403, 405),
            "a refused post must never answer 403 or 405, got "
            f"{response.status_code}",
        )
        self.assertEqual(
            response.status_code,
            302,
            "a refused post must be recovered by a redirect, got "
            f"{response.status_code}",
        )

    def test_a_post_only_page_is_never_the_landing_place(self):
        """A landing page must answer a GET, or it is a 405 in disguise."""
        post_only = "/work-orders/1/start/"

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        response = client.post(
            post_only,
            {"csrfmiddlewaretoken": "stale"},
            HTTP_REFERER=f"http://testserver{post_only}",
        )
        self.assertEqual(
            response.status_code,
            302,
            "a refused post must be recovered by a redirect, got "
            f"{response.status_code}",
        )
        self.assertEqual(
            response["Location"],
            reverse("dashboard"),
            "a POST-only page must not be the landing place, or the "
            "person gets a 405 where the dead end used to be",
        )

        anonymous = Client(enforce_csrf_checks=True)
        response = anonymous.post(post_only, {"csrfmiddlewaretoken": "stale"})
        self.assertEqual(
            response.status_code,
            302,
            "a refused anonymous post must redirect, got "
            f"{response.status_code}",
        )
        self.assertIn(
            urlencode({"next": reverse("dashboard")}),
            response["Location"],
            "the page an anonymous person returns to after signing in "
            f"must answer a GET, got {response['Location']}",
        )
