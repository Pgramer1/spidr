import { Link } from 'react-router-dom'
import { Badge, Card, tableCls, Td, Th } from '../components/ui'
import { useStream } from '../data/useStream'
import { fmtHours, fmtScore, fmtStreamTime } from '../lib/format'

export function Rings() {
  const { rings } = useStream()
  return (
    <Card title="Ring alerts" right={<span className="text-xs text-slate-500">connected groups of suspicious transfers around alerts</span>}>
      {rings.length === 0 ? (
        <p className="text-sm text-slate-500">No ring alerts yet.</p>
      ) : (
        <table className={tableCls}>
          <thead>
            <tr>
              <Th>Ring</Th>
              <Th>Pattern guess</Th>
              <Th right>Accounts</Th>
              <Th right>Transfers</Th>
              <Th right>Alerts</Th>
              <Th right>Score</Th>
              <Th>First transfer</Th>
              <Th right>Time to detection</Th>
            </tr>
          </thead>
          <tbody data-testid="ring-list">
            {rings.map((r) => (
              <tr key={r.ring_id} className="hover:bg-slate-50">
                <Td>
                  <Link className="text-blue-700 hover:underline" to={`/rings/${r.ring_id}`}>
                    #{r.ring_id}
                  </Link>
                </Td>
                <Td>
                  <Badge>{r.pattern_guess}</Badge>
                </Td>
                <Td right>{r.n_accounts}</Td>
                <Td right>{r.n_transfers}</Td>
                <Td right>{r.n_alerts}</Td>
                <Td right>{fmtScore(r.ring_score)}</Td>
                <Td>{fmtStreamTime(r.first_seen)}</Td>
                <Td right>{fmtHours(r.ttd_h)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="mt-3 text-xs text-slate-500">
        Pattern guesses come from simple structural rules (cycles, hubs, layers), not a trained classifier. Time to
        detection runs from the ring's first transfer to its first ring alert, in stream time.
      </p>
    </Card>
  )
}
