"""Authentication backends.

django-axes ships ``AxesStandaloneBackend`` to block locked-out users. It
derives from ``BaseBackend``, whose ``get_user()`` always returns None.

Django stores the backend that authenticated the user in the session
(``BACKEND_SESSION_KEY``) and resolves the user through *that* backend
only. Any session created against the axes backend therefore resolved to
nobody — which is why ``client.force_login()`` produced anonymous
requests and a large part of the test suite failed with "redirected to
login" instead of a real assertion.

This backend keeps the axes lockout behaviour exactly as it was and adds
the session lookup from ``ModelBackend``.
"""
from axes.backends import AxesStandaloneBackend
from django.contrib.auth.backends import ModelBackend


class AxesStandaloneModelBackend(AxesStandaloneBackend, ModelBackend):
    """Axes lockout guard that can also resolve a user from a session.

    ``authenticate()`` is unchanged: it still refuses locked-out users
    before any other backend runs. Only ``get_user()`` is added, so a
    session recorded against this backend resolves to its user.
    """

    def get_user(self, user_id):
        return ModelBackend.get_user(self, user_id)
