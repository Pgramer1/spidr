import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import type { Neighborhood } from '../api/schema'
import { useStream } from '../data/useStream'
import { Graph, type GEdge, type GNode } from './Graph'
import { scoreColor } from '../lib/metrics'
import { Failed, Loading } from './ui'

/** 2-hop neighbourhood of an account in the current window; flagged edges in red. */
export function NeighborhoodGraph({ account, highlight }: { account: string; highlight?: [string, string] }) {
  const { source } = useStream()
  const q = useQuery({ queryKey: ['nb', account], queryFn: () => source.neighborhood(account) })
  const navigate = useNavigate()
  const g = useMemo(() => (q.data ? toGraph(q.data, highlight) : null), [q.data, highlight])
  if (q.isPending) return <Loading what="neighbourhood" />
  if (q.isError) return <Failed error={q.error} />
  if (!g) return null
  return (
    <div>
      <Graph nodes={g.nodes} edges={g.edges} onNode={(id) => navigate(`/accounts/${encodeURIComponent(id)}`)} />
      <p className="mt-2 text-xs text-slate-500">
        {q.data.nodes.length} accounts, {q.data.edges.length} counterparty links in the window. Red edges carry a recent
        alert; node colour is the account's last outgoing score.
        {q.data.truncated && ' Busy accounts show their 12 largest counterparties only.'}
      </p>
    </div>
  )
}

function toGraph(nb: Neighborhood, highlight?: [string, string]): { nodes: GNode[]; edges: GEdge[] } {
  const nodes = nb.nodes.map((n) => ({
    id: n.id,
    label: n.center ? n.id : '',
    color: scoreColor(n.last_score),
    size: n.center ? 26 : 14 + Math.min(10, 3 * n.alerts),
    border: n.center ? '#1e293b' : '#fff',
  }))
  const edges = nb.edges.map((e) => {
    const hot = highlight && e.src === highlight[0] && e.dst === highlight[1]
    return {
      id: `${e.src}>${e.dst}`,
      source: e.src,
      target: e.dst,
      color: hot ? '#7f1d1d' : e.flagged ? '#dc2626' : '#cbd5e1',
      width: hot ? 4 : Math.min(5, 1 + Math.log2(e.count)),
      label: e.count > 1 ? String(e.count) : '',
    }
  })
  return { nodes, edges }
}
