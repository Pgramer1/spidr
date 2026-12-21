import { lazy, Suspense, useEffect, useState } from 'react'
import { NavLink, Route, Routes } from 'react-router-dom'
import { useStream } from './data/useStream'
import { Live } from './pages/Live'
import { Rings } from './pages/Rings'

// graph (cytoscape) and chart-heavy pages load on first visit
const Account = lazy(() => import('./pages/Account').then((m) => ({ default: m.Account })))
const AlertDetail = lazy(() => import('./pages/AlertDetail').then((m) => ({ default: m.AlertDetail })))
const RingDetail = lazy(() => import('./pages/RingDetail').then((m) => ({ default: m.RingDetail })))
const Monitoring = lazy(() => import('./pages/Monitoring').then((m) => ({ default: m.Monitoring })))
const Results = lazy(() => import('./pages/Results').then((m) => ({ default: m.Results })))

const NAV = [
  ['/', 'Live'],
  ['/rings', 'Rings'],
  ['/monitoring', 'Monitoring'],
  ['/results', 'Results'],
] as const

export default function App() {
  const { source, lastEventAt } = useStream()
  const [now, setNow] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  const fresh = lastEventAt !== null && now - lastEventAt < 5000
  return (
    <div className="min-h-screen">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl items-center gap-6 px-4 py-3">
          <span className="font-semibold tracking-tight">SPIDR</span>
          <nav className="flex gap-1 text-sm">
            {NAV.map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                end={to === '/'}
                className={({ isActive }) => `rounded px-3 py-1.5 ${isActive ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'}`}
              >
                {label}
              </NavLink>
            ))}
          </nav>
          <span className="ml-auto flex items-center gap-2 text-xs text-slate-500" data-testid="mode">
            <span className={`h-2 w-2 rounded-full ${fresh ? 'bg-green-500' : 'bg-slate-300'}`} />
            {source.mode === 'replay' ? 'replay of a recorded session' : 'live'}
          </span>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-5">
        <Suspense fallback={<p className="text-sm text-slate-500">Loading…</p>}>
        <Routes>
          <Route path="/" element={<Live />} />
          <Route path="/alerts/:txnId" element={<AlertDetail />} />
          <Route path="/accounts/:account" element={<Account />} />
          <Route path="/rings" element={<Rings />} />
          <Route path="/rings/:ringId" element={<RingDetail />} />
          <Route path="/monitoring" element={<Monitoring />} />
          <Route path="/results" element={<Results />} />
          <Route path="*" element={<p className="text-sm text-slate-500">Not found.</p>} />
        </Routes>
        </Suspense>
      </main>
    </div>
  )
}
