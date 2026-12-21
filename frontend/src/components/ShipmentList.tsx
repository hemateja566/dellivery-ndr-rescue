import { useState } from 'react'
import type { Shipment } from '@/api/client'

/**
 * Shipment list with search + filters. Used by the ops console to find
 * exceptions and intervene safely.
 */
interface ShipmentListProps {
  shipments: Shipment[]
}

export function ShipmentList({ shipments }: ShipmentListProps) {
  const [q, setQ] = useState<string>('')
  const [reason, setReason] = useState<string>('')
  const [status, setStatus] = useState<string>('')

  const filtered = shipments.filter((s) => {
    const matchQ = s.awb.toLowerCase().includes(q.toLowerCase())
    const matchR = !reason || s.ndr_reason === reason
    const matchS = !status || s.tms_status === status
    return matchQ && matchR && matchS
  })

  const reasons = Array.from(
    new Set(shipments.map((s) => s.ndr_reason).filter((x): x is string => Boolean(x))),
  )
  const statuses = Array.from(
    new Set(shipments.map((s) => s.tms_status).filter((x): x is string => Boolean(x))),
  )

  return (
    <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden">
      <div className="p-4 border-b border-gray-200 flex gap-2 flex-wrap md:flex-nowrap">
        <input
          className="flex-1 min-w-[200px] border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
          placeholder="Search AWB…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <select
          className="border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        >
          <option value="">All reasons</option>
          {reasons.map((r) => (
            <option key={r} value={r}>
              {r}
            </option>
          ))}
        </select>
        <select
          className="border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
        >
          <option value="">All statuses</option>
          {statuses.map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              <th className="px-4 py-3 text-left text-gray-500 font-medium">AWB</th>
              <th className="px-4 py-3 text-left text-gray-500 font-medium">NDR reason</th>
              <th className="px-4 py-3 text-left text-gray-500 font-medium">TMS status</th>
              <th className="px-4 py-3 text-left text-gray-500 font-medium">Language</th>
              <th className="px-4 py-3 text-left text-gray-500 font-medium">Updated</th>
              <th className="px-4 py-3 text-right text-gray-500 font-medium">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-200 bg-white">
            {filtered.map((s) => (
              <tr key={s.id} className="hover:bg-gray-50 transition-colors">
                <td className="px-4 py-3 font-mono text-sm">{s.awb}</td>
                <td className="px-4 py-3 text-sm text-gray-700">{s.ndr_reason ?? '—'}</td>
                <td className="px-4 py-3 text-sm text-gray-700">{s.tms_status ?? '—'}</td>
                <td className="px-4 py-3 text-sm text-gray-700">{s.customer_language ?? '—'}</td>
                <td className="px-4 py-3 text-sm text-gray-500">
                  {new Date(s.updated_at).toLocaleString()}
                </td>
                <td className="px-4 py-3 text-right">
                  <button className="text-blue-600 hover:text-blue-800 text-sm font-medium">Open</button>
                </td>
              </tr>
            ))}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-gray-500">
                  No shipments found
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {filtered.length < shipments.length && (
        <div className="px-4 py-2 text-xs text-gray-500 border-t border-gray-200 bg-gray-50">
          Showing {filtered.length} of {shipments.length} shipments
        </div>
      )}
    </div>
  )
}
