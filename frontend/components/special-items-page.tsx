"use client"

import { useState, useEffect, useMemo } from "react"
import {
  Search, Loader2, RefreshCw, Check, Clock, Play, X, Stamp, PenTool, BookMarked, Sparkles, Truck,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Card, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Dialog, DialogContent } from "@/components/ui/dialog"
import { BinBadge } from "@/components/bin-badge"
import {
  productionService,
  type ProductionJob,
  type ProductionStats,
  type ProductionKind,
} from "@/services/production.service"
import { toast } from "sonner"

const KIND_ICONS: Record<ProductionKind, typeof Stamp> = {
  stamp: Stamp,
  engraving: PenTool,
  binding: BookMarked,
  other: Sparkles,
}

export function SpecialItemsPage() {
  const [jobs, setJobs] = useState<ProductionJob[]>([])
  const [stats, setStats] = useState<ProductionStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState<number | null>(null)
  const [searchTerm, setSearchTerm] = useState("")
  const [stageFilter, setStageFilter] = useState("open")
  const [kindFilter, setKindFilter] = useState("all")
  const [previewImage, setPreviewImage] = useState<string | null>(null)

  useEffect(() => {
    loadJobs()
    loadStats()
  }, [stageFilter, kindFilter])

  /**
   * `silent` leaves the loading flag alone. Raising it swaps the list for a
   * spinner, which unmounts the rows and snaps the page back to the top —
   * losing the user's place after every action. Only the first load should
   * blank the screen.
   */
  const loadJobs = async ({ silent = false }: { silent?: boolean } = {}) => {
    try {
      if (!silent) setLoading(true)
      setJobs(await productionService.getJobs({
        // "open" is the default server-side view, so send nothing for it
        stage: stageFilter === 'open' ? undefined : stageFilter,
        kind: kindFilter === 'all' ? undefined : kindFilter,
      }))
    } catch (error: any) {
      console.error('Failed to load special items:', error)
      toast.error('Failed to load special items: ' + (error.response?.data?.error || error.message))
    } finally {
      if (!silent) setLoading(false)
    }
  }

  const loadStats = async () => {
    try {
      setStats(await productionService.getStats())
    } catch (error) {
      console.error('Failed to load production stats:', error)
    }
  }

  // Jobs leave the list when they stop matching the filter, so drop them
  // optimistically and put them back if the server disagrees
  const runAction = async (job: ProductionJob, action: () => Promise<any>, removes: boolean) => {
    const previous = jobs
    setBusyId(job.id)
    if (removes && stageFilter !== 'all') {
      setJobs((prev) => prev.filter((j) => j.id !== job.id))
    }
    try {
      const result = await action()
      toast.success(result.message)
      if (!removes || stageFilter === 'all') await loadJobs({ silent: true })
      await loadStats()
    } catch (error: any) {
      console.error('Production action failed:', error)
      toast.error(error.response?.data?.error || error.message)
      setJobs(previous)
    } finally {
      setBusyId(null)
    }
  }

  const handleStart = (job: ProductionJob) =>
    runAction(job, () => productionService.setStage(job.id, 'in_progress'), false)

  // Detail edits keep the job on screen - it has not left this stage, it just
  // now says what it is waiting on.
  const handleUpdate = (job: ProductionJob, fields: Parameters<typeof productionService.updateJob>[1]) =>
    runAction(job, () => productionService.updateJob(job.id, fields), false)

  const handleReady = (job: ProductionJob) =>
    runAction(job, () => productionService.markReady(job.id), true)

  const handleCancel = (job: ProductionJob) => {
    if (!confirm(`Cancel production of ${job.qty}x ${job.sku} for order #${job.order_number}?\n\nThe units will be recorded as short on the order.`)) return
    runAction(job, () => productionService.setStage(job.id, 'cancelled'), true)
  }

  const handleShipWithout = (job: ProductionJob) => {
    if (!confirm(`Ship order #${job.order_number} without ${job.title}?\n\nThe rest of the order goes to a bin now and this item follows as a separate shipment.`)) return
    runAction(job, () => productionService.shipWithout(job.order_id), false)
  }

  const filteredJobs = useMemo(() => {
    if (!searchTerm.trim()) return jobs
    const term = searchTerm.toLowerCase()
    return jobs.filter(
      (j) =>
        j.sku.toLowerCase().includes(term) ||
        j.title.toLowerCase().includes(term) ||
        j.order_number.toLowerCase().includes(term) ||
        j.customer_name.toLowerCase().includes(term) ||
        j.instructions.toLowerCase().includes(term)
    )
  }, [jobs, searchTerm])

  const stageBadge = (job: ProductionJob) => {
    if (job.stage === 'ready') return <Badge className="bg-green-600 hover:bg-green-600">Ready</Badge>
    if (job.stage === 'cancelled') return <Badge variant="secondary">Cancelled</Badge>
    if (job.stage === 'in_progress') return <Badge className="bg-blue-600 hover:bg-blue-600">In Production</Badge>
    return <Badge className="bg-amber-500 hover:bg-amber-500">Waiting</Badge>
  }

  // Anything sitting for a week is worth a second look
  const waitBadge = (days: number) => {
    if (days < 3) return null
    return (
      <Badge
        variant="outline"
        className={days >= 7
          ? "border-red-500 text-red-600 dark:text-red-400"
          : "border-amber-500 text-amber-600 dark:text-amber-400"}
      >
        <Clock className="h-3 w-3 mr-1" />
        {days} day{days === 1 ? '' : 's'}
      </Badge>
    )
  }

  return (
    <div className="p-4 space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-foreground">Special Items</h1>
          <p className="text-sm text-muted-foreground">
            Custom stamps, engraving and binding — being made, not out of stock
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => { loadJobs(); loadStats() }} disabled={loading}>
          <RefreshCw className={loading ? "h-4 w-4 animate-spin" : "h-4 w-4"} />
        </Button>
      </div>

      {stats && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
          {[
            { label: 'Waiting', value: stats.waiting },
            { label: 'In production', value: stats.in_progress },
            { label: 'Orders held', value: stats.orders_held },
            { label: 'Finished today', value: stats.ready_today },
          ].map((s) => (
            <Card key={s.label}>
              <CardContent className="p-3 text-center">
                <div className="text-2xl font-bold text-foreground">{s.value}</div>
                <div className="text-xs text-muted-foreground">{s.label}</div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <div className="flex flex-col md:flex-row gap-2">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
          <Input
            placeholder="Search item, order or customer..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="pl-9"
          />
        </div>
        <Select value={stageFilter} onValueChange={setStageFilter}>
          <SelectTrigger className="md:w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="open">Open</SelectItem>
            <SelectItem value="waiting">Waiting</SelectItem>
            <SelectItem value="in_progress">In Production</SelectItem>
            <SelectItem value="ready">Ready</SelectItem>
            <SelectItem value="cancelled">Cancelled</SelectItem>
          </SelectContent>
        </Select>
        <Select value={kindFilter} onValueChange={setKindFilter}>
          <SelectTrigger className="md:w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All types</SelectItem>
            <SelectItem value="stamp">Custom Stamps</SelectItem>
            <SelectItem value="engraving">Engraving</SelectItem>
            <SelectItem value="binding">Book Binding</SelectItem>
            <SelectItem value="other">Other</SelectItem>
          </SelectContent>
        </Select>
      </div>

      {loading ? (
        <div className="flex items-center justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      ) : filteredJobs.length === 0 ? (
        <Card>
          <CardContent className="p-10 text-center text-muted-foreground">
            <Sparkles className="h-8 w-8 mx-auto mb-2 opacity-50" />
            <p className="font-medium">Nothing in production</p>
            <p className="text-sm">Custom stamps, engraving and binding will appear here automatically.</p>
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {filteredJobs.map((job) => {
            const Icon = KIND_ICONS[job.kind] || Sparkles
            const busy = busyId === job.id

            return (
              <Card key={job.id} className="overflow-hidden">
                <CardContent className="p-4">
                  <div className="flex flex-col md:flex-row gap-4">
                    <img
                      src={job.image_url || "/placeholder.svg"}
                      alt={job.title}
                      onClick={() => setPreviewImage(job.image_url || "/placeholder.svg")}
                      className="w-full md:w-20 h-40 md:h-20 rounded-md object-cover cursor-pointer hover:opacity-80 transition-opacity flex-shrink-0"
                    />

                    <div className="flex-1 min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline" className="gap-1">
                          <Icon className="h-3 w-3" />
                          {job.kind_display}
                        </Badge>
                        {stageBadge(job)}
                        {waitBadge(job.days_waiting)}
                        {job.ordered_from_supplier ? (
                          <Badge variant="outline" className="border-emerald-500 text-emerald-700">
                            Ordered{job.supplier ? ` — ${job.supplier}` : ''}
                          </Badge>
                        ) : (
                          <Badge variant="outline" className="border-amber-500 text-amber-700">
                            Not ordered
                          </Badge>
                        )}
                        {job.blocking_only && (
                          <Badge variant="outline" className="border-violet-500 text-violet-600 dark:text-violet-400">
                            Only this is holding the order
                          </Badge>
                        )}
                      </div>

                      <h3 className="font-semibold text-foreground leading-tight">
                        {job.qty > 1 && <span className="text-primary">{job.qty}× </span>}
                        {job.title}
                      </h3>
                      <p className="text-sm text-muted-foreground">SKU: {job.sku}</p>

                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <span className="text-sm text-foreground">
                          Order <span className="font-semibold">#{job.order_number}</span>
                        </span>
                        <span className="text-sm text-muted-foreground">{job.customer_name}</span>
                        <BinBadge
                          label={job.bin_label}
                          emptyLabel="Not on the floor"
                        />
                      </div>

                      {job.instructions && (
                        <p className="text-sm text-foreground bg-muted rounded-md px-2 py-1 mt-1">
                          {job.instructions}
                        </p>
                      )}
                      {job.notes && (
                        <p className="text-xs text-muted-foreground italic">{job.notes}</p>
                      )}

                      {/* One actionable line instead of a bare "Waiting" */}
                      <p className="text-sm font-medium text-foreground pt-1">
                        {job.status_summary}
                      </p>

                      {/* Let staff say what it is blocked on, without leaving the page */}
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <Input
                          defaultValue={job.waiting_on}
                          placeholder="Waiting on…"
                          className="h-8 w-44 text-xs"
                          onBlur={(e) => {
                            const value = e.target.value.trim()
                            if (value !== (job.waiting_on || '')) {
                              handleUpdate(job, { waiting_on: value })
                            }
                          }}
                        />
                        <Input
                          defaultValue={job.supplier}
                          placeholder="Supplier"
                          className="h-8 w-36 text-xs"
                          onBlur={(e) => {
                            const value = e.target.value.trim()
                            if (value !== (job.supplier || '')) {
                              handleUpdate(job, { supplier: value })
                            }
                          }}
                        />
                        <Button
                          size="sm"
                          variant={job.ordered_from_supplier ? 'secondary' : 'outline'}
                          className="h-8 text-xs"
                          onClick={() => handleUpdate(job, {
                            ordered_from_supplier: !job.ordered_from_supplier,
                          })}
                        >
                          {job.ordered_from_supplier ? 'Mark not ordered' : 'Mark ordered'}
                        </Button>
                      </div>
                    </div>

                    <div className="flex md:flex-col gap-2 flex-wrap md:w-44 flex-shrink-0">
                      {job.stage === 'waiting' && (
                        <Button size="sm" variant="outline" onClick={() => handleStart(job)} disabled={busy}>
                          <Play className="h-3 w-3 mr-1" />
                          Start
                        </Button>
                      )}
                      {(job.stage === 'waiting' || job.stage === 'in_progress') && (
                        <>
                          <Button
                            size="sm"
                            onClick={() => handleReady(job)}
                            disabled={busy}
                            className="bg-green-600 hover:bg-green-700"
                          >
                            {busy ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <Check className="h-3 w-3 mr-1" />}
                            Ready
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => handleShipWithout(job)}
                            disabled={busy}
                            title="Send the rest of the order now; this item follows separately"
                          >
                            <Truck className="h-3 w-3 mr-1" />
                            Ship without
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => handleCancel(job)}
                            disabled={busy}
                            className="border-red-500 text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/30"
                          >
                            <X className="h-3 w-3 mr-1" />
                            Cancel
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                </CardContent>
              </Card>
            )
          })}
        </div>
      )}

      <Dialog open={!!previewImage} onOpenChange={() => setPreviewImage(null)}>
        <DialogContent className="max-w-2xl p-2">
          {previewImage && <img src={previewImage} alt="" className="w-full h-auto rounded" />}
        </DialogContent>
      </Dialog>
    </div>
  )
}
