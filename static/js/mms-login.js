/* MMS sign-in form: one submit per rendered form.
 *
 * Django's login() rotates the CSRF secret, so a form rendered before the
 * sign-in is stale the moment it is posted. A second tap on the sign-in
 * button therefore posts a token that no longer matches the cookie, and
 * Django refuses it with a 403 — on a phone that double tap is easy, the
 * second tap lands while the first request is still in flight.
 *
 * So the second submit is dropped here, before it leaves the browser. The
 * button is disabled while the first post is in flight so the state is
 * visible. All user-facing text comes from the button's data attributes,
 * which the template fills from the active locale.
 */
(function() {
  'use strict';

  var form = document.querySelector('form.mms-form');
  if (!form) return;

  var button = form.querySelector('button[type="submit"]');

  function setBusy(isBusy) {
    if (isBusy) {
      form.setAttribute('data-submitting', '1');
    } else {
      form.removeAttribute('data-submitting');
    }
    if (!button) return;
    button.disabled = isBusy;
    button.setAttribute('aria-busy', isBusy ? 'true' : 'false');
    var label = button.getAttribute(isBusy ? 'data-busy-label' : 'data-label');
    if (label) button.textContent = label;
  }

  form.addEventListener('submit', function(e) {
    if (form.getAttribute('data-submitting') === '1') {
      // The first post is still in flight. Posting again would carry a
      // token the sign-in already rotated.
      e.preventDefault();
      return;
    }
    setBusy(true);
  });

  // A page restored from the back/forward cache comes back exactly as it
  // was, so the button is still disabled and the form would refuse every
  // submit. Put it back the way it was found.
  window.addEventListener('pageshow', function(e) {
    if (e.persisted) setBusy(false);
  });
})();
