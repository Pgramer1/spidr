import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, Cell, Legend, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { TimeChart } from '../components/TimeChart'
import { Badge, Card, Failed, Loading } from '../components/ui'
import { useStream } from '../data/useStream'
import { PSI_DRIFT, PSI_WARN, psiTone } from '../lib/metrics'

export function Monitoring() {
  const { source, stats } = useStream()
  const q = useQuery({ queryKey: ['drift'], queryFn: () => source.drift(), refetchInterval: 10_000 })
  const warnAt = q.data?.warn_at ?? PSI_WARN
  const driftAt = q.data?.drift_at ?? PSI_DRIFT
  const scoreBins = (q.data?.score_bins ?? []).map((bin, index) => ({
    ...bin,
    index,
    label: bin.upper === null ? 'Upper tail' : `< ${bin.upper.toPrecision(2)}`,
  }))
  return (
    <div className="space-y-4">
      <Card title="Feature drift (PSI against the validation reference)">
        {q.isPending ? (
          <Loading what="drift" />
        ) : q.isError ? (
          <Failed error={q.error} />
        ) : !q.data.available ? (
          <p className="text-sm text-slate-500">The drift monitor isn't publishing yet.</p>
        ) : (
          <>
            <ResponsiveContainer width="100%" height={Math.max(160, 22 * q.data.features.length)}>
              <BarChart data={q.data.features} layout="vertical" margin={{ left: 16, right: 24 }}>
                <CartesianGrid stroke="#f1f5f9" />
                <XAxis type="number" fontSize={10} stroke="#94a3b8" />
                <YAxis type="category" dataKey="name" width={200} fontSize={11} stroke="#475569" />
                <Tooltip formatter={(v) => Number(v).toFixed(3)} />
                <ReferenceLine x={warnAt} stroke="#d97706" strokeDasharray="4 3" />
                <ReferenceLine x={driftAt} stroke="#dc2626" strokeDasharray="4 3" />
                <Bar dataKey="psi" isAnimationActive={false}>
                  {q.data.features.map((f) => (
                    <Cell key={f.name} fill={{ green: '#16a34a', amber: '#d97706', red: '#dc2626' }[psiTone(f.psi, warnAt, driftAt)]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
            <p className="mt-2 text-xs text-slate-500">
              Bands: <Badge tone="green">&lt; {warnAt} stable</Badge> <Badge tone="amber">warning</Badge>{' '}
              <Badge tone="red">≥ {driftAt} drift</Badge>
              {q.data.window != null && ` · last ${q.data.window.toLocaleString('en-US')} transfers`}
            </p>
          </>
        )}
      </Card>
      {scoreBins.length > 0 && (
        <Card title="Score distribution">
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={scoreBins}>
              <CartesianGrid stroke="#f1f5f9" />
              <XAxis dataKey="index" tickFormatter={(index) => scoreBins[index]?.label ?? ''} fontSize={10} />
              <YAxis tickFormatter={(share) => `${Math.round(share * 100)}%`} fontSize={10} />
              <Tooltip labelFormatter={(index) => scoreBins[Number(index)]?.label ?? ''}
                formatter={(share) => `${(Number(share) * 100).toFixed(1)}%`} />
              <Legend />
              <Bar dataKey="reference_share" name="Validation" fill="#64748b" isAnimationActive={false} />
              <Bar dataKey="window_share" name="Live window" fill="#0f766e" isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
      )}
      <Card title="Alert rate (alerts/s)">
        <TimeChart data={stats} unit="" series={[{ key: 'alert_rate', name: 'alerts/s', color: '#dc2626' }]} />
      </Card>
    </div>
  )
}
