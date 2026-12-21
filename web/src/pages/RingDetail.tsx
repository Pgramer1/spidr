import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import type { RingDetail as Ring } from '../api/schema'
import { Graph, type GEdge, type GNode } from '../components/Graph'
import { scoreColor } from '../lib/metrics'
import { Badge, Card, Failed, Loading, Stat } from '../components/ui'
import { useStream } from '../data/useStream'
import { fmtHours, fmtPct, fmtScore, fmtStreamTime, fmtUsd } from '../lib/format'

export function RingDetail() {
  const id = Number(useParams().ringId)
  const { source } = useStream()
  const q = useQuery({ queryKey: ['ring', id], queryFn: () => source.ring(id) })
  const navigate = useNavigate()
  const g = useMemo(() => (q.data ? toGraph(q.data) : null), [q.data])
  if (q.isPending) return <Loading what="ring" />
  if (q.isError) return <Failed error={q.error} />
  const r = q.data
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline gap-3">
        <h1 className="text-lg font-semibold">Ring #{r.ring_id}</h1>
        <Badge>{r.pattern_guess}</Badge>
        {r.merged_from.length > 0 && <span className="text-sm text-slate-500">merged from #{r.merged_from.join(', #')}</span>}
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Accounts" value={r.n_accounts} />
        <Stat label="Transfers" value={r.n_transfers} />
        <Stat label="Alerts" value={r.n_alerts} />
        <Stat label="Ring score" value={fmtScore(r.ring_score)} hint="mean of the top-3 transfer scores" />
        <Stat label="Time to detection" value={fmtHours(r.ttd_h)} />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card title="Ring graph · edge colour and width = transfer score">
            {g && <Graph nodes={g.nodes} edges={g.edges} height={460} onNode={(a) => navigate(`/accounts/${encodeURIComponent(a)}`)} />}
            <p className="mt-2 text-xs text-slate-500">
              {r.edges.length} of {r.n_transfers} transfers are still in the window. Hubs are outlined.
            </p>
          </Card>
        </div>
        <Card title="Structure">
          <Structure r={r} />
        </Card>
      </div>
    </div>
  )
}

function Structure({ r }: { r: Ring }) {
  const total = r.edges.reduce((s, e) => s + e.amount_usd, 0)
  return (
    <dl className="space-y-3 text-sm">
      <div>
        <dt className="text-xs text-slate-500">Active</dt>
        <dd>
          {fmtStreamTime(r.first_seen)} → {fmtStreamTime(r.detected_ts)}
        </dd>
      </div>
      <div>
        <dt className="text-xs text-slate-500">Volume in window</dt>
        <dd>{fmtUsd(total)}</dd>
      </div>
      <div>
        <dt className="text-xs text-slate-500">Cycles (≤ 6 hops)</dt>
        <dd>{r.cycles.length ? r.cycles.map((c) => c.join(' → ')).join('; ') : 'none'}</dd>
      </div>
      <div>
        <dt className="text-xs text-slate-500">Fan-out hubs / fan-in hubs</dt>
        <dd className="font-mono text-xs">
          {r.fan_out_hubs.join(', ') || '—'} / {r.fan_in_hubs.join(', ') || '—'}
        </dd>
      </div>
      {r.truth_laundering_share != null && (
        <div>
          <dt className="text-xs text-slate-500">Ground truth (demo stream)</dt>
          <dd>
            {fmtPct(r.truth_laundering_share)} of transfers are laundering
            {Object.keys(r.truth_attempts).length > 0 && `; ${Object.keys(r.truth_attempts).length} laundering attempt(s)`}
          </dd>
        </div>
      )}
    </dl>
  )
}

function toGraph(r: Ring): { nodes: GNode[]; edges: GEdge[] } {
  const hubs = new Set([...r.fan_in_hubs, ...r.fan_out_hubs])
  const nodes = r.accounts.map((a) => ({ id: a, label: a, color: hubs.has(a) ? '#f59e0b' : '#64748b', border: hubs.has(a) ? '#78350f' : '#fff', size: hubs.has(a) ? 24 : 16 }))
  const known = new Set(r.accounts)
  const edges = r.edges
    .filter((e) => known.has(e.src) && known.has(e.dst))
    .map((e) => ({ id: String(e.txn_id), source: e.src, target: e.dst, color: scoreColor(e.score), width: 1 + 4 * e.score, label: fmtUsd(e.amount_usd) }))
  return { nodes, edges }
}
