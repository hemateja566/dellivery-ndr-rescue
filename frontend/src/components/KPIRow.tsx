import type { MetricsSummary } from '@/api/client'

/**
 * KPI row for the ops dashboard.
 * Shows absolute counts with denominators so the rescue rate isn't inflated.
 */
export function KPIRow({ metrics }: { metrics: MetricsSummary | null }) {
  if (!metrics) return null

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      {[
        { label: 'Contacted', value: metrics.contacted, desc: 'Unique NDR shipments contacted' },
        { label: 'Resolved', value: metrics.resolved, desc: 'Valid terminal outcomes' },
        { label: 'Rescued', value: metrics.rescued, desc: 'TMS-confirmed after reconciliation' },
        {
          label: 'Rescue rate',
          value: (metrics.rescue_rate * 100).toFixed(1) + '%',
          desc: 'Rescued ÷ contacted (denominator shown)',
        },
        {
          label: 'Est. gross savings',
          value: `₹${metrics.estimated_gross_savings_inr?.toLocaleString?.() ?? '—'}`,
          desc: 'Rescued × ₹150–₹200 (estimate)',
        },
        {
          label: 'Median TTR',
          value: metrics.median_time_to_resolve_minutes ?? '—',
          desc: 'Minutes from NDR to resolution',
        },
      ].map((item) => (
        <div key={item.label} className="bg-white p-4 rounded-xl shadow-sm border border-gray-200">
          <p className="text-sm text-gray-500 uppercase tracking-wider">{item.label}</p>
          <p className="text-2xl font-bold mt-1">{item.value}</p>
          <p className="text-xs text-gray-400 mt-1">{item.desc}</p>
        </div>
      ))}
    </div>
  )
}
