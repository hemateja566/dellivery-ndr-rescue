import { createBrowserRouter, RouterProvider, Navigate } from 'react-router-dom'
import { OpsDashboard } from '@/pages/OpsDashboard'
import { ShipmentDetail } from '@/pages/ShipmentDetail'
import { ChatSimulatorPage } from '@/pages/ChatSimulatorPage'

/**
 * App router.
 * Routes:
 *   /             -> Ops dashboard (default)
 *   /shipments/:awb -> Shipment detail with conversation + timeline
 *   /chat-simulator -> WhatsApp-style customer chat simulator
 */
export const router = createBrowserRouter([
  {
    path: '/',
    element: <OpsDashboard />,
  },
  {
    path: '/shipments/:awb',
    element: <ShipmentDetail />,
  },
  {
    path: '/chat-simulator',
    element: <ChatSimulatorPage />,
  },
  {
    path: '*',
    element: <Navigate to="/" replace />,
  },
])

export default function App() {
  return (
    <div className="min-h-screen bg-white">
      <RouterProvider router={router} />
    </div>
  )
}
