import { useState, useEffect } from 'react'
import { KPIRow } from '@/components/KPIRow'
import { ShipmentList } from '@/components/ShipmentList'
import { useShipments, useMetrics } from '@/hooks/useApi'
import { healthApi } from '@/api/client'

/**
 * Ops dashboard: KPI row + shipment list + filters. The entry point for
 * operations staff to see exceptions and intervene safely.
 */
export function OpsDashboard() {
  const [backendReady, setBackendReady] = useState<boolean | null>(null)
  const { data: shipments, loading, error } = useShipments()
  const { data: metrics } = useMetrics()

  useEffect(() => {
    healthApi.ready()
      .then(() => setBackendReady(true))
      .catch(() => setBackendReady(false))
  }, [])

  if (backendReady === null) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center">
          <p className="text-gray-600">Connecting to backend…</p>
        </div>
      </div>
    )
  }

  if (!backendReady) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center">
          <p className="text-red-600 font-medium">Backend not reachable.</p>
          <p className="text-sm text-gray-500 mt-2">Start the FastAPI server on http://localhost:8000</p>
        </div>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-gray-50 p-4 md:p-6">
      <header className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Dellivery NDR Rescue</h1>
          <p className="text-gray-600 text-sm">Operations console · WhatsApp-style delivery rescue</p>
        </div>
        <div className="px-4 py-2 bg-green-100 text-green-800 rounded-lg text-xs font-medium border border-green-200">
          Backend connected
        </div>
      </header>

      <KPIRow metrics={metrics} />

      <div className="mt-6 flex flex-col lg:flex-row gap-6">
        <div className="flex-1 lg:w-3/5">
          <h2 className="text-lg font-semibold text-gray-900 mb-3">Shipments</h2>
          {error && (
            <div className="mb-3 p-3 rounded-lg bg-red-50 border border-red-200 text-red-800 text-sm">
              {error}
            </div>
          )}
          <ShipmentList shipments={shipments ?? []} />
          {loading && <p className="mt-3 text-xs text-gray-500">Loading…</p>}
        </div>

        <aside className="lg:w-2/5">
          <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-4 h-fit">
            <h3 className="font-semibold text-gray-900 mb-3">How to use</h3>
            <ul className="text-sm text-gray-700 space-y-2 list-disc pl-5">
              <li>Search by AWB or filter by NDR reason / TMS status.</li>
              <li>Open a shipment to view its conversation, timeline and metrics.</li>
              <li>Use human takeover to pause AI and reply as an operator.</li>
              <li>Rescued = TMS-confirmed action after reconciliation.</li>
            </ul>
            <div className="mt-4 p-3 rounded-lg bg-blue-50 border border-blue-200 text-blue-800 text-xs">
              <p className="font-medium mb-1">Safety note</p>
              <p>PII is masked by default in the UI. Customer confirmation is required before any TMS mutation.</p>
            </div>
          </div>
        </aside>
      </div>
    </div>
  )
}
