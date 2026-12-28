"use client"

import { PackageCheck, PackageX, PackageMinus } from "lucide-react"
import { cn } from "@/lib/utils"

interface StoreStockBadgeProps {
  /**
   * Units on hand in the store, as reported by the POS through the orders
   * sync. Can be negative when the POS count has gone oversold.
   */
  quantity?: number | null
  /** Units this SKU still needs, used to warn when the store can only cover part of it */
  needed?: number
  className?: string
}

/**
 * Tells a picker whether an item is sitting in the store before they go hunting
 * for it. Three states: stocked, partially stocked, and not in stock.
 *
 * A negative quantity means the POS count is oversold rather than that there
 * is stock to find, so it reads as "not in store" — the raw figure stays in
 * the tooltip for anyone reconciling inventory.
 */
export function StoreStockBadge({ quantity, needed, className }: StoreStockBadgeProps) {
  // No number at all is different from a zero: say nothing rather than guess
  if (quantity === null || quantity === undefined) return null

  const inStore = quantity > 0
  // Worth flagging when the store holds some but not all of what's needed
  const isPartial = inStore && typeof needed === "number" && needed > quantity

  const Icon = !inStore ? PackageX : isPartial ? PackageMinus : PackageCheck

  const label = !inStore
    ? "Not in store"
    : isPartial
      ? `Only ${quantity} in store`
      : `In store · ${quantity}`

  return (
    <div
      title={`POS on hand: ${quantity}`}
      className={cn(
        // A full-width block, not a chip. Pickers were still walking past the
        // small version and going to the shelf anyway, which is the entire
        // thing this exists to prevent - so it now reads as a banner on the
        // row rather than as one more badge among several.
        "flex w-full items-center gap-3 rounded-lg border-2 px-4 py-3",
        !inStore &&
          "border-slate-400 bg-slate-100 text-slate-700 dark:border-slate-500 dark:bg-slate-900/60 dark:text-slate-200",
        inStore && isPartial &&
          "border-amber-500 bg-amber-100 text-amber-900 dark:border-amber-400 dark:bg-amber-950/60 dark:text-amber-200",
        inStore && !isPartial &&
          "border-emerald-500 bg-emerald-100 text-emerald-900 dark:border-emerald-400 dark:bg-emerald-950/60 dark:text-emerald-200",
        className,
      )}
    >
      <Icon className="h-7 w-7 flex-shrink-0" />
      <span className="text-base font-extrabold uppercase tracking-wide">{label}</span>
      {isPartial && (
        <span className="ml-auto rounded-md bg-amber-600 px-3 py-1 text-sm font-extrabold text-white dark:bg-amber-500">
          need {needed}
        </span>
      )}
      {inStore && !isPartial && (
        // The number again, large, on the right. A picker scanning down the
        // page reads the count without reading the sentence.
        <span className="ml-auto text-2xl font-black tabular-nums">{quantity}</span>
      )}
    </div>
  )
}
