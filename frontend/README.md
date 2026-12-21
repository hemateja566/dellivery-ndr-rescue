# Dellivery NDR Rescue — Frontend

React + Vite + TypeScript + Tailwind operations console and WhatsApp-style
customer chat simulator.

## Stack
React 18 · Vite · TypeScript · Tailwind CSS · React Router · Recharts

## Directory layout
```
frontend/
├── index.html
├── vite.config.ts          # proxies /api to http://localhost:8000
├── tailwind.config.js
├── tsconfig.json
├── package.json
├── src/
│   ├── main.tsx            # React entry + router provider
│   ├── App.tsx             # routes (/, /shipments/:awb, /chat-simulator)
│   ├── index.css           # Tailwind directives
│   ├── api/client.ts       # fetch client — exact backend contract
│   ├── hooks/useApi.ts     # React hooks (shipments, metrics, conversation, timeline, eval)
│   ├── components/
│   │   ├── KPIRow.tsx
│   │   ├── ShipmentList.tsx
│   │   ├── ChatBubble.tsx
│   │   ├── ConversationPanel.tsx
│   │   └── TimelinePanel.tsx
│   └── pages/
│       ├── OpsDashboard.tsx
│       ├── ShipmentDetail.tsx
│       └── ChatSimulatorPage.tsx
```

## Local development
```bash
cd frontend
npm install
npm run dev          # http://localhost:5173
```
The Vite dev server proxies `/api` requests to `http://localhost:8000`, so the
FastAPI backend must be running (`uvicorn app.main:app --reload`).

## Production build
```bash
npm run build        # tsc + vite build → dist/
npm run preview      # serve dist locally
```

## Notes
- All PII is masked by the backend before reaching the frontend, so the UI
  never handles raw customer phone numbers, emails, or addresses.
- The chat simulator calls the same `/api/conversations` endpoints as the
  evaluation flow — there is no fake frontend-only conversation path.
- Set `VITE_API_BASE_URL` to point at your deployed backend for production.
