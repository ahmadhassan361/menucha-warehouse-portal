# Bin Picking, Special Items & Store Stock — Deploy and Test

Covers three changes:

1. **Store stock badge** — the pick list shows whether an item is in the store (front-end only).
2. **Bin picking** — orders are picked into numbered bins; the pick list is limited to orders that hold one.
3. **Special items** — custom stamps, engraving and binding are tracked as *in production* instead of out of stock.

---

## 1. What changes for the floor

| Before | After |
|---|---|
| Pick list shows every open order | Pick list shows **only orders holding a bin** (~40 bins' worth) |
| Picker picks, leaves goods on the floor | Picker is told which bin each unit goes in, right after picking |
| Packer re-picks to work out what belongs where | Packer reads the bin number off Ready to Pack |
| Custom stamps marked "out of stock" | Stamps go to **Special Items**, order waits off the floor |

**Pickers will see a shorter list and smaller quantities per SKU.** That is expected — it is the bin limit working. Tell the floor before go-live or it reads as missing orders.

---

## 2. Deploy

### 2.1 Pre-flight check — run this FIRST

Bins cap how much work can be in progress. If more is already half-picked than 40 bins can hold, some in-progress orders will not get a bin and will drop off the pick list while their goods sit on the floor.

Run against production **before** deploying:

```sql
WITH sz AS (
  SELECT o.id, sum(oi.qty_ordered) AS units, sum(oi.qty_picked) AS picked
  FROM orders o
  JOIN order_items oi ON oi.order_id = o.id AND oi.shipment_batch = o.current_shipment
  WHERE o.status IN ('open','picking') AND o.ready_to_pack = false
  GROUP BY o.id)
SELECT ceil(sum(units) FILTER (WHERE picked > 0 AND units <= 10) / 10.0) AS bins_needed_now
FROM sz;
```

- `bins_needed_now` **≤ 40** → safe to deploy.
- `bins_needed_now` **> 40** → **wait.** Deploy right after a pack-out, when little is half-picked.

> At the time of writing this returned **58** — above the limit. 118 part-picked orders needed 580 units of space against a 400-unit pool. Deploying at that moment would have left roughly a third of in-progress orders without a bin. **Deploy at the end of a shift, after packing out.**

If you cannot wait, raise the pool temporarily (`SHARED_BIN_COUNT=60`) — but you then need 60 real bins on the floor, and the extra ones must be deactivated by hand later, because `init_bins` only ever *adds* bins:

```python
# once bins 41-60 are empty
from api.models import Bin
Bin.objects.filter(kind='shared', label__in=[str(n) for n in range(41, 61)]).update(is_active=False)
```

### 2.2 Settings (optional)

Both have working defaults — only set them to change the numbers.

```bash
BIN_CAPACITY_UNITS=10   # units a shared bin holds; orders larger get their own carton
SHARED_BIN_COUNT=40     # size of the reusable bin pool
```

Changing `BIN_CAPACITY_UNITS` later affects **new** bins only; existing bins keep the capacity they were created with.

### 2.3 Commands — run in this order

```bash
# 1. schema (adds Bin, BinAssignment, ProductionJob, Order.current_bin,
#    OrderItem.qty_in_production, Product.is_production_item)
python manage.py migrate

# 2. special items — look first
python manage.py init_production --dry-run

# 3. flag the catalogue and open production jobs
python manage.py init_production

# 4. rescue stamps/engraving already filed as out of stock
python manage.py init_production --convert

# 5. bins — look first, then create the pool and place orders
python manage.py init_bins --dry-run
python manage.py init_bins
```

**The order matters.** Production must run before bins, or orders that should be held for a stamp get a bin and have to be evicted immediately.

**Between step 1 and step 5 the pick list is empty.** Nothing has a bin yet. Run the whole sequence in one go, off-shift.

### 2.4 Expected output

Against production as of writing:

| Step | Expect roughly |
|---|---|
| `init_production` | ~**73 products flagged**; jobs opened for any untouched special lines |
| `init_production --convert` | **10 lines, 16 units** moved from out-of-stock to production (incl. a Nameplate ×7) |
| `init_bins` | 40 shared bins created; **~41 orders into their own cartons**; shared bins filled to ~90% |

`init_bins` reports how many orders are queued behind the pool. A non-zero number is normal — that is the backlog waiting for space.

### 2.4a Reservations stay honest by themselves

A bin reserves an order's whole footprint when it is placed, but quantities
move afterwards — the sync rewrites `qty_ordered` when an order is amended
upstream, splits move lines between shipments, resolved shortages put units
back. `reconcile_bins` recomputes every live reservation:

```bash
python manage.py reconcile_bins --dry-run   # show the drift
python manage.py reconcile_bins             # correct it
```

**It runs automatically on every order sync**, so you should rarely need it by
hand. Run it after anything that rewrites quantities in bulk — notably
`repair_collapsed_quantities`, which now calls it for you.

If an order grows after it was placed, its bin is reported **over capacity**
rather than the order being moved: the goods are already physically in that
bin. It takes no new orders until it clears, and resolves itself when the
order packs out.

All commands are **safe to re-run**. `init_bins` only adds bins and places orders that have none; `init_production` only ever turns the flag on, so anything flagged by hand stays flagged.

### 2.5 Front-end

No new env vars. Standard build and deploy:

```bash
npm install && npm run build
```

Two new tabs appear: **Bins** and **Special**. The nav is 9 tabs now and scrolls sideways on a phone.

### 2.6 Rollback

The migrations are additive — no existing column changes meaning. To fall back without unmigrating, put every order back on the floor so the pick list is unrestricted:

```python
from django.utils import timezone
from api.models import Order, BinAssignment

# Release the reservations as well as the pointer. Clearing `current_bin` on
# its own leaves the assignment active, and the one-bin-per-order constraint
# then rejects the order the next time it is placed.
BinAssignment.objects.filter(released_at__isnull=True).update(released_at=timezone.now())
Order.objects.filter(status__in=['open','picking'], ready_to_pack=False).update(current_bin=None)
```

That breaks bin display but restores the old pick-list behaviour immediately.
If you only cleared `current_bin`, `python manage.py reconcile_bins` cleans up
the orphaned reservations afterwards. Reverting properly is `migrate api 0013`, which drops the bin and production tables — **you lose production job history**, so export it first if any jobs are open.

---

## 3. Testing

Log in as an **admin** so every action is permitted. Where a step says *check the DB*, the SQL is given.

### 3.1 Store stock badge (5 min)

| # | Do | Expect |
|---|---|---|
| 1 | Open **Pick List** | Each item shows a badge under the title |
| 2 | Find an item with stock | 🟢 `In store · 22` |
| 3 | Find one with none | ⬜ `Not in store` |
| 4 | Hover the badge | Tooltip `POS on hand: <n>` |
| 5 | Find one where store < remaining | 🟡 `Only 2 in store` + `need 5` |

Roughly half the list reads "Not in store" — that matched the data when built (307 of 633 SKUs) and is the point of the feature.

**Negative counts** (POS oversold, e.g. `-4`) must show **Not in store**, never a minus number.

### 3.2 Bins — the main flow (20 min)

**A. Bins exist and are filled**

1. Open the **Bins** tab.
2. Expect ~40 shared bins plus some `BOX-<order>` cartons.
3. Each shared bin shows a fill bar and `used/10`; most hold **2–3 orders**.
4. Header shows orders on the floor, orders waiting, space used, own-box orders.

**B. Pick list is limited to binned orders**

```sql
-- every SKU on the pick list must belong to an order holding a bin
SELECT count(*) FROM order_items oi JOIN orders o ON o.id = oi.order_id
WHERE o.status IN ('open','picking') AND o.ready_to_pack = false
  AND o.current_bin_id IS NULL AND oi.qty_picked > 0;
-- expect 0 rows picked against an order with no bin
```

**C. The picker gets told the bin — the key test**

1. On **Pick List**, choose a SKU needed by several orders.
2. Set quantity to span more than one order (e.g. 3 when the first order needs 2).
3. Confirm the pick.
4. **A dialog must appear** showing the split:
   ```
   Split 3 × KV225 between 2 bins
     2 →  #10432   Bin 7
     1 →  #10457   Bin 12
   ```
5. A split also shows the reminder to rubber-band each order.
6. Picking 1 unit for a single order shows the same dialog with one row and no reminder.
7. Press **Done** — the pick list refreshes.

An order in its own carton shows `BOX-10432`, not a bin number.

**D. The packer can find the bin**

1. Pick an order to completion → it reaches **Ready to Pack**.
2. The order card shows the same bin badge as the dialog did.
3. **Picked Items** shows the bin on every line (check on phone **and** desktop — separate layouts).
4. **Order Process** shows the bin on the order card.
5. On the **Bins** tab, that bin lists the order with a green **Pack** flag.

**E. Packing frees the bin and pulls the next order in**

1. Note the bin number and the "orders waiting" count on the Bins tab.
2. Mark the order packed.
3. Re-open **Bins**: that order is gone, space freed.
4. Orders waiting should **drop** as the next order is admitted.

> Freeing one small order may admit nobody — the next in the queue may not fit in the gap. That is correct. Pack a whole bin empty and at least one order must be admitted.

**F. Capacity is never exceeded**

```sql
SELECT b.label, b.capacity, sum(a.slots) AS used
FROM bins b JOIN bin_assignments a ON a.bin_id = b.id AND a.released_at IS NULL
WHERE b.kind = 'shared'
GROUP BY b.label, b.capacity HAVING sum(a.slots) > b.capacity;
-- must return 0 rows
```

```sql
-- no order may hold two bins at once
SELECT order_id, count(*) FROM bin_assignments
WHERE released_at IS NULL GROUP BY order_id HAVING count(*) > 1;
-- must return 0 rows
```

**G. Big orders get their own box**

1. Find an order over 10 units (41 exist).
2. It must have a `BOX-<order number>` carton, **not** a numbered bin.
3. Cartons must not reduce the shared-bin count — they are outside the pool of 40.

### 3.3 Special items (15 min)

**A. They appear automatically**

1. Open the **Special** tab.
2. Expect the converted items — stamps, nameplates, a plaque, a wallet.
3. Each shows type, stage, order number, customer, and how long it has waited.
4. Items waiting 3+ days show an amber age badge; 7+ turns red.

**B. They are NOT out of stock**

```sql
SELECT oi.sku, oi.qty_short, oi.qty_in_production
FROM order_items oi JOIN products p ON p.sku = oi.sku
WHERE p.is_production_item AND oi.qty_in_production > 0;
-- qty_short must be 0, qty_in_production must hold the quantity
```

Out of Stock must no longer list those items.

**C. The order is held off the floor**

1. Pick an order from Special Items, note its number.
2. It must show **"Not on the floor"** instead of a bin.
3. Search the **Pick List** for its stamp SKU → **not found**.
4. Confirm it holds no bin:
   ```sql
   SELECT number, status, current_bin_id FROM orders WHERE number = '<order number>';
   -- current_bin_id must be NULL
   ```

**D. Ready returns it to picking**

1. On a job, press **Ready**.
2. It leaves the open list.
3. The SKU now appears on the **Pick List**.
4. The order can now take a bin (may need "Fill bins" or the next sync).

**E. Ship without — the client's second option**

1. Choose a job on an order that has other items.
2. Press **Ship without**, confirm.
3. Expect: the order gets a bin immediately, and the stamp moves to a later shipment.
   ```sql
   SELECT oi.sku, oi.shipment_batch, o.current_shipment, o.total_shipments, o.current_bin_id
   FROM order_items oi JOIN orders o ON o.id = oi.order_id WHERE o.number = '<order number>';
   -- the stamp's shipment_batch must be greater than current_shipment
   ```
4. On an order that is **only** a production item, this must refuse with a clear message — there is nothing to ship without.

**F. Cancel still works**

Pressing **Cancel** records the units as short on the order, so the order can close out. Confirm `qty_short` increases and `qty_in_production` drops.

### 3.4 Regression checks (10 min)

These paths were touched and should behave as before:

| Area | Check |
|---|---|
| Mark packed | Order still packs; multi-shipment orders still advance to the next shipment and get a **new** bin |
| Revert to picking | Packed order returns and is **re-assigned a bin** |
| Change order state | Setting *packed* frees the bin; any other state assigns one |
| Not in Stock | Still works for ordinary items and still appears in Out of Stock |
| Split / unsplit order | Unchanged |
| Order sync | Runs every 10 min; now also opens production jobs and fills bins — check the log line `Admitted N orders to the floor` |
| Inaccurate items | Unchanged |

---

## 4. New API endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/bins` | Every active bin and what is in it |
| GET | `/api/bins/stats` | Floor capacity summary |
| POST | `/api/bins/admit` | Pull waiting orders onto the floor |
| POST | `/api/orders/<id>/assign-bin` | Put one order on the floor |
| POST | `/api/orders/<id>/release-bin` | Take an order off the floor without packing |
| GET | `/api/production` | Special items (`?stage=`, `?kind=`) |
| GET | `/api/production/stats` | Counts for the Special Items screen |
| POST | `/api/production/send` | Send an order line to production |
| POST | `/api/production/<id>/ready` | Production finished |
| POST | `/api/production/<id>/stage` | Change stage / cancel |
| POST | `/api/orders/<id>/ship-without-production` | Ship the rest now |

`POST /api/pick` now also returns `allocations` — per-order quantity and bin for the units just picked.

---

## 5. Troubleshooting

**Pick list is empty after deploy**
`init_bins` has not run, or every order is held for production. Check:
```sql
SELECT count(*) FROM orders WHERE current_bin_id IS NOT NULL;
```
Zero means run `python manage.py init_bins`.

**Orders stuck waiting for space**
Normal when bins are full — they are admitted as bins free. If bins look empty but orders still wait, the remaining gaps are too small for the next order in the queue. Pack a bin empty, or raise `SHARED_BIN_COUNT`.

**A stamp still shows on the pick list**
Its product is not flagged. Flag it in Django admin (`Product.is_production_item`), or use **Send to production** from the pick list. Roughly two thirds of special items were only identifiable by title, so some will need flagging by hand — each only once.

**Bin shows the wrong quantity**
Bins reserve the order's **whole** expected footprint when assigned, not what has been picked so far. A bin showing 8/10 with only 3 items physically in it is correct — the rest is reserved.

If the number genuinely looks wrong, the order probably changed after it was placed. Run `python manage.py reconcile_bins --dry-run` to see the drift, then without the flag to correct it.

**A bin reads as over capacity (e.g. 14/10)**
The order grew after it was placed — usually amended upstream. Nothing is moved, because the goods are already in that bin; it simply accepts no more orders until it clears.

**"All bins are full" when assigning by hand**
Free space is fragmented. Nothing is wrong; wait for a bin to empty, or use a bigger pool.

---

## 6. Notes for whoever runs this

- The checked-in `backend/venv` is a **broken symlink** and cannot be used. Use the server's own environment; system Python 3 with Django 4.2.16 works for the management commands.
- Migrations added: `0014` (bins), `0015` (production).
- Nothing in this release deletes data. The only destructive action is `init_production --convert`, which moves quantities from `qty_short` to `qty_in_production` for production SKUs only — it skips any line with items already picked, and leaves genuine shortages alone.
