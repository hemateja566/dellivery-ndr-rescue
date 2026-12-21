import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ConversationPanel } from '@/components/ConversationPanel'
import { conversationsApi } from '@/api/client'

/**
 * WhatsApp-style customer chat simulator. Calls the same backend conversation
 * endpoints as the evaluation flow — no fake frontend-only conversation path.
 * Seeded with demo AWBs (synthetic/masked only).
 */
const DEMO_AWBS = ['AWB-DEMO-001', 'AWB-DEMO-002', 'AWB-DEMO-003']

export function ChatSimulatorPage() {
  const navigate = useNavigate()
  const [awb, setAwb] = useState(DEMO_AWBS[0])
  const [conversation, setConversation] = useState<any>(null)
  const [messages, setMessages] = useState<any[]>([])
  const [loading, setLoading] = useState(false)
  const [status, setStatus] = useState<'idle' | 'success' | 'error'>('idle')

  const startConversation = async () => {
    setLoading(true)
    setStatus('idle')
    try {
      const conv = await conversationsApi.start(awb)
      setConversation(conv)
      // Fetch the opening message the backend created for this conversation.
      const msgs = await conversationsApi.listMessages(conv.id)
      setMessages(msgs.map((m, i) => ({ ...m, id: `m${i}` })))
      setStatus('success')
    } catch (err) {
      setStatus('error')
      console.error(err)
    } finally {
      setLoading(false)
    }
  }

  const sendMessage = async (text: string) => {
    if (!conversation?.id) return
    setLoading(true)
    try {
      const replies = await conversationsApi.sendMessage(conversation.id, text)
      const newAgent = replies.map((m: any, i: number) => ({
        ...m,
        id: `agent-${Date.now()}-${i}`,
      }))
      setMessages((prev) => [...prev, ...newAgent])
      setStatus('success')
    } catch (err) {
      setStatus('error')
      console.error(err)
    } finally {
      setLoading(false)
    }
  }

  const goToDetail = () => {
    navigate(`/shipments/${awb}`)
  }

  return (
    <div className="min-h-screen bg-gray-50 p-4 md:p-6">
      <header className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Customer chat simulator</h1>
          <p className="text-gray-600 text-sm">
            Demo customer role-play. Calls the real backend conversation API.
          </p>
        </div>
        <button
          onClick={goToDetail}
          className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm hover:bg-blue-700"
        >
          Open shipment detail
        </button>
      </header>

      <div className="grid grid-cols-1 lg:grid-cols-4 gap-6">
        {/* Left: demo AWB selector */}
        <div className="lg:col-span-1">
          <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-4 h-fit">
            <h3 className="font-semibold text-gray-900 mb-3">Demo shipment</h3>
            <div className="space-y-2">
              {DEMO_AWBS.map((a) => (
                <button
                  key={a}
                  onClick={() => setAwb(a)}
                  className={`w-full text-left px-3 py-2 rounded-lg border text-sm ${
                    awb === a
                      ? 'bg-blue-50 border-blue-200 text-blue-700 font-medium'
                      : 'bg-white border-gray-200 text-gray-700 hover:bg-gray-50'
                  }`}
                >
                  {a}
                </button>
              ))}
            </div>
            <div className="mt-4">
              <button
                onClick={startConversation}
                disabled={loading}
                className="w-full px-4 py-2 bg-green-600 text-white rounded-lg text-sm font-medium disabled:opacity-50 hover:bg-green-700"
              >
                {loading ? 'Starting…' : 'Start conversation'}
              </button>
              {status === 'error' && (
                <p className="mt-2 text-xs text-red-600">Failed to start. Is the backend running?</p>
              )}
            </div>
          </div>
        </div>

        {/* Right: chat panel */}
        <div className="lg:col-span-3">
          <ConversationPanel
            conversation={conversation}
            messages={messages}
            onSend={sendMessage}
          />
        </div>
      </div>
    </div>
  )
}
