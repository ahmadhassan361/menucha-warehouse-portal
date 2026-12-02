"use client"

import { Box, PackageOpen } from "lucide-react"
import { cn } from "@/lib/utils"

interface BinBadgeProps {
  /** Bin label, or null when the order is not on the floor yet */
  label?: string | null
  kind?: 'shared' | 'carton' | null
  /** Shown when there is no bin, e.g. "Waiting on production" */
  emptyLabel?: string
  className?: string
}

/**
 * The bin or carton a packer should go to. Used on every screen that lists
 * orders so the number looks identical wherever it appears.
 *
 * A carton is an order's own box rather than a numbered bin, so it shows the
 * order's label as-is instead of a bin number.
 */
export function BinBadge({ label, kind, emptyLabel, className }: BinBadgeProps) {
  if (!label) {
    if (!emptyLabel) return null
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1.5 rounded-md border border-dashed border-slate-400 px-2 py-1",
          "text-xs font-medium text-slate-500 dark:border-slate-500 dark:text-slate-400",
          className,
        )}
      >
        {emptyLabel}
      </span>
    )
  }

  const isCarton = kind === 'carton'
  const Icon = isCarton ? PackageOpen : Box

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs font-bold",
        isCarton
          ? "border-indigo-500 bg-indigo-50 text-indigo-700 dark:border-indigo-400 dark:bg-indigo-950/40 dark:text-indigo-300"
          : "border-sky-500 bg-sky-50 text-sky-700 dark:border-sky-400 dark:bg-sky-950/40 dark:text-sky-300",
        className,
      )}
    >
      <Icon className="h-3.5 w-3.5 flex-shrink-0" />
      {isCarton ? label : <>Bin {label}</>}
    </span>
  )
}
