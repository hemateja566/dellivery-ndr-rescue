import type { TimelineEvent } from '@/api/client'

/**
 * Timeline panel: append-only audit events for a shipment. Every event shows
 * type, actor, UTC timestamp and a redacted payload. Never overwritten.
 */
interface TimelinePanelProps {
  events: TimelineEvent[]
}

export function TimelinePanel({ events }: TimelinePanelProps) {
  if (events.length === 0) {
    return (
      <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-4 text-center text-gray-500 text-sm">
        No timeline events yet
      </div>
    )
  }

  return (
    <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden">
      <div className="p-3 border-b border-gray-200 bg-gray-50">
        <h3 className="font-semibold text-gray-900">Shipment timeline</h3>
      </div>
      <div className="divide-y divide-gray-200">
        {events.map((e) => (
          <div key={e.id} className="p-3 flex gap-3 relative">
            {/* timeline dot */}
            <div className="w-2 h-2 rounded-full bg-blue-500 mt-1.5 flex-shrink-0" />
            <div className="flex-1">
              <div className="flex items-center gap-2 text-xs text-gray-500 mb-1">
                <span className="font-mono text-gray-400">{e.event_type}</span>
                <span className="text-gray-500">•</span>
                <span className="font-semibold text-gray-700">{e.actor}</span>
              </div>
              <div className="text-sm text-gray-800 leading-relaxed">
                {e.payload_redacted ? (
                  <>
                    <code className="bg-gray-100 px-1.5 py-0.5 rounded text-[11px] text-gray-700 block mb-1">
                      {JSON.stringify(e.payload_redacted)}
                    </code>
                    <span className="text-[10px] text-gray-500">
                      {new Date(e.created_at).toLocaleString()}
                    </span>
                  </>
                ) : (
                  <span className="text-[10px] text-gray-500">
                    {new Date(e.created_at).toLocaleString()}
                  </span>
                )}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
