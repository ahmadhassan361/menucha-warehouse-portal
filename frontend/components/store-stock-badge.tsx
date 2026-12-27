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
        // Sized up deliberately: pickers were walking past this and going to
        // the shelf anyway, which is the whole thing it exists to prevent.
        "inline-flex items-center gap-2 rounded-md border-2 px-3 py-1.5 text-sm font-bold",
        !inStore &&
          "border-slate-400 bg-slate-50 text-slate-600 dark:border-slate-500 dark:bg-slate-900/40 dark:text-slate-300",
        inStore && isPartial &&
          "border-amber-500 bg-amber-50 text-amber-700 dark:border-amber-400 dark:bg-amber-950/40 dark:text-amber-300",
        inStore && !isPartial &&
          "border-emerald-500 bg-emerald-50 text-emerald-700 dark:border-emerald-400 dark:bg-emerald-950/40 dark:text-emerald-300",
        className,
      )}
    >
      <Icon className="h-5 w-5 flex-shrink-0" />
      <span>{label}</span>
      {isPartial && (
        <span className="rounded bg-amber-600 px-2 py-0.5 text-xs font-bold text-white dark:bg-amber-500">
          need {needed}
        </span>
      )}
    </div>
  )
}
