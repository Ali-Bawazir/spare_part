# Sign in, and survive a double tap

A person signs in with a username and a password. A phone often taps the
sign-in button twice, because the connection is slow and the first tap
looks like it did nothing. The second tap must not take the person to an
error page: the sign-in has already rotated the CSRF token, so the second
post carries a token the server no longer accepts.

## Sub-features

- `sign-in` the person signs in and lands on the dashboard.
- `double-tap` two taps in quick succession post once, not twice.
- `stale-form` a page that was rendered before the sign-in is recovered
  when it is posted, not refused with a bare error page.

## How to get to it (user POV)

- The sign-in page is at `/accounts/login/`. Every other page redirects
  there when the session has ended.
- The sign-in form has `input[name=username]`, `input[name=password]` and
  a `button[type=submit]`.
- A session that has been idle too long ends on the sign-in page with
  "Your session has expired. Please sign in again."

## Driving it with mms_verify.py

Preconditions:

- The app is healthy at `http://127.0.0.1:8765` and `doctor` passed.
- The signed-in user is `manager` with password `demo123`.

All commands below are run from the repository root (`spare_part/`). `$V` is
`.agents/skills/verify-mms/scripts/mms_verify.py`.

- **Sign in.** `$V goto /accounts/login/` opens the page. The harness
  signs in on its own for every other command; the sign-in page is the
  only one that is driven by hand.
- **Tap the button twice.** `$V dblclick "button[type=submit]" --path
  /accounts/login/ --fill "input[name=username]=manager" --fill
  "input[name=password]=demo123"` clicks twice in quick succession and
  reports how many posts the server received. The command prints `POSTs
  sent: 1` and `OK` when the second tap was dropped. A second post is the
  hazard: it carries a token the sign-in already rotated, and the server
  refuses it.
- **Proof.** The command's own output is the proof: one post, answered
  302, and the page it ends on is the dashboard rather than an error
  page. A shot of the dashboard after the double tap is the visual half:
  `$V shot "sign-in-after-double-tap" --path /` with no `console_errors`
  and no `failed_requests` in its `report.json` entry.

## Gotchas

- `dblclick` does not sign in. The page under test is the sign-in page
  itself, and a session that is already signed in cannot show the bug.
  Every other command does sign in.
- The two clicks are 0.15s apart by default (`--gap`). On a fast
  connection the first answer lands before the second tap, so the second
  tap may never leave the browser — the post count is what matters, not
  the error page.
- Django's `login()` rotates the CSRF secret. A page that was rendered
  before the sign-in still holds the old token, so posting it again is
  refused with "CSRF token from POST incorrect". The app answers that
  with a redirect back into the app, not with Django's bare 403 page.
- An application page rewrites its token from the cookie before it
  posts, so a form left open across a sign-in in another tab still
  posts. Without that the post is refused and the form silently does
  nothing — no message, no change, the person fills it in again.
- The sign-in button is disabled while the first post is in flight, and
  its label changes to "Signing in…". The copy comes from the button's
  `data-label` and `data-busy-label` attributes, so it follows the
  active locale.
- A page restored from the back/forward cache comes back with the button
  still disabled. The sign-in script clears that on `pageshow`, so the
  person is not left with a form that refuses to submit.
