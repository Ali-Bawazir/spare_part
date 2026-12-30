---
name: verify-mms
description: "Drive the MMS maintenance app (Django) the way a user does and prove each user-facing feature works: report an issue and close the work order, raise a purchase request and receive the goods, log consumables, run a preventive-maintenance checklist. Use for /verify-mms, \"prove the MMS works\", \"verify the app end to end\", or when a change to spare_part must be shown working in a browser."
---

# Verify MMS

Drive the MMS app in a real browser and prove the user-facing features work.
Every recipe in `features/` is a sequence of commands against a running
instance; the map is the maintained source for what "works" means.

## Surface

The MMS is a Django web app at `spare_part/` in this repository. The user
surface is a bilingual (English/Arabic) web UI served by `manage.py
runserver`. Roles: `operator`, `supervisor`, `technician`, `manager`,
`procurement`, `super_admin`.

## Launch

Run every command from the repository root (`spare_part/`).

```bash
python3 .agents/skills/verify-mms/scripts/mms_verify.py launch
```

This prepares a disposable run, seeds it, and starts the server on
`http://127.0.0.1:8765`. It prints the run directory and the evidence
directory.

What `launch` does, in order:

1. Creates `<repo>/.devtools-screenshots/verify-mms/<run-id>/` with
   `evidence/` (kept) and `scratch/` (removed on `stop`).
2. Migrates a **disposable** SQLite database at `<run>/scratch/db.sqlite3`
   and seeds it with `manage.py seed_demo --full`.
3. Starts `manage.py runserver 127.0.0.1:8765 --noreload` with
   `DJANGO_SETTINGS_MODULE=verify_settings`.

The repository's own `db.sqlite3` and `media/` are never opened:
`scripts/verify_settings.py` redirects the database and media root into the
run's scratch directory. Nothing in a verification run can dirty your working
tree.

**Port.** 8765 by default, so a verification run never collides with your
dev server on 8000. Pass `--port` to `launch` if 8765 is taken.

**Readiness** is `GET /health/` returning `{"status": "ok", "db": "ok"}`.
The launch waits for that, so a returned "Ready" means the app and its
database both answer.

## Doctor

Run this before every drive, and again after anything looks wrong:

```bash
python3 .agents/skills/verify-mms/scripts/mms_verify.py doctor
```

It checks, and prints one line per check:

- the health endpoint answers `status: ok` and `db: ok`;
- the disposable database exists and is not empty;
- the seed produced users, machines and issues (a non-zero count for each);
- django-axes has not locked the demo account;
- a real sign-in as `manager` reaches the dashboard.

Exit code is non-zero when any check fails, so a failed doctor stops a run.

## Drive

Every browser command is a separate process that reuses the saved session, so
a recipe is a sequence of commands that read like steps:

```bash
mms_verify.py goto /work-orders/          # open a page and remember it
mms_verify.py links "/work-orders/"       # list the hrefs on that page
mms_verify.py text "h1"                   # print the text of one element
mms_verify.py click "a[href='/x/']"       # click the first match
mms_verify.py fill "#id_field" "value"    # type into an input
mms_verify.py select "#id_pick" "value"   # choose an option in a <select>
mms_verify.py options "#id_pick"          # list a <select>'s options
mms_verify.py count "table tbody tr"      # count matching elements
mms_verify.py attr "a" "href"             # print one attribute
mms_verify.py wait "#id_thing"            # wait for an element
mms_verify.py messages                    # print the flash messages
mms_verify.py dblclick "button[type=submit]" --path /accounts/login/ \
    --fill "input[name=username]=manager" --fill "input[name=password]=demo123"
mms_verify.py shot "name" --phone         # capture a screenshot + page health
```

`dblclick` clicks twice in quick succession, the way a phone double tap
lands, and reports how many posts the server received. It is the only
command that does not sign in first: the page under test is the sign-in
page itself. See `features/sign-in.md`.

`goto` remembers the page; later commands act on it unless given `--path`.
Each command prints the URL it ended on, so a recipe can assert where it is.

**A form is one command.** Values a user types live on the page they typed
them into, so `submit` opens the page once, applies the values, and clicks
the button. A chain of separate `fill` and `click` commands reloads the page
between them and loses the earlier values:

```bash
mms_verify.py submit --path /issues/new/ \
    --set "#id_machine=1" \
    --set "#id_description=belt squeal on startup" \
    --click "#submit-btn"
```

`submit` prints the flash messages the action left, and `--set` takes a
`selector=value` pair (split on the last `=`, so a selector may contain one).
A `<select>` is set by value; a checkbox is set with `--set "@name=value"`.
`--click` is repeatable and the clicks happen in the order they are given,
so a form can tick a checkbox and submit in one command.

**Roles are part of the page.** A technician's part-request form is only on
the work order page for the assigned technician; a manager's forms are only
on it for a manager. Pass `--user` to act as another seeded role, and the
role is remembered for the next command:

```bash
mms_verify.py submit --user technician --path /work-orders/4/ \
    --click "form[action$='/request-part/'] button[type=submit]"
```

**Discover IDs, never assume them.** Primary keys are seeded and shift as
the database grows. Find the row you want with `links`:

