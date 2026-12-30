# Log consumables

An operator logs the consumables they used at their machine without a work
order, and a supervisor issues a consumable to an operator from the same
page. The usage is recorded twice: as a business assignment and as a stock
movement.

## Sub-features

- `consume-self` an operator logs their own usage of an approved
  consumable.
- `consume-stock` the site's stock falls by the logged quantity.
- `issue-to-operator` a supervisor issues a consumable to an operator.
- `consume-period` the page shows the usage over a chosen period.

## How to get to it (user POV)

- **Consumables** in the sidebar.
- The page's period links (`?period=7`, `?period=30`) narrow the history.

## Driving it with mms_verify.py

Preconditions:

- The app is healthy at `http://127.0.0.1:8765` and `doctor` passed.
- `GREASE-5L` (Grease 5L) exists with operator self-service enabled. It is
  the only part in the seed that has it.
- The signed-in user is `operator` for self-service, `manager` or
  `supervisor` for issuing to an operator.

All commands below are run from the repository root (`spare_part/`). `$V` is
`.agents/skills/verify-mms/scripts/mms_verify.py`.

- **Read the stock before.** Run `$V goto /stock/` and `$V text "table"`.
  The `GREASE-5L` row shows the available quantity.
- **Log the usage.** The self-service form has the part select
  `#id_consume_part`, the quantity `#id_quantity`, the optional machine
  `#id_machine_id` and the note `#id_note`. Run `$V options
  "#id_consume_part"` to read the values, then `$V submit --user operator
  --path /consumables/ --set "#id_consume_part=<value of GREASE-5L>" --set
  "#id_quantity=1" --click "main form button[type=submit]"`. The page shows
  `Logged 1 x Grease 5L.`
- **Confirm the stock fell.** Run `$V goto /stock/` and `$V text "table"`.
  The `GREASE-5L` row now shows one less than before.
- **Issue to an operator.** The issue form has the operator select
  `#id_consumed_by`, the part select `#id_issue_part`, the quantity
  `#id_quantity` and the note `#id_note`. Run `$V options
  "#id_consumed_by"`, then `$V submit --user manager --path
  /consumables/ --set "#id_consumed_by=<value of operator>" --set
  "#id_issue_part=<value of GREASE-5L>" --set "#id_quantity=1" --click
  "main form button[type=submit]"`. The page shows the issue confirmation
  and the stock falls again.
- **Proof.** Run `$V shot "consumable-logged" --user manager --path
  /consumables/ --phone`. The screenshot shows the consumables page after
  the log, and its `report.json` entry must have no `console_errors` and no
  `failed_requests`.

## Gotchas

- `GREASE-5L` is the only part with `allow_operator_consumption` set. A
  part that is merely `is_consumable` does not appear in the operator's
  dropdown — the self-service page lists nothing and the recipe fails at
  the first `--set`.
- The two forms on the page both have a quantity field named `quantity`.
  Scope the selector to the form you mean, e.g.
  `form:has(#id_consumed_by) #id_quantity`.
- The page renders the issue form only for a role with the
  `issue_consumables` capability. As `operator` it is absent; as `manager`
  it is present.
- Logging the same consumable twice within 5 seconds is refused as a
  duplicate. A recipe that submits twice in a row sees the second one
  rejected with no change to the stock.
- The stock is per site. The seeded site's quantity is what moves.
- The `?period=7` and `?period=30` links are query parameters on the same
  page; use `goto /consumables/?period=30`.
