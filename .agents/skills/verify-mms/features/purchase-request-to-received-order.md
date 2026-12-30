# Raise a purchase request and receive the goods

A manager raises a request for a part that is short, a procurement officer
turns it into an order against the supplier, sends the order, and receives
the goods into stock.

## Sub-features

- `pr-raise` a manager raises a request with a line for a part.
- `po-from-pr` a procurement officer creates an order that answers the
  request's line.
- `po-send` the order is marked as sent to the supplier.
- `po-receive` the officer receives the goods in good condition against the
  order's line.
- `po-stock` the received quantity reaches the site's stock.
- `po-line-status` the request's line moves from pending to received.

## How to get to it (user POV)

- **Purchase Requests** in the sidebar, then **New**.
- **Purchase Orders** in the sidebar, then **New**.
- A purchase order is reached from the order list, from the request it
  answers, or from the purchase order's PDF.

## Driving it with mms_verify.py

Preconditions:

- The app is healthy at `http://127.0.0.1:8765` and `doctor` passed.
- `FILTER-A1` (Air filter A1) exists and is below its minimum stock level.
- The supplier `Local Parts Co` exists.
- The signed-in user is `manager` for the request and `procurement` for the
  order.

All commands below are run from the repository root (`spare_part/`). `$V` is
`.agents/skills/verify-mms/scripts/mms_verify.py`.

- **Read the stock before.** Run `$V goto /stock/` and
  `$V text "table"`. The `FILTER-A1` row shows its available quantity (4
  after the seed) and the `Low` flag.
- **Raise the request.** The notes field is `#id_notes`; the first line's
  part select is `#id_lines-0-part`, its quantity is
  `#id_lines-0-quantity`, and its optional work order is
  `#id_lines-0-work_order`. Run `$V options "#id_lines-0-part"` to read the
  values, then `$V submit --user manager --path /procurement/new/ --set
  "#id_lines-0-part=<value of FILTER-A1>" --set "#id_lines-0-quantity=10"
  --set "#id_notes=VERIFY-RUN: filters for the press line" --click "main
  form button[type=submit]"`. The page shows `Purchase request sent to
  procurement.` and the browser ends on `/procurement/`.
- **Find the request.** Run `$V goto /procurement/` then
  `$V links "from-pr"`. The **Create PO** link carries the request's id
  (`/procurement/purchase-orders/from-pr/<pr>/`); the new request is the
  highest number. Note it as `<pr>`. The **Create PO** link is the handle
  to use — the list's own row links only offer the request's PDF.
- **Create the order.** Sign in as `procurement` and open the new order
  page. It lists the request's pending lines with a `selected_prs`
  checkbox per line — that checkbox is what links the order line back to
  the request, and without it the order has no allocation and nothing can
  be received against it. Run `$V submit --user procurement --path
  /procurement/purchase-orders/new/ --click "input[name=selected_prs]"
  --set "#id_supplier=<value of Local Parts Co>" --set
  "#id_invoice_ref=INV-VERIFY-PO" --click "main form button[type=submit]"`.
  `--click` is repeatable and the clicks happen in the order given: the
  checkbox is ticked before the form is submitted. The page shows
  `Purchase order PO-... created.` and the browser ends on
  the order page. Read the order's number from the URL.
- **Send it.** The send form on the order page posts to an action ending
  `/mark-sent/`. Run `$V submit --user procurement --path
  /procurement/purchase-orders/<po>/ --click
  "form[action$='/mark-sent/'] button[type=submit]"`. The page shows
  `PO PO-... marked as sent.`
- **Receive the goods.** The receipt form carries one `good_qty_<allocation>`
  input per allocation on the order's lines, a `damaged_qty_` and a
  `rejected_qty_` beside it, and a hidden `receive_token` that makes a
  double submit harmless. Run `$V submit --user procurement --path
  /procurement/purchase-orders/<po>/receive/ --set
  "input[id^='good_qty_']=10" --set
  "input[name=supplier_invoice_ref]=SUP-INV-VERIFY-1" --click "main form
  button[type=submit]"`. The page shows `Received: FILTER-A1 (10g/0d/0r)`.
- **Proof of stock.** Run `$V goto /stock/` and `$V text "table"`. The
  `FILTER-A1` row now shows 14 (4 + 10) and the `Low` flag is gone.
- **Proof.** Run `$V shot "po-received" --user procurement --path
  /procurement/purchase-orders/<po>/ --phone`. The screenshot shows the
  received order; its `report.json` entry must have no `console_errors` and
  no `failed_requests`.

## Gotchas

- A purchase request is a document with **lines**. The part and the
  quantity live on a line (`#id_lines-0-part`, `#id_lines-0-quantity`),
  not on the request itself.
- Creating the order by picking the part in `#id_items-0-part` does not
  link it to the request. The `selected_prs` checkbox is what creates the
  allocation, and the receive page shows no rows without one.
- `--click` takes one selector. It is repeatable, and the clicks happen in
  the order they are given, so tick the checkbox and submit in one
  command.
- The order's item formset starts empty on `/purchase-orders/new/`. A
  request's line is added by ticking its checkbox, not by typing the part.
- The receive page is keyed by **allocation**, not by order line, so the
  input ids carry the allocation's id. Fill every `good_qty_` input the page
  renders; there is one per destination.
- The receipt is idempotent: it carries a one-time token, so submitting it
  twice changes nothing the second time.
- `FILTER-A1` starts below its minimum stock level, which is what makes it
  the right part for this flow. `BELT-100` is in stock and would not need
  ordering.
- The order's status must be `sent` before it can be received.
