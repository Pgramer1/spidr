import { useQuery } from '@tanstack/react-query'
import { Bar, BarChart, CartesianGrid, ErrorBar, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Card, Failed, Loading, tableCls, Td, Th } from '../components/ui'
import { type Agg, fmtAgg } from '../lib/metrics'

/** One row of results/summary.json (written by spidr.eval.report): mean ± std over seeds. */
export interface SummaryRow {
  dataset: string
  variant: string | null
  experiment: string
  label: string
  n_seeds: number
  [metric: string]: unknown
}

const METRICS: { key: string; label: string; hint: string; pct?: boolean }[] = [
  { key: 'test_pr_auc', label: 'PR-AUC', hint: 'area under the precision-recall curve on test' },
  { key: 'test_roc_recall@fpr0.01', label: 'R@1% FPR', hint: 'recall at exactly 1% test FPR (ranking quality)' },
  { key: 'test_roc_recall@fpr0.001', label: 'R@0.1% FPR', hint: 'recall at exactly 0.1% test FPR' },
  { key: 'test_recall@fpr0.01', label: 'R, val 1% thr', hint: 'recall at the threshold fit on validation for 1% FPR (deployable)' },
  { key: 'test_realised_fpr@0.01', label: 'its test FPR', hint: 'the test FPR that threshold actually gives', pct: true },
  { key: 'test_f1', label: 'F1', hint: 'at the F1-optimal validation threshold' },
]

function agg(r: SummaryRow, key: string): Agg | null {
  const v = r[key] as Agg | undefined
  return v && typeof v.mean === 'number' ? v : null
}

async function fetchSummary(): Promise<SummaryRow[]> {
  const r = await fetch(`${import.meta.env.BASE_URL}results/summary.json`)
  if (!r.ok) throw new Error(`results/summary.json missing (${r.status})`)
  return (await r.json()) as SummaryRow[]
}

export function Results() {
  const q = useQuery({ queryKey: ['summary'], queryFn: fetchSummary, staleTime: Infinity })
  if (q.isPending) return <Loading what="results" />
  if (q.isError) return <Failed error={q.error} />
  const groups = new Map<string, SummaryRow[]>()
  for (const r of q.data) {
    const g = r.variant ? `IBM AML ${r.variant}` : 'Elliptic'
    groups.set(g, [...(groups.get(g) ?? []), r])
  }
  const main = groups.get('IBM AML HI-Small') ?? []
  return (
    <div className="space-y-4">
      <p className="text-sm text-slate-600">
        Offline benchmark, out-of-time test split, mean ± std over seeds. Thresholds are fit on validation only. These
        numbers come from <code>results/summary.json</code>, regenerated with the README table.
      </p>
      {main.length > 0 && (
        <Card title="IBM AML HI-Small · test PR-AUC by model">
          <ResponsiveContainer width="100%" height={Math.max(200, 26 * main.length)}>
            <BarChart
              data={main.map((r) => ({ name: r.label, mean: agg(r, 'test_pr_auc')?.mean ?? 0, std: agg(r, 'test_pr_auc')?.std ?? 0 }))}
              layout="vertical"
              margin={{ left: 16, right: 24 }}
            >
              <CartesianGrid stroke="#f1f5f9" />
              <XAxis type="number" domain={[0, 'auto']} fontSize={10} stroke="#94a3b8" />
              <YAxis type="category" dataKey="name" width={260} fontSize={11} stroke="#475569" />
              <Tooltip formatter={(v) => Number(v).toFixed(3)} />
              <Bar dataKey="mean" fill="#2563eb" isAnimationActive={false}>
                <ErrorBar dataKey="std" width={4} stroke="#1e293b" direction="x" />
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </Card>
      )}
      {[...groups].map(([name, rows]) => {
        const cols = METRICS.filter((m) => rows.some((r) => agg(r, m.key)))
        return (
          <Card key={name} title={name}>
            <div className="overflow-x-auto">
              <table className={tableCls}>
                <thead>
                  <tr>
                    <Th>Model</Th>
                    <Th right>Seeds</Th>
                    {cols.map((m) => (
                      <th key={m.key} className="px-2 py-1.5 text-right font-medium" title={m.hint}>
                        {m.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={`${r.experiment}/${r.label}`}>
                      <Td>{r.label}</Td>
                      <Td right>{r.n_seeds}</Td>
                      {cols.map((m) => (
                        <Td key={m.key} right>
                          {fmtAgg(agg(r, m.key), m.pct)}
                        </Td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        )
      })}
    </div>
  )
}
