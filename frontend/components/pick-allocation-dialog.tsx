"use client"

import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { BinBadge } from "@/components/bin-badge"
import { ArrowRight } from "lucide-react"

export interface PickAllocation {
  order_id: number
  order_number: string
  customer_name: string
  qty: number
  bin: string | null
  bin_kind: 'shared' | 'carton' | null
}

interface PickAllocationDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  sku: string
  allocations: PickAllocation[]
}

/**
 * Where the units just picked have to go.
 *
 * Picking is by SKU and the quantity is split across orders, so one pick can
 * land in several different bins. This is the only place that split is
 * visible, which makes it the instruction the picker acts on rather than a
 * confirmation they can wave away.
 */
export function PickAllocationDialog({ open, onOpenChange, sku, allocations }: PickAllocationDialogProps) {
  const total = allocations.reduce((sum, a) => sum + a.qty, 0)
  // One order, one bin is the common case and needs no explaining
  const isSplit = allocations.length > 1

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>
            {isSplit ? `Split ${total} × ${sku} between ${allocations.length} bins` : `Put ${total} × ${sku} away`}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-2">
          {allocations.map((a) => (
            <div
              key={`${a.order_id}-${a.qty}`}
              className="flex items-center justify-between gap-3 rounded-lg border border-border p-3"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="text-lg font-bold text-primary">{a.qty}×</span>
                  <ArrowRight className="h-4 w-4 text-muted-foreground flex-shrink-0" />
                  <span className="font-semibold text-foreground truncate">#{a.order_number}</span>
                </div>
                <p className="text-xs text-muted-foreground truncate mt-0.5">{a.customer_name}</p>
              </div>

              <BinBadge
                label={a.bin}
                kind={a.bin_kind}
                emptyLabel="No bin"
                className="text-sm px-2.5 py-1.5 flex-shrink-0"
              />
            </div>
          ))}
        </div>

        {isSplit && (
          <p className="text-xs text-muted-foreground">
            Keep each order's items separated — a rubber band around each one.
          </p>
        )}

        <Button onClick={() => onOpenChange(false)} className="w-full">
          Done
        </Button>
      </DialogContent>
    </Dialog>
  )
}
