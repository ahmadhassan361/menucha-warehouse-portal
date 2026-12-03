# What's New in the Warehouse App

Three changes went live. This explains what each one does, what will look
different, and what to check.

**The short version:** your pickers can now see whether an item is in the
store, every order gets a bin number so packers stop re-picking, and custom
stamps and engraving are no longer treated as out of stock.

---

## 1. You can see what's in the store

Every item on the Pick List now carries a small label:

| What you see | What it means |
|---|---|
| 🟢 **In store · 22** | It's on the shelf — 22 of them |
| 🟡 **Only 2 in store** · need 5 | Some are there, not enough for all the orders |
| ⬜ **Not in store** | Don't go looking — it isn't there |

This comes from your POS, refreshed every few minutes.

**Why it matters:** when we checked, **about half the items on your pick list
weren't in the store at all**. Your team was walking the floor looking for
them. Now they'll know before they take a step.

**Worth knowing:** some items will always say "Not in store" because they're
ordered from a supplier and never stocked. That's correct, not a mistake.

---

## 2. Orders go into numbered bins

This is the big change, and it's the one that fixes the re-picking problem.

### How it works now

1. The app gives each order a **bin number** before picking starts.
2. When a picker picks an item, the screen tells them **which bin it goes in**.
3. The packer sees that same bin number on Ready to Pack and goes straight to it.

You have **40 bins**, each holding up to **10 items**. Small orders share a
bin — usually two or three together. Any order over 10 items gets **its own
box**, labelled with the order number, and doesn't use up one of the 40.

### What a picker sees

After picking, a message appears showing where the items go:

```
Split 3 × KV225 between 2 bins
   2  →  Order #10432     Bin 7
   1  →  Order #10457     Bin 12
```

Pickers still pick by item, several orders at once — that hasn't changed, and
it's what keeps them fast. The screen just tells them how to split it up at
the end.

When two or three orders share a bin, **put a rubber band around each order's
items**. The app tells the packer exactly what belongs to whom, but the rubber
band makes it foolproof.

### ⚠️ The pick list will look shorter — this is normal

Because there are only 40 bins, the app only shows orders that currently have
one. The rest wait their turn and appear automatically as bins free up.

**This is the most important thing to tell your team.** A shorter list and
smaller quantities per item is the system working, not orders going missing.
Nothing is lost — it's queued.

It also means the floor can never hold more than about 120 orders at once,
which is the point: there's no longer stock piling up with nowhere to go.

### A bin frees up the moment an order is packed

Pack an order and its bin empties immediately, and the next order waiting
moves in on its own. Nobody has to manage the queue.

### Things that look wrong but aren't

- **A bin says 8/10 but only has 3 items in it.** The app reserves the whole
  order's space up front so the bin can't overflow later. Correct.
- **You pack one small order and nothing new comes in.** The next order in
  line may not fit in the gap. Empty a whole bin and orders will come in.
- **A bin says 14/10.** The customer added to their order after it was placed.
  The goods are already in that bin so nothing moves; it just takes no new
  orders until it clears.

---

## 3. Special items — stamps, engraving and binding

### The problem this fixes

Custom stamps, nameplates, plaques and engraving aren't on a shelf — they're
being made. But "out of stock" was the only option a picker had, so that's
where they went.

We checked your records. **96 special items had been pushed through the
out-of-stock process, and 27 of them were cancelled outright** — real custom
orders, cancelled because the system had nowhere else to put them. Your team
had been marking them "ordered from company" as a workaround, which told us
exactly what was missing.

### How it works now

There's a new **Special** tab. Custom stamps, engraving and binding go there
automatically and **never appear on the Pick List**, so nobody can mark one
out of stock by mistake.

For each item you can:

| Button | What it does |
|---|---|
| **Start** | Marks it as being worked on |
| **Ready** | It's finished — goes back on the pick list for picking |
| **Ship without** | Sends the rest of the order now; the stamp follows separately |
| **Cancel** | You're not making it; comes off the order |

