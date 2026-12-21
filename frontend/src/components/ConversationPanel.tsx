import { useEffect, useRef, useState } from 'react'
import type { Conversation, Message } from '@/api/client'
import { ChatBubble } from './ChatBubble'

/**
 * Conversation panel: chronological customer/agent/operator messages with a
 * send box at the bottom. Used both in the ops console and chat simulator.
 */
interface ConversationPanelProps {
  conversation?: Conversation | null
  messages: Message[]
  onSend?: (text: string) => void
}

export function ConversationPanel({ conversation, messages, onSend }: ConversationPanelProps) {
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const endRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!input.trim() || !onSend || sending) return
    setSending(true)
    try {
      await onSend(input)
      setInput('')
    } catch (err) {
      console.error(err)
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="h-full flex flex-col bg-white rounded-xl shadow-sm border border-gray-200">
      <div className="p-3 border-b border-gray-200 flex items-center justify-between">
        <h3 className="font-semibold text-gray-900">Conversation</h3>
        <span className="text-[10px] px-2 py-1 rounded-full bg-gray-100 text-gray-600">
          {conversation?.state ?? '—'}
        </span>
      </div>
      <div className="flex-1 overflow-y-auto p-4 space-y-2">
        {messages.map((m) => (
          <ChatBubble key={m.id} message={m} />
        ))}
        <div ref={endRef} />
      </div>
      <form onSubmit={handleSend} className="p-3 border-t border-gray-200 bg-gray-50">
        <div className="flex gap-2">
          <input
            className="flex-1 border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
            placeholder="Type a message…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={sending}
          />
          <button
            type="submit"
            disabled={!input.trim() || sending}
            className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm font-medium disabled:opacity-50 disabled:cursor-not-allowed hover:bg-blue-700 transition-colors"
          >
            Send
          </button>
        </div>
      </form>
    </div>
  )
}
