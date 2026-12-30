# Report an issue and close the work order

An operator reports a machine problem, a manager validates it and turns it
into a work order, a technician works it and asks for the parts he needs, the
manager approves and the warehouse issues them, and the manager closes the
job. Every step of the maintenance cycle, through the browser, on the seeded
demo data.

## Sub-features

- `issue-report` an operator reports a problem against a machine.
- `issue-validate` a manager validates the issue and sets its priority.
- `wo-from-issue` a validated issue becomes a work order.
- `wo-assign` a manager assigns a technician.
- `wo-part-request` a technician requests a part on their own work order.
- `wo-part-approve` a manager approves the request and the stock is reserved.
- `wo-warehouse-issue` the warehouse issues the part and the stock is gone.
- `wo-start` the technician starts the work and the labor clock runs.
- `wo-submit` the technician submits the work for review.
- `wo-close` the manager accepts the work and the work order is closed.
- `wo-cost` the cost card shows the parts actually issued.

## How to get to it (user POV)

- **Issues** in the sidebar, then **Report issue**.
- **Work orders** in the sidebar; the manager's queue, or
  **My queue** for a technician.
- A work order is reached from the work order list, from the issue it came
  from, or from **My PMs**.

## Driving it with mms_verify.py

Preconditions:

- The app is healthy at `http://127.0.0.1:8765` and `doctor` passed.
- The seeded users exist: `manager`, `technician`, `operator`.
- The seeded machines `PRESS-01` and `CONV-02` exist.

All commands below are run from the repository root (`spare_part/`). `$V` is
`.agents/skills/verify-mms/scripts/mms_verify.py`.

- **Report the issue.** Sign in as `manager` and open the report form. Run
  `$V submit --path /issues/new/ --set "#id_machine=1" --set
  "#id_description=VERIFY-RUN: belt squeal on startup" --click "#submit-btn"`.
  The machine selector is `#id_machine` and the description is
  `#id_description`. The browser ends on `/issues/`.
- **Find the new issue.** Run `$V goto /issues/` then
  `$V links "/issues/"`. The new issue is the highest number; note it as
  `<issue>`. The recipes below use `/issues/<issue>/`.
- **Read the issue back.** Run `$V goto /issues/<issue>/` and
  `$V text "main"`. The page shows `Status`, `Priority` and `Description`,
  and `Linked WO` is `—`.
- **Validate it.** The priority selector is `#id_priority` (values `low`,
  `medium`, `high`, `critical`). Run `$V submit --path
  /issues/<issue>/validate/ --set "#id_priority=high" --click
  "button[type=submit]"`. The browser ends on `/issues/`.
- **Confirm the validation.** Run `$V goto /issues/<issue>/` and
  `$V text "main"`. `Status` reads `Validated`, `Priority` reads `HIGH`, and
  `Validated By` names the manager.
- **Create the work order.** Run `$V submit --path
  /work-orders/from-issue/<issue>/ --click "button[type=submit]"`. The page
  has one `button[type=submit]`. The browser ends on `/work-orders/<wo>/`.
- **Confirm the work order.** On that page, `Lifecycle` reads `Assigned` and
  the work details show the issue description.
- **Assign a technician.** The assign form on the work order page has the
  technician selector `#id_technician`; its option value is the user's id.
  Run `$V options "#id_technician"` to read it, then `$V submit --user
  manager --path /work-orders/<wo>/ --set "#id_technician=<value>" --click
  "form[action$='/assign/'] button[type=submit]"`. The page shows
  `Technician assigned.`
- **Confirm the assignment.** Run `$V text "table"` and read the
  assignment row: the technician's name, `Assigned`, a timestamp and
  `Assigned by manager`.
- **Request a part (as the technician).** The part request form has the
  part selector `#part-select` (its options carry `— In stock: N`, so read
  them with `$V options "#part-select"` and pick by value), the quantity
  `#quantity-input` and the note `#note-input`. Run `$V submit --user
  technician --path /work-orders/<wo>/ --set "#part-select=<value>" --set
  "#quantity-input=2" --click
  "form[action$='/request-part/'] button[type=submit]"`. The page shows
  `Part request submitted (2 × Grease 5L). Awaiting manager approval.`
