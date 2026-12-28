# Cancelling an order on the website from the warehouse picker

## What we need

One endpoint on `1800eichlers.com` that marks an order cancelled. When an order
is cancelled in ShipStation, the warehouse picker already picks that up and
closes the order on its side. Today the website does not hear about it, so the
two systems disagree — at the last count **21 orders** were cancelled in
ShipStation but still open on the website.

We only need to **write** the cancellation. Everything else already works.

## Endpoint

```
POST https://www.1800eichlers.com/api/picking/orders/<order_number>/cancel
```

`<order_number>` is the same number already used in the existing picking feed
(`/api/picking/items/...`), e.g. `555783`.

### Authentication

Same style as the existing picking feed — a shared secret in the path or, if
preferred, a header:

```
Authorization: Bearer <token>
```

Either is fine. We just need it to be a fixed secret we can put in our server
config, not a per-user login.

### Request body

```json
{
  "reason": "Cancelled in ShipStation",
  "cancelled_at": "2026-12-27T14:32:00Z",
  "source": "warehouse_picker"
}
```

All three fields are informational. If the website only needs the order number,
the body can be ignored.

### Response

Success:

```json
{ "ok": true, "order_number": "555783", "status": "cancelled" }
```

Already cancelled — please treat this as success, not an error, so a retry is
safe:

```json
{ "ok": true, "order_number": "555783", "status": "cancelled", "already": true }
```

Not found:

```json
{ "ok": false, "error": "order_not_found" }
```

Cannot be cancelled (already shipped, refunded, etc.):

```json
{ "ok": false, "error": "not_cancellable", "detail": "order already shipped" }
```

Please use the matching HTTP status codes (200, 404, 409).

## Two things that matter

1. **Repeat calls must be safe.** We retry on network failures. Cancelling an
   already-cancelled order should return success, not an error, and must not
   refund twice or email the customer twice.

2. **Tell us if it emails the customer.** If cancelling on the website sends a
   cancellation email, we need to know — these orders were cancelled days ago
   and the customer has already been dealt with. If there is a way to suppress
   it, a `"notify": false` flag in the body would be ideal.

## What happens on our side once it exists

- Our 10-minute ShipStation sync already detects cancellations.
- We add one call to this endpoint per newly cancelled order.
- Failures are logged and retried on the next sync, so a brief outage on either
  side loses nothing.
- Nothing changes for the website's own cancel flow — this is additive.

---

# Part 2: removing a single item from an order

Separate from cancelling a whole order, and just as important.

When an item cannot be supplied, warehouse staff tick **"Ship without"** — the
rest of the order goes out and that item does not. Today the item stays on the
customer's website order, so **the customer can still be charged for something
that was never sent.**

## Endpoint

```
POST https://www.1800eichlers.com/api/picking/orders/<order_number>/items/<sku>/cancel
```

Or, if easier, one call carrying several SKUs:

```json
POST /api/picking/orders/<order_number>/items/cancel
{
  "skus": [
    { "sku": "TF72112", "qty": 1, "reason": "out_of_stock" }
  ]
}
```

Either shape works for us. The second is fewer round trips.

### What it must do

- Remove the item from the order, or mark it cancelled, so it is not fulfilled
- **Adjust what the customer is charged**, or flag it for refund — this is the
  part that matters most
- Leave the rest of the order untouched and still shippable

### Response

```json
{ "ok": true, "order_number": "556619", "cancelled": [{"sku": "TF72112", "qty": 1}] }
```

### Same two rules as above

1. Repeat calls must be safe — do not refund twice.
2. Tell us whether it emails the customer, and give us a way to suppress it if
   so.

### One case to agree on

If **every** item on an order is cancelled this way, nothing ships at all. Our
side now flags those separately rather than treating them as packed. Should the
website cancel the whole order at that point, or leave it open for staff to
handle? We will follow whatever the website does — we just need to know which.

## Questions to us

Ahmad is building the warehouse side and can answer anything about the picker's
behaviour, retry timing, or the payload.
