/**
 * API client for the Dellivery NDR Rescue backend.
 *
 * Calls the exact contract defined in the build guide. All PII is masked by
 * the backend before it reaches the frontend, so the UI never handles raw
 * customer phone numbers, emails, or addresses.
 */

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api'

export interface Shipment {
  id: string
  awb: string
  brand_id?: string | null
  ndr_reason?: string | null
  tms_status?: string | null
  customer_language?: string | null
  version: number
  created_at: string
  updated_at: string
}

export interface Conversation {
  id: string
  shipment_id: string
  state: string
  language?: string | null
  opted_out_at?: string | null
  reminder_sent_at?: string | null
  started_at?: string | null
  resolved_at?: string | null
}

export interface Message {
  id: string
  conversation_id: string
  sender: 'customer' | 'agent' | 'operator' | 'system'
  text_masked: string
  detected_language?: string | null
  intent?: string | null
  created_at: string
}

export interface TimelineEvent {
  id: string
  shipment_id: string
  conversation_id?: string | null
  event_type: string
  actor: string
  payload_redacted?: Record<string, unknown> | null
  created_at: string
}

export interface MetricsSummary {
  contacted: number
  resolved: number
  rescued: number
  rescue_rate: number
  median_time_to_resolve_minutes?: number | null
  p90_time_to_resolve_minutes?: number | null
  estimated_gross_savings_inr?: number | null
  estimated_net_savings_inr?: number | null
  denominator_note: string
}

export interface EvalStartRequest {
  awb: string
  tms_api_key: string
}

export interface EvalStartResponse {
  conversation_id: string
  messages: Array<{ text: string }>
}

export interface EvalMessageRequest {
  text: string
}

export interface EvalMessageResponse {
  messages: Array<{ text: string }>
}

class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
    this.name = 'ApiError'
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...options.headers,
    },
    ...options,
  })

  if (!res.ok) {
    let detail = `Request failed with status ${res.status}`
    try {
      const body = await res.json()
      detail = body.detail || detail
    } catch {
      // ignore parse errors
    }
    throw new ApiError(res.status, detail)
  }

  if (res.status === 204) return undefined as T
  return res.json()
}

/** Shipments */
export const shipmentsApi = {
  list: (params?: {
    q?: string
    reason?: string
    status?: string
    language?: string
    limit?: number
    offset?: number
  }) => {
    const qs = new URLSearchParams()
    if (params?.q) qs.set('q', params.q)
    if (params?.reason) qs.set('reason', params.reason)
    if (params?.status) qs.set('status', params.status)
    if (params?.language) qs.set('language', params.language)
    if (params?.limit) qs.set('limit', String(params.limit))
    if (params?.offset) qs.set('offset', String(params.offset))
    return request<Shipment[]>(`/shipments?${qs.toString()}`)
  },
  get: (awb: string) => request<Shipment>(`/shipments/${encodeURIComponent(awb)}`),
  timeline: (awb: string) =>
    request<TimelineEvent[]>(`/shipments/${encodeURIComponent(awb)}/timeline`),
  masked: (awb: string) =>
    request<Record<string, unknown>>(`/shipments/${encodeURIComponent(awb)}/masked`),
}

/** Conversations */
export const conversationsApi = {
  start: (awb: string) =>
    request<Conversation>(`/conversations`, {
      method: 'POST',
      body: JSON.stringify({ awb }),
    }),
  sendMessage: (conversationId: string, text: string) =>
    request<Message[]>(`/conversations/${conversationId}/messages`, {
      method: 'POST',
      body: JSON.stringify({ text }),
    }),
  get: (conversationId: string) =>
    request<Conversation>(`/conversations/${conversationId}`),
  listMessages: (conversationId: string) =>
    request<Message[]>(`/conversations/${conversationId}/messages`),
  confirm: (conversationId: string, confirmed: boolean) =>
    request<{ messages: Array<{ text: string }>; state: string }>(
      `/conversations/${conversationId}/confirm`,
      { method: 'POST', body: JSON.stringify({ confirmed }) },
    ),
  takeover: (conversationId: string, operatorId: string) =>
    request(`/conversations/${conversationId}/takeover`, {
      method: 'POST',
      body: JSON.stringify({ operator_id: operatorId }),
    }),
  release: (conversationId: string, operatorId: string) =>
    request(`/conversations/${conversationId}/release`, {
      method: 'POST',
      body: JSON.stringify({ operator_id: operatorId }),
    }),
  operatorMessage: (conversationId: string, operatorId: string, text: string) =>
    request(
      `/operators/conversations/${conversationId}/messages`,
      {
        method: 'POST',
        body: JSON.stringify({ operator_id: operatorId, text }),
      },
    ),
}

/** Metrics */
export const metricsApi = {
  summary: () => request<MetricsSummary>('/metrics/summary'),
}

/** Evaluation (exact contract from the build guide) */
export const evalApi = {
  start: (req: EvalStartRequest) => request<EvalStartResponse>('/api/eval/conversations', {
    method: 'POST',
    body: JSON.stringify(req),
  }),
  sendMessage: (id: string, req: EvalMessageRequest) =>
    request<EvalMessageResponse>(`/api/eval/conversations/${id}/messages`, {
      method: 'POST',
      body: JSON.stringify(req),
    }),
}

/** Health */
export const healthApi = {
  ready: () => request<{ status: string }>('/ready'),
}
