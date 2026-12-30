# wWarehouse picker: cancel an order

Marks a website order cancelled when it was cancelled in ShipStation.

```
POST https://www.1800eichlers.com/api/picking/orders/{order_number}/cancel
Authorization: Bearer <key>
Content-Type: application/json
```

The key is sent separately. Keep it in the server config only.

## Body (all optional)

```json
{
  "reason": "Cancelled in ShipStation",
  "cancelled_at": "2026-12-27T14:32:00Z",
  "source": "warehouse_picker",
  "notify": false
}
```

`notify`: `false` \= the customer gets no email. Left out or `true` \= the customer gets the usual cancellation email. The store's own staff email goes out either way. The other fields are saved on the order.

## Answers

| HTTP | Body | What to do |
| :---- | :---- | :---- |
| 200 | `{"ok": true, "order_number": "555783", "status": "cancelled"}` | Done |
| 200 | `{"ok": true, "order_number": "555783", "status": "cancelled", "already": true}` | Was cancelled before; nothing was done again |
| 401 | `{"ok": false, "error": "unauthorized"}` | Key missing or wrong |
| 404 | `{"ok": false, "error": "order_not_found"}` | Final: don't retry |
| 409 | `{"ok": false, "error": "not_cancellable", "detail": "..."}` | Final: don't retry. Show it to staff |
| 429, 5xx, no answer |  | Retry on the next sync |

## What cancelling does

It is the website's own cancel: the card is released (or refunded when it was already charged), gift cards get their balance back, the stock is put back and the POS is told. Repeating a call never does any of this twice.

## When it answers 409

ShipStation also shows "cancelled" for orders that were shipped, picked up or returned. Only an order that is still waiting is cancelled, so these are refused:

- `order already shipped`  
- `order is ready` (or `accepted`, `inTransit`, `returned`, ...)  
- `order already has a refund or a return`  
- `order has a personalized, digital or gift card item; cancel it in admin`  
- `a Simcha Kiosk box holds several orders; cancel them in admin`