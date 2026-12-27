"use client"

import { cn } from "@/lib/utils"

export interface OrderTag {
  name: string
  /** Hex colour as set in ShipStation, e.g. "#FF6600" */
  color: string
  /** Order numbers on this pick row that carry the tag */
  orders: string[]
}

/** Tags that mean "stop and read this", shown louder than the rest */
const URGENT = new Set(['cancel item', 'look in note'])

interface OrderTagBadgeProps {
  tag: OrderTag
  /** Hide the order list when the row only covers one order anyway */
  showOrders?: boolean
  className?: string
}

/**
 * One ShipStation tag as the warehouse set it, carried through to the picking
 * screen. The colour is whatever the office chose in ShipStation, so a tag
 * looks the same in both places and nobody has to learn a second scheme.
 */
export function OrderTagBadge({ tag, showOrders = true, className }: OrderTagBadgeProps) {
  const urgent = URGENT.has(tag.name.trim().toLowerCase())

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-bold uppercase tracking-wide",
        urgent ? "border-2" : "border",
        className,
      )}
      style={{
        borderColor: tag.color || undefined,
        // Faint wash of the tag's own colour, so the text stays readable
        // whatever colour the office picked - including the near-black ones.
        backgroundColor: tag.color ? `${tag.color}1A` : undefined,
      }}
      title={tag.orders.length ? `Order${tag.orders.length === 1 ? '' : 's'} ${tag.orders.map(n => `#${n}`).join(', ')}` : undefined}
    >
      <span
        className="h-2.5 w-2.5 flex-shrink-0 rounded-full"
        style={{ backgroundColor: tag.color || 'currentColor' }}
      />
      <span className="text-foreground">{tag.name}</span>
      {showOrders && tag.orders.length > 0 && (
        <span className="font-normal normal-case text-muted-foreground">
          {tag.orders.map(n => `#${n}`).join(', ')}
        </span>
      )}
    </span>
  )
}
