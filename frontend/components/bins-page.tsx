"use client"

import { useState, useEffect, useMemo } from "react"
import { Search, Loader2, RefreshCw, Box, PackageOpen, DownloadCloud, CheckCircle } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Card, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { binsService, type BinOverview, type BinStats } from "@/services/bins.service"
import { toast } from "sonner"

export function BinsPage() {
  const [bins, setBins] = useState<BinOverview[]>([])
  const [stats, setStats] = useState<BinStats | null>(null)
  const [loading, setLoading] = useState(true)
  const [admitting, setAdmitting] = useState(false)
  const [searchTerm, setSearchTerm] = useState("")

  useEffect(() => {
    load()
  }, [])

  const load = async () => {
    try {
      setLoading(true)
      const [binData, statData] = await Promise.all([binsService.getBins(), binsService.getStats()])
      setBins(binData)
      setStats(statData)
    } catch (error: any) {
      console.error('Failed to load bins:', error)
      toast.error('Failed to load bins: ' + (error.response?.data?.error || error.message))
    } finally {
      setLoading(false)
    }
  }

  const handleAdmit = async () => {
    try {
      setAdmitting(true)
      const result = await binsService.admit()
      toast.success(
        result.admitted
          ? `${result.admitted} order${result.admitted === 1 ? '' : 's'} moved onto the floor`
          : 'No orders could be placed — the bins are full'
      )
      await load()
    } catch (error: any) {
      console.error('Failed to admit orders:', error)
      toast.error(error.response?.data?.error || error.message)
    } finally {
      setAdmitting(false)
    }
  }

  // Search matches the bin label or anything inside it, so a packer can find
  // an order without knowing where it was put
  const filteredBins = useMemo(() => {
    if (!searchTerm.trim()) return bins
    const term = searchTerm.toLowerCase()
    return bins.filter(
      (b) =>
        b.label.toLowerCase().includes(term) ||
        b.orders.some(
          (o) =>
            o.order_number.toLowerCase().includes(term) ||
            o.customer_name.toLowerCase().includes(term)
        )
    )
  }, [bins, searchTerm])

  const fillColour = (bin: BinOverview) => {
    if (bin.used === 0) return "bg-muted"
    const ratio = bin.used / Math.max(bin.capacity, 1)
    if (ratio >= 1) return "bg-red-500"
    if (ratio >= 0.7) return "bg-amber-500"
    return "bg-emerald-500"
  }

  return (
    <div className="p-4 space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-foreground">Bins</h1>
          <p className="text-sm text-muted-foreground">What is sitting in each bin on the floor</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={handleAdmit} disabled={admitting || loading}>
            {admitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <DownloadCloud className="h-4 w-4" />}
            <span className="ml-1 hidden sm:inline">Fill bins</span>
          </Button>
          <Button variant="outline" size="sm" onClick={load} disabled={loading}>
            <RefreshCw className={loading ? "h-4 w-4 animate-spin" : "h-4 w-4"} />
          </Button>
        </div>
      </div>

      {stats && (
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
          {[
            { label: 'Orders on the floor', value: stats.orders_on_floor },
            { label: 'Waiting for space', value: stats.orders_waiting },
            { label: 'Space used', value: `${stats.used_units}/${stats.capacity_units}` },
            { label: 'Own-box orders', value: stats.cartons_open },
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

      <div className="relative">
        <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
        <Input
          placeholder="Find a bin, order number or customer..."
          value={searchTerm}
          onChange={(e) => setSearchTerm(e.target.value)}
          className="pl-9"
        />
      </div>

      {loading ? (
        <div className="flex items-center justify-center py-16">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      ) : filteredBins.length === 0 ? (
        <Card>
          <CardContent className="p-10 text-center text-muted-foreground">
            <Box className="h-8 w-8 mx-auto mb-2 opacity-50" />
            <p className="font-medium">No bins to show</p>
            <p className="text-sm">Use “Fill bins” to move waiting orders onto the floor.</p>
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {filteredBins.map((bin) => {
            const isCarton = bin.kind === 'carton'
            const Icon = isCarton ? PackageOpen : Box

            return (
              <Card key={bin.id} className={bin.used === 0 ? "opacity-60" : undefined}>
                <CardContent className="p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <Icon className={isCarton ? "h-5 w-5 text-indigo-600 dark:text-indigo-400" : "h-5 w-5 text-sky-600 dark:text-sky-400"} />
                      <span className="font-bold text-foreground truncate">
                        {isCarton ? bin.label : `Bin ${bin.label}`}
                      </span>
                    </div>
                    <span className="text-xs text-muted-foreground whitespace-nowrap">
                      {isCarton ? `${bin.used} items` : `${bin.used}/${bin.capacity}`}
                    </span>
                  </div>

                  {!isCarton && (
                    <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
                      <div
                        className={`h-full rounded-full transition-all ${fillColour(bin)}`}
                        style={{ width: `${Math.min(100, (bin.used / Math.max(bin.capacity, 1)) * 100)}%` }}
                      />
                    </div>
                  )}

                  {bin.orders.length === 0 ? (
                    <p className="text-sm text-muted-foreground italic">Empty</p>
                  ) : (
                    <ul className="space-y-1.5">
                      {bin.orders.map((o) => (
                        <li key={o.order_id} className="flex items-center justify-between gap-2 text-sm">
                          <span className="min-w-0 truncate">
                            <span className="font-semibold text-foreground">#{o.order_number}</span>{' '}
                            <span className="text-muted-foreground">{o.customer_name}</span>
                          </span>
                          <span className="flex items-center gap-1.5 flex-shrink-0">
                            {o.ready_to_pack && (
                              <Badge className="bg-green-600 hover:bg-green-600 gap-1">
                                <CheckCircle className="h-3 w-3" />
                                Pack
                              </Badge>
                            )}
                            <span className="text-xs text-muted-foreground">{o.slots}</span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </CardContent>
              </Card>
            )
          })}
        </div>
      )}
    </div>
  )
}
