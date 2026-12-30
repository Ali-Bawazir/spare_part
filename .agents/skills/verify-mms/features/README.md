# MMS verification map

This directory is the maintained source for verifying the user-facing behavior
of the MMS maintenance app. Read this index before driving the app, then use
the matching feature file as the recipe.

## Baseline preconditions

- Launch the app with `python3 .agents/skills/verify-mms/scripts/mms_verify.py launch`
  from the repository root (`spare_part/`). It serves the app on
  `http://127.0.0.1:8765` against a disposable database seeded with
  `seed_demo --full`.
- Run `python3 .agents/skills/verify-mms/scripts/mms_verify.py doctor` before
  driving. A non-zero exit means the instance is not worth driving.
- The signed-in user is `manager` with password `demo123`, unless the
  recipe says otherwise. The five demo roles are `operator`, `supervisor`,
  `technician`, `manager`, `procurement`.
- The seed creates machines `PRESS-01` (Line A — Press 1) and `CONV-02`
  (Line B — Conveyor 2), parts `BELT-100` (Drive belt 100), `GREASE-5L`
  (Grease 5L, the only one an operator may self-consume) and `FILTER-A1`
  (Air filter A1, deliberately below its minimum stock level), the tools
  `TORQUE-01` and `MULTI-02`, and the supplier `Local Parts Co`.
- Never drive an instance that this run did not start.

## Driving conventions

- Start every recipe from the baseline state unless its preconditions say
  otherwise. Launch a fresh instance rather than repairing a used one.
- Prefer ids, `name=` attributes and CSS classes over visible text. The UI
  is bilingual and flips to RTL under Arabic, so English text is not a
  stable handle.
- Select an option by its value, never by its label: option labels carry
  live data such as `— In stock: 9`.
- Find the record you need with `links "<path-prefix>"` instead of assuming
  a primary key. Keys are seeded and shift between runs.
- Treat every command as literal. Keep quoted names and flags unchanged.
- A rejected form re-renders the page silently. After a submit, assert the
  outcome — a new row, a changed status, a changed quantity — not that the
  click happened.
- Restore seeded data after a mutation when a later recipe depends on it.
  Do not remove proof artifacts during cleanup.

## Proof and skip reporting

- Capture the user action and the resulting state, not only the final
  screen.
- A proof is a screenshot of the page that shows the result plus the
  `report.json` entry for that page.
- Mutation proof includes a read-only second view of the stored value: the
  stock row after a receipt, the cost card after a part issue.
- Record the feature ID and entry point used with every artifact.
- Report an unreachable path with the attempted command and the unmet
  precondition. Do not report a skipped entry point as verified through a
  different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the
user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with mms_verify.py` starts with `Preconditions:` and uses
   labeled bullets that pair each user action with an exact command and
   observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, stable
handles, required state, commands, and observable proof.

## Features

- [Report an issue and close the work order](./report-issue-and-close-work-order.md)
  covers reporting, validation, conversion to a work order, assignment, the
  part request and approval pipeline, warehouse issue, review and closure.
- [Raise a purchase request and receive the goods](./purchase-request-to-received-order.md)
  covers the request, the order that answers it, sending it, and receiving
  into stock.
- [Log consumables](./log-consumables.md) covers operator self-service and
  the supervisor's issue to an operator.
- [Run a preventive-maintenance checklist](./preventive-maintenance-cycle.md)
  covers the plan, the technician's checklist, and the manager's review.
- [Sign in, and survive a double tap](./sign-in.md) covers the sign-in
  itself, the double tap on the sign-in button, and the recovery of a
  page that was rendered before the sign-in.
