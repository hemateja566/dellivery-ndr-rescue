import { useState, useEffect, useCallback } from 'react'
import { shipmentsApi, conversationsApi, metricsApi, evalApi } from '@/api/client'
import type { Shipment, Conversation, Message, TimelineEvent, MetricsSummary } from '@/api/client'

/** Hook to fetch the shipment list with optional filters. */
export function useShipments(params?: {
  q?: string
  reason?: string
  status?: string
  language?: string
}) {
  const [data, setData] = useState<Shipment[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const list = await shipmentsApi.list(params)
      setData(list)
      setError(null)
    } catch (e: any) {
      setError(e.message || 'Failed to load shipments')
    } finally {
      setLoading(false)
    }
  }, [params])

  useEffect(() => {
    load()
  }, [load])

  return { data, loading, error, refetch: load }
}

/** Hook to fetch metrics summary for the ops dashboard KPI row. */
export function useMetrics() {
  const [data, setData] = useState<MetricsSummary | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    metricsApi.summary().then(setData).finally(() => setLoading(false))
  }, [])

  return { data, loading }
}

/** Hook for a single conversation and its messages. */
export function useConversation(conversationId: string | null) {
  const [data, setData] = useState<Conversation | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    if (!conversationId) return
    setLoading(true)
    Promise.all([
      conversationsApi.get(conversationId),
      conversationsApi.listMessages(conversationId),
    ])
      .then(([conv, msgs]) => {
        setData(conv)
        setMessages(msgs)
      })
      .catch(console.error)
      .finally(() => setLoading(false))
  }, [conversationId])

  return { conversation: data, messages, loading }
}

/** Hook for the shipment timeline (append-only audit events). */
export function useTimeline(awb: string | null) {
  const [data, setData] = useState<TimelineEvent[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    if (!awb) return
    shipmentsApi.timeline(awb).then(setData).finally(() => setLoading(false))
  }, [awb])

  return { events: data, loading }
}

/** Eval hooks (used by the live-link evaluation flow). */
export function useEval() {
  const start = async (awb: string, tmsApiKey: string) => {
    return evalApi.start({ awb, tms_api_key: tmsApiKey })
  }
  const sendMessage = async (id: string, text: string) => {
    return evalApi.sendMessage(id, { text })
  }
  return { start, sendMessage }
}
