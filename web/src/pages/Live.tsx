import { Link } from 'react-router-dom'
import { Card, Stat, tableCls, Td, Th } from '../components/ui'
import { TimeChart } from '../components/TimeChart'
import { useStream } from '../data/useStream'
import { fmtInt, fmtMs, fmtRate, fmtScore, fmtStreamTime, fmtUsd } from '../lib/format'

export function Live() {
  const { stats, alerts } = useStream()
  const last = stats.at(-1)
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Stat label="Throughput" value={fmtRate(last?.throughput)} />
        <Stat label="Latency p50" value={fmtMs(last?.p50_ms)} hint="produce → scored, per tick" />
        <Stat label="p95" value={fmtMs(last?.p95_ms)} />
        <Stat label="p99" value={fmtMs(last?.p99_ms)} />
        <Stat label="Alerts" value={fmtInt(last?.alerts)} hint={`${fmtRate(last?.alert_rate)} now`} />
        <Stat label="Stream time" value={<span className="text-base">{fmtStreamTime(last?.stream_ts)}</span>} />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Throughput (transfers/s)">
          <TimeChart data={stats} unit="" series={[{ key: 'throughput', name: 'scored/s', color: '#2563eb' }]} />
        </Card>
        <Card title="Latency, produce → scored">
          <TimeChart
            data={stats}
            unit=" ms"
            series={[
              { key: 'p50_ms', name: 'p50', color: '#16a34a' },
              { key: 'p95_ms', name: 'p95', color: '#d97706' },
              { key: 'p99_ms', name: 'p99', color: '#dc2626' },
            ]}
          />
        </Card>
        <Card title="Alert rate (alerts/s)">
          <TimeChart data={stats} unit="" series={[{ key: 'alert_rate', name: 'alerts/s', color: '#dc2626' }]} />
        </Card>
      </div>
      <Card title="Alert feed" right={<span className="text-xs text-slate-500">newest first · click for detail</span>}>
        {alerts.length === 0 ? (
          <p className="text-sm text-slate-500">No alerts yet.</p>
        ) : (
          <div className="max-h-[28rem] overflow-y-auto">
            <table className={tableCls}>
              <thead>
                <tr>
                  <Th>Stream time</Th>
                  <Th>From → to</Th>
                  <Th right>Amount</Th>
                  <Th>Format</Th>
                  <Th right>Score</Th>
                </tr>
              </thead>
              <tbody data-testid="alert-feed">
                {alerts.map((a) => (
                  <tr key={a.txn_id} className="hover:bg-slate-50">
                    <Td>{fmtStreamTime(a.ts)}</Td>
                    <Td mono>
                      <Link className="text-blue-700 hover:underline" to={`/alerts/${a.txn_id}`}>
                        {a.src} → {a.dst}
                      </Link>
                    </Td>
                    <Td right>{fmtUsd(a.amount_usd)}</Td>
                    <Td>{a.format}</Td>
                    <Td right>{fmtScore(a.score)}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  )
}
