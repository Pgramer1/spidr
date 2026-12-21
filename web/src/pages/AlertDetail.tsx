import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { AlertDetail as Alert, Contribution } from '../api/schema'
import { NeighborhoodGraph } from '../components/Neighborhood'
import { Badge, Card, Failed, Loading } from '../components/ui'
import { useStream } from '../data/useStream'
import { fmtFeature, fmtMs, fmtScore, fmtStreamTime, fmtUsd } from '../lib/format'

export function AlertDetail() {
  const id = Number(useParams().txnId)
  const { source } = useStream()
  const q = useQuery({ queryKey: ['alert', id], queryFn: () => source.alert(id) })
  if (q.isPending) return <Loading what="alert" />
  if (q.isError) return <Failed error={q.error} />
  const a = q.data
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-baseline gap-3">
        <h1 className="text-lg font-semibold">Alert · transfer {a.txn_id}</h1>
        <Badge tone="red">score {fmtScore(a.score)}</Badge>
        <span className="text-sm text-slate-500">threshold {fmtScore(a.threshold)}</span>
        {a.is_laundering != null && (
          <Badge tone={a.is_laundering ? 'red' : 'green'}>
            ground truth: {a.is_laundering ? `laundering${a.pattern ? ` (${a.pattern})` : ''}` : 'legitimate'}
          </Badge>
        )}
      </div>
      <div className="grid gap-4 lg:grid-cols-5">
        <div className="lg:col-span-2">
          <Card title="Why it scored high (TreeSHAP, log-odds)">
            <Contributions items={a.top_features} />
          </Card>
        </div>
        <div className="lg:col-span-3">
          <Card title={`2-hop neighbourhood of ${a.src}`}>
            <NeighborhoodGraph account={a.src} highlight={[a.src, a.dst]} />
          </Card>
        </div>
      </div>
      <Card title="Transfer">
        <Fields a={a} />
      </Card>
    </div>
  )
}

function Contributions({ items }: { items: Contribution[] }) {
  const rows = items.map((c) => ({ ...c, name: fmtFeature(c.feature) }))
  return (
    <div data-testid="contributions">
      <ResponsiveContainer width="100%" height={36 * rows.length + 20}>
        <BarChart data={rows} layout="vertical" margin={{ left: 8, right: 16 }}>
          <XAxis type="number" fontSize={10} stroke="#94a3b8" />
          <YAxis type="category" dataKey="name" width={150} fontSize={11} stroke="#475569" />
          <Tooltip formatter={(v, _n, p) => [`${Number(v).toFixed(3)} (value ${(p.payload as Contribution).value.toPrecision(4)})`, 'contribution']} />
          <Bar dataKey="contribution" isAnimationActive={false}>
            {rows.map((r) => (
              <Cell key={r.feature} fill={r.contribution > 0 ? '#dc2626' : '#2563eb'} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <p className="text-xs text-slate-500">Red pushes towards laundering, blue away. Top 5 by magnitude.</p>
    </div>
  )
}

function Fields({ a }: { a: Alert }) {
  const rows: [string, ReactNode][] = [
    ['Stream time', fmtStreamTime(a.ts)],
    ['From', <Link key="f" className="font-mono text-blue-700 hover:underline" to={`/accounts/${encodeURIComponent(a.src)}`}>{a.src}</Link>],
    ['To', <Link key="t" className="font-mono text-blue-700 hover:underline" to={`/accounts/${encodeURIComponent(a.dst)}`}>{a.dst}</Link>],
    ['Amount (USD)', fmtUsd(a.amount_usd)],
    ['Format', a.format],
    ['Scored in', a.produced_at != null ? fmtMs(1000 * (a.scored_at - a.produced_at)) : '—'],
  ]
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm md:grid-cols-3">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt className="text-xs text-slate-500">{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  )
}