- **Approve the request (as the manager).** The decide form on the work
  order page is `form[action*='decide-part']` and its action selector is
  `#wo-part-action` (`approve`, `edit`, `reject`). Run `$V submit --user
  manager --path /work-orders/<wo>/ --set "#wo-part-action=approve" --click
  "form[action*='decide-part'] button[type=submit]"`. The page shows
  `Approved 2.000 × Grease 5L — stock deducted.`
- **Issue it from the warehouse (as the manager).** The warehouse form on
  the same page posts to an action ending `/warehouse/`. Run `$V submit
  --user manager --path /work-orders/<wo>/ --click
  "form[action*='/warehouse/'] button[type=submit]"`. The page shows
  `Issued 2.000 × Grease 5L. Stock: 7.000 remaining.`
- **Confirm the line is issued.** Run `$V text "table"` and read the parts
  row: the part, the quantity, the status `Issued`, the requester, the
  approver and `Issued — not amendable`.
- **Start the work (as the technician).** Run `$V submit --user technician
  --path /work-orders/<wo>/ --click "form[action$='/start/']
  button[type=submit]"`. The page shows `Work started.`, `Lifecycle` reads
  `In progress`, and `Started:` carries a timestamp.
- **Submit for review (as the technician).** Run `$V submit --user
  technician --path /work-orders/<wo>/ --click "form[action$='/submit/']
  button[type=submit]"`. The page shows `Submitted for manager review.` and
  `Lifecycle` reads `Pending review`.
- **Close the work order (as the manager).** The close form posts to an
  action ending `/close/` and has two buttons: `approve` (Approve & Close)
  and `reject` (Return to Technician). Run `$V submit --user manager
  --path /work-orders/<wo>/ --click "form[action$='/close/']
  button[value='approve']"`. The page shows `Work order closed.` and
  `Lifecycle` reads `Closed`.
- **Proof.** Run `$V shot "work-order-closed" --user manager --path
  /work-orders/<wo>/ --phone`. The screenshot shows the closed work order
  with its cost. The `report.json` entry must have no `console_errors` and
  no `failed_requests`, and `horizontal_scroll` must be false on both
  viewports.
- **Cost check.** Run `$V text "main"` and read the cost card:
  `Total cost: 70.00 SAR` for two Grease 5L at 35 each, and
  `Material (issued)` carries the same amount.

## Gotchas

- A form is one page load. Use `submit`, not a chain of `fill` and
  `click`: separate commands reload the page between them and lose the
  earlier values.
- `issue_form.html` also renders a failure-mode select, a component select
  and a file input. Only `#id_machine` and `#id_description` are required.
- The machine select's options read `Line A — Press 1 (PRESS-01)`. Select
  by value (`1`), not by label. `$V options "#id_machine"` lists the
  values.
- `validate/` is a POST-only action. Opening it with a GET returns 405.
  Drive it from its own page, which renders the form.
- `assign/`, `start/`, `submit/`, `close/`, `issue-part/`, `request-part/`
  and `decide-part/` are all POST-only for the same reason.
- The role matters: the technician's part-request form is only on the work
  order page for the assigned technician, and the manager's forms are only
  on it for a manager. Pass `--user` to act as another role; the role is
  remembered for the next command.
- The manager's direct-issue form (`issue-part/`) requires `invoice_ref`.
  Leaving it empty makes the form invalid, and the failure is silent: the
  page comes back with no message and no new row.
- The direct-issue form's part select is `#id_manager_issue_part`; the
  technician's request form uses `#part-select`. They are different forms
  with different ids.
- The technician's part request is refused on a work order that is not
  assigned to them, and on a closed one.
- After the manager approves a request the row reads `Allocated`; only the
  warehouse issue turns it into `Issued`. A proof that stops at `Allocated`
  has not proven the stock moved.
- The work order health card shows the open blockers count in a badge.
  The badge is an element with a class, not text that prints a class
  name; if a class name appears as text on the page, the template is
  broken again.
- django-axes locks `technician` or `manager` after 5 failed logins for 15
  minutes. A wrong password in a recipe locks the account the doctor then
  reports as locked.