### Waiting orders don't take up a bin

As you asked: an order waiting on a stamp **stays off the floor entirely** and
doesn't use one of your 40 bins. It's not picked at all until the stamp is
ready — so nothing sits half-finished taking up space.

If you'd rather send the rest of that order now, press **Ship without** and the
stamp follows as a second shipment.

### Items waiting too long are flagged

Anything sitting more than 3 days shows an amber mark, more than a week turns
red. An item will also say **"Only this is holding the order"** when everything
else is picked and ready — those are the ones worth chasing or shipping
without.

### What's in there now

**10 items** were moved across from out-of-stock when this went live —
**6 custom stamps and 4 engraving jobs**, including a nameplate order for 7.
Those were already sitting as shortages; they're now tracked properly.

### Some items still need your eye

We taught the system to recognise **73 of your products** as made-to-order.
About two thirds of those were only identifiable by their name, because they
have no category set in the system — so there may be a few we've missed.

If a custom item still shows on the Pick List, mark it once and it will be
handled automatically from then on.

---

## What to check

Half an hour, roughly in this order.

### Pick List
- [ ] Items show a green / amber / grey store label
- [ ] An item with no store stock says **Not in store**
- [ ] No custom stamps or engraving appear anywhere on the list

### Picking
- [ ] Pick one item — a message appears naming the order **and** a bin number
- [ ] Pick a quantity that covers several orders — it splits across bins correctly
- [ ] The bin numbers shown match the physical bins on the floor

### Packing
- [ ] **Picked Items** shows a bin number on each line
- [ ] **Ready to Pack** shows the bin number on the order
- [ ] A packer can take an order straight from the bin **without re-picking** —
      this is the whole point, so test it properly with a real order
- [ ] Pack an order and the bin empties on the **Bins** tab

### Bins tab
- [ ] You see your 40 bins and any own-box orders
- [ ] Each bin shows what's inside and how full it is
- [ ] Searching an order number finds which bin it's in

### Special tab
- [ ] The 10 items are there with the right type against each
- [ ] Those items are **gone** from Out of Stock
- [ ] Press **Ready** on one — it returns to the Pick List
- [ ] Press **Ship without** on another — the rest of that order goes to a bin

### Still works as before
- [ ] Marking orders packed
- [ ] Marking an ordinary item out of stock
- [ ] Splitting an order
- [ ] Reporting an item as inaccurate

---

## Before your team starts

1. **Number your bins 1 to 40.** The app says "Bin 7" — a real bin has to say 7.
2. **Rubber bands at the picking station**, for orders sharing a bin.
3. **Tell the pickers the list is shorter now** and it's the bins, not missing
   orders. This is the one thing most likely to cause confusion on day one.
4. **Tell the pickers stamps and engraving are gone from their list** — they go
   to the Special tab and must not be marked out of stock.
5. **Tell the packers the bin number is on their screen** — no more re-picking.

---

## One thing to be aware of on day one

When this went live your team had already part-picked a lot of orders. There
was more half-finished work than 40 bins could hold, so **about 40 orders with
items already picked didn't get a bin** and aren't showing on the pick list
yet.

Nothing is lost. Those orders are first in the queue and come back
automatically as today's orders are packed out. But if someone finds picked
stock that the app isn't asking for, that's why — leave it where it is and it
will sort itself out within a shift.

If you'd rather clear it immediately, we can temporarily add about 15 extra
bins. Just say the word.

---

## If something looks wrong

Tell us what you were doing, the order number, and what you expected. Useful
ones to report straight away:

- A pick doesn't show a bin number
- A bin on screen doesn't match what's physically in it
- An order you expect to pick isn't on the list and isn't in the Special tab
- A custom item still appearing on the Pick List

Nothing here deletes anything, so there's no harm in trying the buttons.
