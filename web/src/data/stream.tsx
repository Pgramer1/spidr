import { type ReactNode, useEffect, useState } from 'react'
import type { AlertSummary, RingSummary, Stats } from '../api/schema'
import { mergeBy } from '../lib/metrics'
import { StreamCtx } from './context'
import type { DataSource } from './source'

const STATS_KEPT = 300
const FEED_KEPT = 200

/** One subscription for the whole app: stats history, alert feed and ring feed. */
export function StreamProvider({ source, children }: { source: DataSource; children: ReactNode }) {
  const [stats, setStats] = useState<Stats[]>([])
  const [alerts, setAlerts] = useState<AlertSummary[]>([])
  const [rings, setRings] = useState<RingSummary[]>([])
  const [lastEventAt, setLastEventAt] = useState<number | null>(null)

  useEffect(() => {
    let live = true
    void Promise.all([source.statsHistory(), source.alerts(FEED_KEPT), source.rings()])
      .then(([h, a, r]) => {
        if (!live) return
        setStats((cur) => [...h, ...cur].slice(-STATS_KEPT))
        setAlerts((cur) => mergeBy([...cur, ...a], (x) => x.txn_id).slice(0, FEED_KEPT))
        setRings((cur) => mergeBy([...cur, ...r], (x) => x.ring_id))
      })
      .catch(() => undefined) // the stream still fills in
    const stop = source.subscribe((e) => {
      setLastEventAt(Date.now())
      if (e.kind === 'stats') setStats((cur) => [...cur, e.data].slice(-STATS_KEPT))
      else if (e.kind === 'alert') setAlerts((cur) => [e.data, ...cur].slice(0, FEED_KEPT))
      else setRings((cur) => mergeBy([e.data, ...cur], (x) => x.ring_id))
    })
    return () => {
      live = false
      stop()
    }
  }, [source])

  return <StreamCtx.Provider value={{ source, stats, alerts, rings, lastEventAt }}>{children}</StreamCtx.Provider>
}
