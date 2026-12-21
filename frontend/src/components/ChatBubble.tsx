import type { Message } from '@/api/client'

/**
 * Single chat bubble. Customer messages are right-aligned (green), agent/operator
 * messages left-aligned (blue/gray). Timestamps shown below.
 */
interface ChatBubbleProps {
  message: Message
}

export function ChatBubble({ message }: ChatBubbleProps) {
  const isCustomer = message.sender === 'customer'
  const time = new Date(message.created_at).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
  })

  const senderLabel =
    message.sender === 'agent'
      ? 'Agent'
      : message.sender === 'operator'
        ? 'Operator'
        : message.sender === 'system'
          ? 'System'
          : 'Customer'

  const bubbleClass =
    isCustomer
      ? 'bg-green-100 text-green-900 rounded-2xl rounded-tr-none ml-auto'
      : message.sender === 'operator'
        ? 'bg-blue-100 text-blue-900 rounded-2xl rounded-tl-none'
        : 'bg-gray-200 text-gray-900 rounded-2xl rounded-tr-none'

  return (
    <div className={`flex ${isCustomer ? 'justify-end' : 'justify-start'} my-2`}>
      <div className={bubbleClass}>
        <div className="text-[10px] uppercase tracking-wider text-gray-500 mb-1 px-3 py-1">
          {senderLabel}
        </div>
        <p className="px-4 py-2 text-sm whitespace-pre-wrap break-words leading-relaxed">
          {message.text_masked}
        </p>
        <span className="text-[10px] text-gray-400 block text-right px-4 pb-1">
          {time}
        </span>
      </div>
    </div>
  )
}
