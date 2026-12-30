/* MMS: keep the CSRF token on the page in step with the cookie.
 *
 * The cookie holds the CSRF secret; the hidden inputs hold a masked copy
 * of it. The copy goes stale when the secret rotates — a sign-in rotates
 * it, and a page restored from the back/forward cache keeps the copy it
 * was rendered with. A stale copy is refused with a 403.
 *
 * On a restore from the back/forward cache the page comes back the way it
 * was, values intact, so the copy is rewritten from the live cookie rather
 * than reloading the page and losing what the person typed. On a submit the
 * same rewrite runs, which covers a secret rotated in another tab.
 *
 * The cookie's secret is itself a valid token: Django compares a secret of
 * CSRF_SECRET_LENGTH characters directly, and only unmasks a value of
 * CSRF_TOKEN_LENGTH characters. So the cookie's own value goes in the
 * field, and a cookie of the longer length is left alone — that one would
 * be unmasked, and would not match.
 */
(function() {
  'use strict';

  function cookieToken() {
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : '';
  }

  function resync() {
    var token = cookieToken();
    if (!token || token.length === 64) return;
    var inputs = document.querySelectorAll('[name=csrfmiddlewaretoken]');
    for (var i = 0; i < inputs.length; i++) {
      inputs[i].value = token;
    }
  }

  window.addEventListener('pageshow', function(e) {
    if (e.persisted) resync();
  });

  // The form is serialized after this event, so the value written here is
  // the value that is posted.
  document.addEventListener('submit', resync, true);
})();