```bash
mms_verify.py goto /issues/
mms_verify.py links "/issues/"
```

**Selectors are ids, names and classes — never English text.** The UI
switches to Arabic and flips to RTL when `django_language=ar`, so any
assertion on visible English breaks the moment the locale changes.

**Prefer the value over the label of a `<select>`.** Option labels carry
live data (`Grease 5L (GREASE-5L) — In stock: 9`), so they change as stock
moves. Read the options, then select by value:

```bash
mms_verify.py options "#id_part"     # value <TAB> label
mms_verify.py select "#id_part" "8"
```

**Form errors are silent.** A rejected form re-renders the page with no
message. After a submit, assert the outcome (a new row, a changed status),
not that the click happened. `submit` prints the flash messages; if there
are none, the form was refused.

## Evidence

`shot` writes to the run's `evidence/` directory:

- `<name>-desktop.png` (1440×900, full page) and `<name>-phone.png` (390×844)
  with `--phone`;
- `report.json`, appended with one entry per shot: the URL, the page title,
  whether the page scrolls sideways, the elements that stick out past the
  viewport, up to five console errors and up to five failed requests.

A proof is the action *and* the resulting state. Capture the page that
shows the result (a work order with its cost posted, a stock row with the
new quantity), not just the form you filled in.

The horizontal-overflow check is the app's own recurring bug class: a wide
table inside a card with `overflow:hidden` is unreachable on a phone. Read
`overflow_offenders` in `report.json` — a non-empty list is a finding, not
noise. It only counts content that sticks out to the **right**; the hidden
off-canvas menu sticks out to the left, and that is the design.

## Cleanup

```bash
python3 .agents/skills/verify-mms/scripts/mms_verify.py stop
```

Stops the server it started (by its recorded pid, never by process name) and
removes the scratch directory — the disposable database and the temporary
media. The `evidence/` directory stays: proof survives the teardown.

Use `--keep-evidence` to keep the scratch state too, when a failure needs
the database that produced it.

If a run was interrupted and the port is still held, the pid is in
`<run>/server.log`'s run directory and in `.devtools-screenshots/verify-mms/current.json`.
Do not kill by process name.

## Helpers

`scripts/mms_verify.py` is the harness. Run it with `--help` for the full
list. It is a Python script using the Playwright sync API against the
installed Google Chrome, the same pattern as the repository's own
`scripts/ui_review.py`.

`scripts/verify_settings.py` is the Django settings shim. It forces DEBUG
on (the demo seed refuses to run otherwise, and the dev server serves
static and media), redirects `DATABASES` and `MEDIA_ROOT` into the run's
scratch directory, and quiets the Django SQL log. Use it directly when you
need the app in a shell:

```bash
MMS_VERIFY_DIR=/tmp/mms-scratch \
DJANGO_SETTINGS_MODULE=verify_settings \
PYTHONPATH=.agents/skills/verify-mms/scripts:. \
python3 manage.py shell
```

## Baseline preconditions

- The seed creates users `operator`, `supervisor`, `technician`, `manager`,
  `procurement`, all with password `demo123`, plus machines `PRESS-01` and
  `CONV-02`, parts `BELT-100`, `GREASE-5L`, `FILTER-A1`, the tools
  `TORQUE-01` and `MULTI-02`, and the supplier `Local Parts Co`.
- `GREASE-5L` is the only part with operator self-service enabled.
- `FILTER-A1` starts below its minimum stock level, so it is the part to
  use for the procurement flow.
- The password is the one `seed_demo` creates. The docs under
  `docs/scenarios/` say `test1234`; that is stale. Never hardcode a
  password: read it from the seed or use `demo123`.
- django-axes locks an account after 5 failed logins for 15 minutes. A
  broken selector loop can lock the demo user; `doctor` reports it, and
  `manage.py axes_reset` clears it.

## Gotchas

- The Django test suite has a large set of pre-existing failures (59 in
  `CONTEXT.md`; 85 measured in this workspace on 2026-12-30, 37 failures
  and 48 errors). "Suite green" is not this skill's gate — the browser
  is. Do not report a test-suite failure as a verification failure, and
  do not report a browser pass as a suite pass.
- `check_i18n` currently exits non-zero (a stale English catalogue). Not
  this skill's gate either.
- The UI is bilingual. `templates/base.html` switches locale by POSTing to
  `/i18n/setlang/`; the whole page flips to RTL under Arabic.
- Work order numbers (`WO-1`, `WO-2`) are sequential and change between
  runs. Never assert on one.
- Part stock is per site. `Inventory` is the truth; `SparePart.quantity_on_hand`
  is a denormalised cache. A part with no `Inventory` row looks like it has
  no stock anywhere.
- The sign-in page is the one page `dblclick` drives: every other
  command signs in first, and a session that is already signed in cannot
  show the double-tap bug. See `features/sign-in.md`.
- A template that prints a CSS class name as visible text is broken.
  The work order health card used to print `mms-badge--success">` where a
  badge should be; if that string appears on a page again, the template
  has regressed.

## Maintenance

Keep this skill and its feature map honest with
`/maintain-verification-skill`. Only edit this skill's own directory —
never product code during a verification pass.
