"""Recover from a failed CSRF check instead of showing Django's dead end.

Django's own CSRF failure page is a bare "Forbidden (403) CSRF
verification failed. Request aborted." screen. It gives the person no
way back into the app: the page they were working on is gone and they
have to find their way out by hand.

The failure is legitimate here, not an attack. Django's ``login()``
calls ``rotate_token()``, which rotates the CSRF secret, so a form that
was rendered before the sign-in is stale the moment it is posted. A
double tap on the login button on a phone posts the same rendered form
twice: the first post signs the person in and rotates the token, the
second one arrives with the old token and is refused.

So this view turns the refusal into a redirect. An anonymous person
goes back to the login page with ``next`` set to the page they were
trying to reach. A signed-in person goes back to the page they came
from, or to the dashboard, with a message telling them to try again.
Every landing page is one that answers a GET, so nobody lands on a 403
or a 405 either.
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode, urlsplit

from django.contrib import messages
from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme

log = logging.getLogger(__name__)

RETRY_MESSAGE = "Your session was refreshed — please try again."


def _allowed_methods(func) -> set[str] | None:
    """The HTTP methods a view accepts, or None when it does not say.

    Django's `require_http_methods` keeps the allowed methods in the
    closure of its wrapper and copies them nowhere, so the chain of
    `__wrapped__` functions is walked to find them. A view that does
    not restrict its methods returns None, which means a GET may work.

    This reads a private detail of `require_http_methods`. If Django
    moves it, this returns None and a POST-only page may be chosen as a
    landing place, which answers 405 — still not the dead end this view
    exists to remove, but a worse landing.
    """
    seen = set()
    while func is not None and id(func) not in seen:
        seen.add(id(func))
        methods = getattr(func, "http_method_names", None)
        if methods:
            return {str(method).lower() for method in methods}
        code = getattr(func, "__code__", None)
        closure = getattr(func, "__closure__", None)
        if code is not None and closure is not None:
            for name, cell in zip(code.co_freevars, closure):
                if name == "request_method_list":
                    value = cell.cell_contents
                    if isinstance(value, (list, tuple)):
                        return {str(method).lower() for method in value}
        func = getattr(func, "__wrapped__", None)
    return None


def _is_getable(path: str) -> bool:
    """Whether `path` answers a GET, so a redirect to it lands on a page."""
    try:
        match = resolve(path)
    except (Resolver404, ValueError):
        return False
    view_class = getattr(match.func, "view_class", None)
    if view_class is not None:
        # A class-based view with no `get` answers a GET with 405.
        return hasattr(view_class, "get")
    allowed = _allowed_methods(match.func)
    if allowed is None:
        return True
    return "get" in allowed


def _landing_page(path: str) -> str:
    """The page to land on after a failed check.

    Not the login page: sending the person back there puts them on the
    form that just failed, and after a sign-in it shows them the form
    again. Not a POST-only endpoint either: a GET there is a 405, and
    that is the dead end this view exists to remove. The dashboard
    stands in for both.
    """
    if path == urlsplit(reverse("login")).path:
        return reverse("dashboard")
    if not _is_getable(path):
        return reverse("dashboard")
    return path


def _same_origin_target(request) -> str:
    """The page a signed-in person should land on after a failed check."""
    referer = request.META.get("HTTP_REFERER", "")
    if not referer:
        return reverse("dashboard")
    try:
        host = request.get_host()
    except Exception:  # noqa: BLE001 — a bad Host header must not 500 here
        return reverse("dashboard")
    if not url_has_allowed_host_and_scheme(
        referer,
        allowed_hosts={host},
        require_https=request.is_secure(),
    ):
        return reverse("dashboard")
    path = urlsplit(referer).path
    if _landing_page(path) != path:
        return reverse("dashboard")
    return referer


def csrf_failure(request, reason=""):
    """Redirect out of a failed CSRF check. Never render Django's 403."""
    log.warning("csrf failure (%s) on %s %s", reason, request.method, request.path)
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        messages.info(request, RETRY_MESSAGE)
        return redirect(_same_origin_target(request))
    login_url = reverse("login")
    next_path = _landing_page(request.path)
    return redirect(f"{login_url}?{urlencode({'next': next_path})}")
