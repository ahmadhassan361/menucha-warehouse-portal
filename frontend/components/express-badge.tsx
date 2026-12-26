"use client"

import { Zap } from "lucide-react"
import { cn } from "@/lib/utils"

interface ExpressBadgeProps {
  /**
   * Aggregated views (the pick list) group several orders under one SKU, and
   * only some of those units may be urgent. Pass both to show "2 of 5".
   */
  qty?: number
  total?: number
  /** Order numbers this urgency comes from, listed under the badge */
  orders?: string[]
  className?: string
}

/**
 * Marks an order or item as paid-for-speed. Driven by the EXPRESS tag in
 * ShipStation, which is what the office already uses to flag a rush order.
 *
 * Deliberately the loudest badge on the screen: it is the one thing a picker
 * must not walk past.
 */
export function ExpressBadge({ qty, total, orders, className }: ExpressBadgeProps) {
  const showCount = typeof qty === "number" && qty > 0
  // Only worth calling out "2 of 5" when part of the SKU is urgent
  const isPartial = showCount && typeof total === "number" && total > qty

  return (
    <div className={cn("space-y-1", className)}>
      <div className="inline-flex items-center gap-1.5 rounded-md border-2 border-orange-500 bg-orange-100 px-2 py-1 text-xs font-bold uppercase tracking-wide text-orange-800 dark:border-orange-400 dark:bg-orange-950/50 dark:text-orange-300">
        <Zap className="h-3.5 w-3.5 flex-shrink-0 fill-current" />
        <span>Express</span>
        {showCount && (
          <span className="rounded bg-orange-600 px-1.5 py-0.5 text-[10px] font-bold text-white dark:bg-orange-500">
            {isPartial ? `${qty} of ${total}` : `x${qty}`}
          </span>
        )}
      </div>

      {orders && orders.length > 0 && (
        <p className="ml-1 text-xs font-medium text-orange-700 dark:text-orange-300">
          Rush {orders.length === 1 ? "order" : "orders"}:{" "}
          {orders.map(n => `#${n}`).join(", ")}
        </p>
      )}
    </div>
  )
}
