# Run a preventive-maintenance checklist

A manager keeps a preventive-maintenance plan for a machine; a technician
works the checklist the plan produces; the manager reviews what the
technician did and approves or returns it.

## Sub-features

- `plan-list` the manager sees the plans and the machine each covers.
- `plan-detail` the plan page carries the actions: assign, pause, run now,
  archive.
- `pm-execute` the technician opens the execution, ticks the checklist and
  writes notes.
- `pm-submit` completing the execution sends it for review.
- `pm-review` the manager sees the technician's checklist and the notes.
- `pm-approve` the manager approves the execution.

## How to get to it (user POV)

- **Preventive Maintenance → Dashboard** in the sidebar for the manager;
  **Dashboard**, **Today's Schedule**, **Reviews**, **Plans** and
  **Templates** below it.
- **My PMs** for the technician.
- A plan is reached from **Plans**; an execution from **My PMs** or from
  **Today's Schedule**.

## Driving it with mms_verify.py

Preconditions:

- The app is healthy at `http://127.0.0.1:8765` and `doctor` passed.
- The seeded plan exists: `PMT-MONTHLY-PRESS-01` on machine `PRESS-01`,
  monthly, already overdue.
- The seed creates the plan but no execution. The manager spawns one with
  **Run Now** on the plan.
- The signed-in user is `manager` for the plan and the review,
  `technician` for the execution.

All commands below are run from the repository root (`spare_part/`). `$V` is
`.agents/skills/verify-mms/scripts/mms_verify.py`.

- **See the plan.** Run `$V goto /preventive/manage/plans/` and
  `$V text "table"`. The table has a row per plan: the machine, the
  template title, the due date and its status.
- **Open the plan.** Run `$V goto /preventive/manage/plans/<plan>/`. The
  page carries four action forms: `assign/`, `pause/`, `run-now/` and
  `archive/`.
- **Spawn the execution.** Run `$V submit --user manager --path
  /preventive/manage/plans/<plan>/ --click "form[action$='/run-now/']
  button[type=submit]"`. The page shows `Maintenance scheduled for now.`
- **Check today's schedule.** Run `$V goto /preventive/manage/today/`. It
  lists the execution that was just spawned.
- **Find the execution.** Run `$V goto /preventive/my/ --user technician`.
  The page groups the work into Today, Upcoming and Completed; the
  execution just spawned is under Today.
- **Open the execution.** Run `$V goto /preventive/my/<execution>/ --user
  technician`. The page shows the elapsed timer, the expected duration, the
  checklist, the notes field `#notes`, and the **Complete Maintenance**
  button.
- **Fill the checklist.** Each checklist item is a checkbox with the id
  `checklist_<n>` and an optional note field `note_<n>`. Run
  `$V click "#checklist_0"` for each item the page renders.
- **Complete it.** Run `$V submit --user technician --path
  /preventive/my/<execution>/ --set
  "#notes=VERIFY-RUN: greased and inspected." --click
  "button[value='complete']"`. The browser posts to the execution and lands
  back on `/preventive/my/`.
- **Review it.** Run `$V goto /preventive/manage/reviews/ --user manager`
  and `$V text "main"`. The page shows the pending execution, the
  technician's checklist and the notes that were typed, with **Approve** and
  **Return**.
- **Approve it.** The review page's approve action posts to
  `/preventive/manage/reviews/<execution>/approve/`. Run `$V submit --user manager --path
  /preventive/manage/reviews/ --click "form[action*='/approve/']
  button[type=submit]"`. The page shows the approval confirmation, and the
  execution leaves the pending list.
- **Proof.** Run `$V shot "pm-review" --user manager --path
  /preventive/manage/reviews/ --phone` before approving, so the screenshot
  shows the pending execution with the technician's notes. Its
  `report.json` entry must have no `console_errors` and no
  `failed_requests`.

## Gotchas

- `run-now/` refuses to spawn a second execution while one is open: the
  page says `already has an open execution`. The seed creates the plan but
  no execution, so a fresh instance needs `run-now` once.
- The complete button posts to the execution's own URL, so address it by
  its value (`button[value='complete']`) rather than by a form-scoped
  selector. The button and the Photos card sit inside `#mms-app`; if they
  escape it, the template has an unbalanced `</div>` again, and on a phone
  the button ends up under the fixed bottom navigation.
- The checklist is optional. When the plan's template has no checklist
  items the page renders no checkboxes, and the notes field alone is
  enough to complete the execution.
- Notes count as completion. An execution with no checklist ticked and no
  notes is refused.
- The technician's page is `/preventive/my/<execution>/`, not
  `/pm/wo/<pk>/`. The legacy `/pm/` routes are a different, older
  lifecycle.
- The seeded plan is already overdue, so it shows in **Today's Schedule**
  and the manager's dashboard without any setup.
- The template's checklist items are seeded empty; `manager` sees an empty
  checklist until a template is given items on
  `/preventive/manage/templates/<id>/edit/`.
