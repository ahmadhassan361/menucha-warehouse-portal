"use client"

import { useState, useEffect } from "react"
import { Package, User, Clock, Search, Calendar, Loader2, MoreVertical, RotateCcw, Truck } from "lucide-react"
import { authService } from "@/services/auth.service"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { ordersService } from "@/services/orders.service"
import { toast } from "sonner"

interface PackedOrder {
  id: number
  number: string
  customer_name: string
  /** 'packed' or 'shipped' — both live on this tab */
  status?: string
  shipped_at?: string | null
  /** Closed by the import sweep because it left the website feed, not packed by staff */
  auto_closed?: boolean
  tracking_number?: string
  carrier?: string
  items_count?: number
  total_shipments: number
  current_shipment: number
  packed_at?: string
  created_at: string
  updated_at: string
}

/** How many orders to fetch at a time. There are over twelve thousand. */
const PAGE_SIZE = 100

export function PackedOrdersPage() {
  const [orders, setOrders] = useState<PackedOrder[]>([])
  const [total, setTotal] = useState(0)
  const [hasMore, setHasMore] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [loading, setLoading] = useState(true)
  // No date filter on open. The tab used to default to today, which hid every
  // order that needed closing out.
  const [fromDate, setFromDate] = useState("")
  const [toDate, setToDate] = useState("")
  const [shipState, setShipState] = useState<'not_shipped' | 'shipped' | 'website_closed' | 'all'>('not_shipped')
  const [searchTerm, setSearchTerm] = useState("")
  const [userRole, setUserRole] = useState('')
  const [confirmDialogOpen, setConfirmDialogOpen] = useState(false)
  const [selectedOrderId, setSelectedOrderId] = useState<number | null>(null)
  const [selectedAction, setSelectedAction] = useState<'ready_to_pack' | 'open' | null>(null)
  const [changingState, setChangingState] = useState(false)
  const [shippingId, setShippingId] = useState<number | null>(null)
  // The Shipped confirmation. A native confirm() was used here before and
  // would silently do nothing once a browser decided to suppress dialogs for
  // the page, so the order stayed open with no sign anything had happened.
  const [shipTarget, setShipTarget] = useState<PackedOrder | null>(null)

  useEffect(() => {
    loadOrders()

    const user = authService.getStoredUser()
    if (user && user.role) {
      setUserRole(user.role)
    }
  }, [])

  const isAdminOrSuperadmin = userRole === 'admin' || userRole === 'superadmin'
  console.log('Packed Orders - isAdminOrSuperadmin:', isAdminOrSuperadmin, 'userRole:', userRole)

  /** Current filter values as the API expects them. */
  const currentFilters = (overrides: Record<string, any> = {}) => {
    const f: Record<string, any> = { limit: PAGE_SIZE, offset: 0 }
    if (fromDate) f.from_date = fromDate
    if (toDate) f.to_date = toDate
    if (searchTerm) f.search = searchTerm
    if (shipState !== 'all') f.ship_state = shipState
    return { ...f, ...overrides }
  }

  const loadOrders = async (overrides: Record<string, any> = {}) => {
    try {
      setLoading(true)
      const data = await ordersService.getPackedOrders(currentFilters(overrides))
      setOrders(data.results)
      setTotal(data.total)
      setHasMore(data.has_more)
    } catch (error: any) {
      console.error('Failed to load packed orders:', error)
      toast.error('Failed to load orders: ' + (error.response?.data?.message || error.message))
    } finally {
      setLoading(false)
    }
  }

  /** Append the next window instead of replacing, so the page does not jump. */
  const handleLoadMore = async () => {
    try {
      setLoadingMore(true)
      const data = await ordersService.getPackedOrders(
        currentFilters({ offset: orders.length }),
      )
      setOrders(prev => [...prev, ...data.results])
      setTotal(data.total)
      setHasMore(data.has_more)
    } catch (error: any) {
      toast.error('Failed to load more: ' + (error.response?.data?.message || error.message))
    } finally {
      setLoadingMore(false)
    }
  }

  const handleFilter = () => loadOrders()

  const handleClearFilters = () => {
    setFromDate("")
    setToDate("")
    setSearchTerm("")
    setShipState('all')
    loadOrders({ from_date: undefined, to_date: undefined, search: undefined, ship_state: undefined })
  }

  // Closes an order that physically went out already. Deliberately silent:
  // no "your order is on its way" email for something shipped days ago.
  const handleConfirmShipped = async () => {
    const order = shipTarget
    if (!order) return

    try {
      setShippingId(order.id)
      const res = await ordersService.markShipped(order.id)
      toast.success(res.message)
      setShipTarget(null)
      // Drop it from the list in place rather than refetching, so the page
      // does not scroll back to the top mid-way through closing a batch.
      setOrders(prev =>
        shipState === 'not_shipped'
          ? prev.filter(o => o.id !== order.id)
          : prev.map(o => (o.id === order.id ? { ...o, status: 'shipped' } : o)),
      )
      setTotal(prev => (shipState === 'not_shipped' ? Math.max(prev - 1, 0) : prev))
    } catch (error: any) {
      console.error('Failed to mark shipped:', error)
      toast.error('Failed to close order: ' + (error.response?.data?.error || error.message))
    } finally {
      setShippingId(null)
    }
  }

  const handleActionClick = (orderId: number, action: 'ready_to_pack' | 'open') => {
    setSelectedOrderId(orderId)
    setSelectedAction(action)
    setConfirmDialogOpen(true)
  }

  const handleConfirmStateChange = async () => {
    if (!selectedOrderId || !selectedAction) return

    try {
      setChangingState(true)
      await ordersService.changeOrderState(selectedOrderId, selectedAction)
      const actionText = selectedAction === 'ready_to_pack' ? 'Ready to Pack' : 'Picking'
      toast.success(`Order reverted to ${actionText} state!`)
      setConfirmDialogOpen(false)
      setSelectedOrderId(null)
      setSelectedAction(null)
      await loadOrders()
    } catch (error: any) {
      console.error('Failed to change order state:', error)
      toast.error('Failed to change state: ' + (error.response?.data?.message || error.message))
    } finally {
      setChangingState(false)
    }
  }

  const formatDate = (dateString: string) => {
    if (!dateString) return 'N/A'
    const date = new Date(dateString)
    return date.toLocaleDateString([], { 
      year: 'numeric', 
      month: 'short', 
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit'
    })
  }

  const formatTimeAgo = (dateString: string) => {
    const date = new Date(dateString)
    const now = new Date()
    const diffInMinutes = Math.floor((now.getTime() - date.getTime()) / (1000 * 60))

    if (diffInMinutes < 60) {
      return `${diffInMinutes}m ago`
    } else if (diffInMinutes < 1440) {
      const diffInHours = Math.floor(diffInMinutes / 60)
      return `${diffInHours}h ago`
    } else {
      const diffInDays = Math.floor(diffInMinutes / 1440)
      return `${diffInDays}d ago`
    }
  }

  if (loading && orders.length === 0) {
    return (
      <div className="flex items-center justify-center h-96">
        <div className="text-center">
          <Loader2 className="h-8 w-8 animate-spin mx-auto text-primary" />
          <p className="mt-2 text-muted-foreground">Loading orders...</p>
        </div>
      </div>
    )
  }

  return (
    <div className="p-4 space-y-4">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-foreground mb-2">Packed Orders</h1>
        <p className="text-muted-foreground">History of packed orders ({orders.length})</p>
      </div>

      {/* Filters */}
      <Card>
        <CardContent className="p-4">
          <div className="space-y-4">
            {/* Which orders still need closing out. Defaults to the ones that
                do, so the tab opens on work rather than on history. */}
            <div className="flex flex-wrap gap-2 mb-4">
              {([
                { key: 'not_shipped', label: 'Needs closing' },
                { key: 'shipped', label: 'Shipped' },
                { key: 'website_closed', label: 'Closed by website' },
                { key: 'all', label: 'All' },
              ] as const).map(opt => (
                <Button
                  key={opt.key}
                  size="sm"
                  variant={shipState === opt.key ? 'default' : 'outline'}
                  onClick={() => {
                    setShipState(opt.key)
                    loadOrders({ ship_state: opt.key === 'all' ? undefined : opt.key })
                  }}
                >
                  {opt.label}
                </Button>
              ))}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {/* From Date */}
              <div className="space-y-2">
                <Label htmlFor="from-date" className="flex items-center gap-2">
                  <Calendar className="h-4 w-4" />
                  From Date
                </Label>
                <Input
                  id="from-date"
                  type="date"
                  value={fromDate}
                  onChange={(e) => setFromDate(e.target.value)}
                />
              </div>

              {/* To Date */}
              <div className="space-y-2">
                <Label htmlFor="to-date" className="flex items-center gap-2">
                  <Calendar className="h-4 w-4" />
                  To Date
                </Label>
                <Input
                  id="to-date"
                  type="date"
                  value={toDate}
                  onChange={(e) => setToDate(e.target.value)}
                />
              </div>

              {/* Search */}
              <div className="space-y-2">
                <Label htmlFor="search" className="flex items-center gap-2">
                  <Search className="h-4 w-4" />
                  Search Order
                </Label>
                <Input
                  id="search"
                  type="text"
                  placeholder="Order number..."
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && handleFilter()}
                />
              </div>
            </div>

            {/* Filter Buttons */}
            <div className="flex gap-2">
              <Button onClick={handleFilter} disabled={loading}>
                {loading ? 'Loading...' : 'Apply Filters'}
              </Button>
              <Button onClick={handleClearFilters} variant="outline" disabled={loading}>
                Clear Filters
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Orders List */}
      <div className="space-y-3">
        {orders.map((order) => (
          <Card key={order.id}>
            <CardContent className="p-4">
              {/* Desktop Layout */}
              <div className="hidden sm:flex items-center justify-between">
                <div className="flex-1">
                  <div className="flex items-center gap-3 mb-2 flex-wrap">
                    <h3 className="text-lg font-bold text-foreground">#{order.number}</h3>
                    {order.auto_closed && order.status !== 'shipped' && (
                      <Badge variant="outline" className="border-slate-400 text-slate-600">
                        Closed by website
                      </Badge>
                    )}
                    {order.status === 'shipped' && (
                      <Badge className="bg-emerald-600 hover:bg-emerald-600 text-white gap-1">
                        <Truck className="h-3 w-3" />
                        Shipped{order.tracking_number ? ` · ${order.tracking_number}` : ''}
                      </Badge>
                    )}
                    <span className="text-xs bg-green-100 text-green-800 px-2 py-1 rounded-full">
                      Packed
                    </span>
                    {order.total_shipments > 1 && (
                      <span className="text-xs bg-purple-100 text-purple-700 px-2 py-1 rounded-full">
                        📦 {order.total_shipments} Shipments
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-4 text-sm text-muted-foreground flex-wrap">
                    <div className="flex items-center gap-1">
                      <User className="h-4 w-4" />
                      <span>{order.customer_name || 'N/A'}</span>
                    </div>
                    <div className="flex items-center gap-1">
                      <Package className="h-4 w-4" />
                      <span>{order.items_count || 0} items</span>
                    </div>
                    <div className="flex items-center gap-1">
                      <Clock className="h-4 w-4" />
                      <span>Packed {formatTimeAgo(order.packed_at || order.updated_at)}</span>
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <div className="text-right">
                    <div className="text-xs text-muted-foreground mb-1">Packed At</div>
                    <div className="text-sm font-medium">
                      {formatDate(order.packed_at || order.updated_at)}
                    </div>
                  </div>

                  {isAdminOrSuperadmin && (
                    <div className="flex gap-2">
                      <Button 
                        onClick={() => handleActionClick(order.id, 'ready_to_pack')}
                        variant="outline" 
                        size="sm"
                        className="flex items-center gap-1"
                      >
                        <RotateCcw className="h-3 w-3" />
                        <span>Ready</span>
                      </Button>
                      <Button 
                        onClick={() => handleActionClick(order.id, 'open')}
                        variant="outline" 
                        size="sm"
                        className="flex items-center gap-1"
                      >
                        <RotateCcw className="h-3 w-3" />
                        <span>Picking</span>
                      </Button>
                      {order.status !== 'shipped' && (
                        <Button
                          onClick={() => setShipTarget(order)}
                          disabled={shippingId === order.id}
                          variant="outline"
                          size="sm"
                          className="flex items-center gap-1 text-emerald-700 border-emerald-300 hover:bg-emerald-50"
                          title="Close this order as shipped. No email is sent."
                        >
                          {shippingId === order.id
                            ? <Loader2 className="h-3 w-3 animate-spin" />
                            : <Truck className="h-3 w-3" />}
                          <span>Shipped</span>
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              </div>

              {/* Mobile Layout */}
              <div className="sm:hidden space-y-3">
                <div className="flex items-center gap-2 mb-2 flex-wrap">
                  <h3 className="text-lg font-bold text-foreground">#{order.number}</h3>
                    {order.auto_closed && order.status !== 'shipped' && (
                      <Badge variant="outline" className="border-slate-400 text-slate-600">
                        Closed by website
                      </Badge>
                    )}
                    {order.status === 'shipped' && (
                      <Badge className="bg-emerald-600 hover:bg-emerald-600 text-white gap-1">
                        <Truck className="h-3 w-3" />
                        Shipped{order.tracking_number ? ` · ${order.tracking_number}` : ''}
                      </Badge>
                    )}
                  <span className="text-xs bg-green-100 text-green-800 px-2 py-1 rounded-full">
                    Packed
                  </span>
                  {order.total_shipments > 1 && (
                    <span className="text-xs bg-purple-100 text-purple-700 px-2 py-1 rounded-full">
                      📦 {order.total_shipments} Shipments
                    </span>
                  )}
                </div>

                <div className="space-y-2 text-sm text-muted-foreground">
                  <div className="flex items-center gap-1">
                    <User className="h-4 w-4" />
                    <span>{order.customer_name || 'N/A'}</span>
                  </div>
                  <div className="flex items-center gap-1">
                    <Package className="h-4 w-4" />
                    <span>{order.items_count || 0} items</span>
                  </div>
                  <div className="flex items-center gap-1">
                    <Clock className="h-4 w-4" />
                    <span>Packed {formatTimeAgo(order.packed_at || order.updated_at)}</span>
                  </div>
                  <div className="text-xs text-muted-foreground pt-1">
                    Packed At: {formatDate(order.packed_at || order.updated_at)}
                  </div>
                </div>

                {isAdminOrSuperadmin && (
                  <div className="flex gap-2 pt-3 border-t border-border">
                    <Button 
                      onClick={() => handleActionClick(order.id, 'ready_to_pack')}
                      variant="outline" 
                      className="flex-1 flex items-center justify-center gap-2"
                    >
                      <RotateCcw className="h-4 w-4" />
                      <span>Ready to Pack</span>
                    </Button>
                    <Button 
                      onClick={() => handleActionClick(order.id, 'open')}
                      variant="outline" 
                      className="flex-1 flex items-center justify-center gap-2"
                    >
                      <RotateCcw className="h-4 w-4" />
                      <span>Picking</span>
                    </Button>
                    {order.status !== 'shipped' && (
                      <Button
                        onClick={() => setShipTarget(order)}
                        disabled={shippingId === order.id}
                        variant="outline"
                        className="flex-1 flex items-center justify-center gap-2 text-emerald-700 border-emerald-300"
                      >
                        {shippingId === order.id
                          ? <Loader2 className="h-4 w-4 animate-spin" />
                          : <Truck className="h-4 w-4" />}
                        <span>Shipped</span>
                      </Button>
                    )}
                  </div>
                )}
              </div>
            </CardContent>
          </Card>
        ))}

        {orders.length === 0 && !loading && (
          <div className="text-center py-12">
            <Package className="h-12 w-12 text-muted-foreground mx-auto mb-4" />
            <h3 className="text-lg font-semibold text-foreground mb-2">No Packed Orders</h3>
            <p className="text-muted-foreground">
              {fromDate || toDate || searchTerm
                ? 'No orders match your filters'
                : 'No orders have been packed yet'}
            </p>
          </div>
        )}

        {/* Only a window of orders is fetched at a time - there are over
            twelve thousand, and sending them all locked up the browser. */}
        {hasMore && (
          <div className="flex flex-col items-center gap-2 py-6">
            <p className="text-sm text-muted-foreground">
              Showing {orders.length} of {total.toLocaleString()} orders
            </p>
            <Button onClick={handleLoadMore} disabled={loadingMore} variant="outline">
              {loadingMore
                ? <><Loader2 className="h-4 w-4 mr-2 animate-spin" />Loading...</>
                : `Load ${Math.min(PAGE_SIZE, total - orders.length)} more`}
            </Button>
          </div>
        )}
        {!hasMore && orders.length > 0 && (
          <p className="py-6 text-center text-sm text-muted-foreground">
            All {total.toLocaleString()} order{total === 1 ? '' : 's'} shown
          </p>
        )}
      </div>

      {/* Confirmation Dialog */}
      <AlertDialog open={confirmDialogOpen} onOpenChange={setConfirmDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Confirm State Change</AlertDialogTitle>
            <AlertDialogDescription>
              {selectedAction === 'ready_to_pack' ? (
                <>
                  Are you sure you want to revert order <strong>#{orders.find(o => o.id === selectedOrderId)?.number}</strong> to Ready to Pack state?
                  <div className="mt-2 p-2 bg-yellow-50 dark:bg-yellow-900/20 rounded text-sm">
                    <strong>Note:</strong> The order will move back to Ready to Pack page.
                  </div>
                </>
              ) : (
                <>
                  Are you sure you want to revert order <strong>#{orders.find(o => o.id === selectedOrderId)?.number}</strong> to Picking state?
                  <div className="mt-2 p-2 bg-yellow-50 dark:bg-yellow-900/20 rounded text-sm">
                    <strong>Warning:</strong> All items will be reset to unpicked state and the order will return to the pick list.
                  </div>
                </>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={changingState}>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={handleConfirmStateChange} disabled={changingState}>
              {changingState ? 'Processing...' : 'Yes, Change State'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Closing an order as shipped. A real dialog, not a native confirm():
          browsers suppress those after a few in a row, which made the OK
          button do nothing and left the order open. */}
      <AlertDialog
        open={shipTarget !== null}
        onOpenChange={(open) => { if (!open) setShipTarget(null) }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Close order as shipped?</AlertDialogTitle>
            <AlertDialogDescription asChild>
              <div className="space-y-2">
                <p>
                  Order <strong>#{shipTarget?.number}</strong>
                  {shipTarget?.customer_name ? ` for ${shipTarget.customer_name}` : ''} will
                  be marked as shipped and will leave this list.
                </p>
                <p className="rounded-md bg-muted px-3 py-2 text-sm">
                  No email will be sent to the customer.
                </p>
              </div>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={shippingId !== null}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                // Keep the dialog up while the request is in flight, so a slow
                // network cannot look like a click that did nothing.
                e.preventDefault()
                handleConfirmShipped()
              }}
              disabled={shippingId !== null}
              className="bg-emerald-600 hover:bg-emerald-700"
            >
              {shippingId !== null ? 'Closing...' : 'Yes, mark shipped'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
