import { useState, useEffect } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { ConversationPanel } from '@/components/ConversationPanel'
import { TimelinePanel } from '@/components/TimelinePanel'
import { useConversation, useTimeline } from '@/hooks/useApi'
import { conversationsApi, shipmentsApi } from '@/api/client'

/**
 * Shipment detail page: masked customer/shipment facts, latest TMS state,
 * conversation panel, timeline panel and human takeover controls.
 */
export function ShipmentDetail() {
  const { awb } = useParams<{ awb: string }>()
  const navigate = useNavigate()
  const { conversation, messages, loading } = useConversation(null)
  const { events } = useTimeline(awb ?? null)
  const [shipment, setShipment] = useState<any>(null)
  const [takeoverStatus, setTakeoverStatus] = useState<'idle' | 'success' | 'error'>('idle')

  useEffect(() => {
    if (!awb) return
    shipmentsApi.get(awb).then(setShipment).catch(console.error)
  }, [awb])

  // If a conversation id becomes available (e.g. from URL query), load it.
  useEffect(() => {
    // conversation id could be passed via ?conversationId=
  }, [])

  const handleTakeover = async (operatorId: string) => {
    if (!conversation?.id) return
    try {
      await conversationsApi.takeover(conversation.id, operatorId)
      setTakeoverStatus('success')
    } catch {
      setTakeoverStatus('error')
    }
  }

  const handleRelease = async (operatorId: string) => {
    if (!conversation?.id) return
    try {
      await conversationsApi.release(conversation.id, operatorId)
      setTakeoverStatus('success')
    } catch {
      setTakeoverStatus('error')
    }
  }

  if (!shipment) {
    return (
      <div className="min-h-screen flex items-center justify-center p-4">
        <div className="text-center">
          {loading ? (
            <p className="text-gray-600">Loading shipment…</p>
          ) : (
            <div>
              <p className="text-red-600 font-medium">Shipment not found</p>
              <button
                onClick={() => navigate(-1)}
                className="mt-3 px-4 py-2 bg-blue-600 text-white rounded-lg text-sm hover:bg-blue-700"
              >
                Back
              </button>
            </div>
          )}
        </div>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-gray-50 p-4 md:p-6">
      <nav className="mb-4">
        <button
          onClick={() => navigate(-1)}
          className="text-sm text-blue-600 hover:underline flex items-center gap-1"
        >
          ← Back to shipments
        </button>
      </nav>

      <header className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-gray-900">Shipment {shipment.awb}</h1>
          <p className="text-gray-600 text-sm mt-1">
            {shipment.ndr_reason ?? 'N/A'} · {shipment.customer_language ?? '—'}
          </p>
        </div>
        <div className="flex gap-2">
          <span className="px-2 py-1 rounded bg-gray-100 text-gray-700 text-xs font-medium">
            TMS: {shipment.tms_status ?? '—'}
          </span>
        </div>
      </header>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left: masked facts + conversation */}
        <div className="lg:col-span-7 flex flex-col gap-6">
          <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-5">
            <h2 className="font-semibold text-gray-900 mb-3">Shipment facts (PII masked)</h2>
            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-sm">
              <dt className="text-gray-500">AWB</dt>
              <dd className="font-mono text-gray-900">{shipment.awb}</dd>
              <dt className="text-gray-500">Brand</dt>
              <dd className="text-gray-900">{shipment.brand_id ?? '—'}</dd>
              <dt className="text-gray-500">NDR reason</dt>
              <dd className="text-gray-900">{shipment.ndr_reason ?? '—'}</dd>
              <dt className="text-gray-500">TMS status</dt>
              <dd className="text-gray-900">{shipment.tms_status ?? '—'}</dd>
              <dt className="text-gray-500">Customer language</dt>
              <dd className="text-gray-900">{shipment.customer_language ?? '—'}</dd>
              <dt className="text-gray-500">Version</dt>
              <dd className="text-gray-900">{shipment.version}</dd>
            </dl>
          </div>

          <div className="flex-1">
            <ConversationPanel
              conversation={conversation ?? undefined}
              messages={messages}
              onSend={async (text) => {
                if (!conversation?.id) return
                const msgs = await conversationsApi.sendMessage(conversation.id, text)
                return msgs
              }}
            />
          </div>
        </div>

        {/* Right: timeline + takeover */}
        <div className="lg:col-span-5 flex flex-col gap-6">
          <TimelinePanel events={events ?? []} />
          <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-5">
            <h2 className="font-semibold text-gray-900 mb-3">Human takeover</h2>
            <p className="text-sm text-gray-600 mb-3">
              Pause AI replies and let an operator handle the conversation.
            </p>
            <div className="space-y-2">
              <input
                id="operator-id"
                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
                placeholder="Operator id"
                defaultValue="ops-1"
              />
              <div className="flex gap-2">
                <button
                  onClick={() => handleTakeover((document.getElementById('operator-id') as HTMLInputElement).value || 'ops-1')}
                  disabled={takeoverStatus !== 'idle'}
                  className="flex-1 px-3 py-2 bg-orange-600 text-white rounded-lg text-sm font-medium disabled:opacity-50 hover:bg-orange-700"
                >
                  Take over
                </button>
                <button
                  onClick={() => handleRelease((document.getElementById('operator-id') as HTMLInputElement).value || 'ops-1')}
                  className="flex-1 px-3 py-2 border border-gray-300 rounded-lg text-sm font-medium text-gray-700 hover:bg-gray-50"
                >
                  Release
                </button>
              </div>
              {takeoverStatus === 'success' && (
                <p className="mt-2 text-xs text-green-600">Takeover status updated.</p>
              )}
              {takeoverStatus === 'error' && (
                <p className="mt-2 text-xs text-red-600">Failed to update takeover.</p>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
