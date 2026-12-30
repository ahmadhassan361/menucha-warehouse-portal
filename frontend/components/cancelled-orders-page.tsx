"use client"

import { useState, useEffect, useMemo } from "react"
import { Search, Loader2, RefreshCw, XCircle, PackageOpen, CheckCircle2, AlertTriangle } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Card, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { BinBadge } from "@/components/bin-badge"
import {
  cancelledOrdersService,
  type CancelledOrder,
} from "@/services/cancelled-orders.service"
import { toast } from "sonner"

type FilterMode = "needs_restock" | "all"

export function CancelledOrdersPage() {
  const [orders, setOrders] = useState<CancelledOrder[]>([])
  const [loading, setLoading] = useState(true)
  const [searchTerm, setSearchTerm] = useState("")
  const [filter, setFilter] = useState<FilterMode>("needs_restock")
  const [confirming, setConfirming] = useState<Set<number>>(new Set())

  useEffect(() => {
    load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter])

  // `silent` keeps the list mounted on refresh. Reloading through the spinner
  // unmounts the rows and throws the page back to the top, which loses the
  // packer's place after every single confirmation.
  const load = async ({ silent = false }: { silent?: boolean } = {}) => {
    try {
      if (!silent) setLoading(true)
      const data = await cancelledOrdersService.getCancelledOrders(
        filter === "needs_restock" ? { restock: "pending" } : undefined
      )
      setOrders(data)
    } catch (error: any) {
      console.error("Failed to load cancelled orders:", error)
      toast.error(
        "Failed to load cancelled orders: " +
          (error.response?.data?.error || error.message)
      )
    } finally {
      if (!silent) setLoading(false)
    }
  }

  const handleConfirmRestock = async (order: CancelledOrder) => {
    setConfirming((prev) => new Set(prev).add(order.id))
    try {
      const result = await cancelledOrdersService.confirmRestock(order.id)
      toast.success(
        result.bin_freed
          ? `Order ${order.number} cleared — bin freed`
          : `Order ${order.number} cleared`
      )
      await load({ silent: true })
    } catch (error: any) {
      console.error("Failed to confirm restock:", error)
      toast.error(error.response?.data?.error || error.message)
    } finally {
      setConfirming((prev) => {
        const next = new Set(prev)
        next.delete(order.id)
        return next
      })
    }
  }

  const filtered = useMemo(() => {
    if (!searchTerm.trim()) return orders
    const term = searchTerm.toLowerCase()
    return orders.filter(
      (o) =>
        o.number.toLowerCase().includes(term) ||
        o.customer_name.toLowerCase().includes(term) ||
        o.picked_items.some(
          (i) =>
            i.sku.toLowerCase().includes(term) ||
            i.title.toLowerCase().includes(term)
        )
    )
  }, [orders, searchTerm])

  const needingRestock = orders.filter((o) => o.restock_required)
  const unitsToReturn = needingRestock.reduce((sum, o) => sum + o.picked_units, 0)

  const formatTime = (value: string | null) => {
    if (!value) return "—"
    return new Date(value).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    })
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center py-20">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    )
  }

  return (
    <div className="space-y-4 pb-24">
      {/* Why this page exists, in one line the warehouse can act on */}
      {needingRestock.length > 0 && (
        <Card className="border-amber-300 bg-amber-50">
          <CardContent className="flex items-start gap-3 p-4">
            <AlertTriangle className="h-5 w-5 flex-shrink-0 text-amber-600" />
            <div className="text-sm">
              <p className="font-semibold text-amber-900">
                {unitsToReturn} item{unitsToReturn === 1 ? "" : "s"} to put back on the shelf
              </p>
              <p className="text-amber-800">
                These orders were cancelled after someone had already picked for them.
                Their bins stay reserved until you confirm the stock went back, so
                nothing gets mixed in on top of it.
              </p>
            </div>
          </CardContent>
        </Card>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[200px] flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="Search order, customer or item..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="pl-9"
          />
        </div>
        <Button
          variant={filter === "needs_restock" ? "default" : "outline"}
          size="sm"
          onClick={() => setFilter("needs_restock")}
        >
          Needs stock returned
        </Button>
        <Button
          variant={filter === "all" ? "default" : "outline"}
          size="sm"
          onClick={() => setFilter("all")}
        >
          All cancelled
        </Button>
        <Button variant="ghost" size="sm" onClick={() => load({ silent: true })}>
          <RefreshCw className="h-4 w-4" />
        </Button>
      </div>

      {filtered.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-2 py-16 text-center">
            <CheckCircle2 className="h-10 w-10 text-muted-foreground" />
            <p className="font-medium">
              {filter === "needs_restock"
                ? "Nothing waiting to be put back"
                : "No cancelled orders"}
            </p>
            <p className="text-sm text-muted-foreground">
              {filter === "needs_restock"
                ? "Every cancelled order has had its stock returned."
                : "Cancelled orders will appear here."}
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {filtered.map((order) => {
            const isConfirming = confirming.has(order.id)
            const fromShipStation = order.cancellation_source === "shipstation"

            return (
              <Card key={order.id} className="overflow-hidden">
                <CardContent className="space-y-3 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                      <span className="text-lg font-semibold">
                        Order #{order.number}
                      </span>
                      <BinBadge label={order.bin_label} kind={order.bin_kind} />
                    </div>
                    {/* Say plainly where the cancellation came from, so nobody
                        has to guess whether the warehouse did it */}
                    <Badge
                      className={
                        fromShipStation
                          ? "bg-red-600 hover:bg-red-600"
                          : "bg-slate-600 hover:bg-slate-600"
                      }
                    >
                      <XCircle className="mr-1 h-3 w-3" />
                      {fromShipStation
                        ? "Cancelled in ShipStation"
                        : order.cancellation_source_label}
                    </Badge>

                    {/* Whether the website knows. Until it does, the customer's
                        order is still open there and still chargeable. */}
                    {order.website_cancel_state === 'sent' && (
                      <Badge variant="outline" className="border-emerald-500 text-emerald-700">
                        Cancelled on website
                      </Badge>
                    )}
                    {order.website_cancel_state === 'refused' && (
                      <Badge className="bg-amber-600 hover:bg-amber-600">
                        <AlertTriangle className="mr-1 h-3 w-3" />
                        Cancel by hand in admin
                      </Badge>
                    )}
                    {order.website_cancel_state === 'failed' && (
                      <Badge variant="outline" className="border-slate-400 text-slate-600">
                        Website not reached — will retry
                      </Badge>
                    )}
                  </div>

                  {/* The website's own words for why it refused, e.g. "order
                      has a personalized item; cancel it in admin". */}
                  {order.website_cancel_state === 'refused' && order.website_cancel_detail && (
                    <div className="rounded-md border border-amber-500 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                      <strong>Website could not cancel this:</strong>{' '}
                      {order.website_cancel_detail}
                    </div>
                  )}

                  <div className="text-sm text-muted-foreground">
                    <p>Customer: {order.customer_name}</p>
                    <p className="text-xs">
                      Cancelled: {formatTime(order.cancelled_at)}
                    </p>
                  </div>

                  {order.picked_items.length > 0 ? (
                    <div className="rounded-md border bg-muted/40 p-3">
                      <p className="mb-2 flex items-center gap-2 text-sm font-medium">
                        <PackageOpen className="h-4 w-4" />
                        {order.picked_units} item
                        {order.picked_units === 1 ? "" : "s"} already picked
                        {order.bin_label && (
                          <span className="font-normal text-muted-foreground">
                            — sitting in bin {order.bin_label}
                          </span>
                        )}
                      </p>
                      <ul className="space-y-1">
                        {order.picked_items.map((item) => (
                          <li key={item.id} className="flex gap-2 text-sm">
                            <span className="font-mono text-xs text-muted-foreground">
                              {item.qty_picked}×
                            </span>
                            <span className="min-w-0 flex-1 truncate">
                              {item.title}
                            </span>
                            <span className="font-mono text-xs text-muted-foreground">
                              {item.sku}
                            </span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      Nothing was picked for this order.
                    </p>
                  )}

                  {order.restock_required && !order.restock_done_at ? (
                    <Button
                      onClick={() => handleConfirmRestock(order)}
                      disabled={isConfirming}
                      className="w-full"
                    >
                      {isConfirming ? (
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      ) : (
                        <CheckCircle2 className="mr-2 h-4 w-4" />
                      )}
                      Stock returned to shelf — free bin {order.bin_label ?? ""}
                    </Button>
                  ) : order.restock_done_at ? (
                    <p className="flex items-center gap-2 text-sm text-emerald-700">
                      <CheckCircle2 className="h-4 w-4" />
                      Stock returned {formatTime(order.restock_done_at)}
                      {order.restock_done_by ? ` by ${order.restock_done_by}` : ""}
                    </p>
                  ) : null}
                </CardContent>
              </Card>
            )
          })}
        </div>
      )}
    </div>
  )
}
