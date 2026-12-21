import type { AlertDetail, RingDetail, Stats } from '../api/schema'
import { type DemoSession, ReplaySource } from './replay'
import type { StreamEvent } from './source'
import { mergeBy } from '../lib/metrics'

const tick = (i: number): Stats => ({
  t: 1000 + i,
  throughput: 100 + i,
  alert_rate: 0,
  p50_ms: 20,
  p95_ms: 30,
  p99_ms: 40,
  processed: 100 * (i + 1),
  alerts: i,
  rings: 0,
  stream_ts: 1_660_000_000 + 60 * i,
  graph_edges: 10,
})

const alert = (txn_id: number) => ({ txn_id, ts: 0, src: 'a', dst: 'b', amount_usd: 1, format: 'ACH', score: 0.9 })
const ring = (ring_id: number, n_alerts: number) => ({
  ring_id,
  pattern_guess: 'CYCLE',
  ring_score: 0.9,
  n_accounts: 3,
  n_transfers: 3,
  n_alerts,
  first_seen: 0,
  first_detected_ts: 3600,
  detected_ts: 3600,
  ttd_h: 1,
})

const session: DemoSession = {
  recorded_at: '2026-12-21T00:00:00Z',
  ticks: [0, 1, 2].map(tick),
  events: [
    { tick: 0, kind: 'alert', data: alert(11) },
    { tick: 1, kind: 'alert', data: alert(12) },
    { tick: 1, kind: 'ring', data: ring(5, 2) },
    { tick: 2, kind: 'ring', data: ring(5, 3) },
  ],
  alerts: { '11': { ...alert(11), threshold: 0.5, top_features: [], scored_at: 1, produced_at: null, is_laundering: 1, pattern: null } as AlertDetail },
  rings: { '5': { ...ring(5, 3) } as unknown as RingDetail },
  neighborhoods: {},
  drift: {
    available: false,
    window: null,
    features: [],
    updated: null,
    score_mean: null,
    alert_fraction: null,
    score_bins: [],
    warn_at: null,
    drift_at: null,
  },
}

describe('ReplaySource', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('plays each tick: its events first, then its stats, looping at the end', async () => {
    const src = new ReplaySource(async () => session, 1000)
    const seen: StreamEvent[] = []
    const stop = src.subscribe((e) => seen.push(e))
    await vi.advanceTimersByTimeAsync(4000)
    stop()
    expect(seen.map((e) => e.kind)).toEqual(['alert', 'stats', 'alert', 'ring', 'stats', 'ring', 'stats', 'alert', 'stats'])
    const stats = seen.filter((e) => e.kind === 'stats').map((e) => e.data.throughput)
    expect(stats).toEqual([100, 101, 102, 100])
  })

  it('lists only what has been played, newest first, one entry per ring', async () => {
    const src = new ReplaySource(async () => session, 1000)
    expect(await src.alerts()).toEqual([])
    await src.step()
    await src.step()
    expect((await src.alerts()).map((a) => a.txn_id)).toEqual([12, 11])
    expect((await src.rings()).map((r) => r.n_alerts)).toEqual([2])
    await src.step()
    expect((await src.rings()).map((r) => r.n_alerts)).toEqual([3])
  })

  it('stops the timer when the last subscriber leaves', async () => {
    const src = new ReplaySource(async () => session, 1000)
    const fn = vi.fn()
    const stop = src.subscribe(fn)
    await vi.advanceTimersByTimeAsync(1000)
    stop()
    await vi.advanceTimersByTimeAsync(5000)
    expect(fn).toHaveBeenCalledTimes(2) // alert + stats of tick 0
  })

  it('serves recorded details and a lone node for unrecorded neighbourhoods', async () => {
    const src = new ReplaySource(async () => session)
    expect((await src.alert(11)).is_laundering).toBe(1)
    await expect(src.alert(99)).rejects.toThrow('alert 99')
    expect((await src.neighborhood('x')).nodes).toEqual([{ id: 'x', last_score: null, alerts: 0, center: true }])
  })
})

describe('mergeBy', () => {
  it('keeps the first (newest) item per key', () => {
    expect(mergeBy([{ k: 1, v: 'new' }, { k: 2, v: 'b' }, { k: 1, v: 'old' }], (x) => x.k)).toEqual([
      { k: 1, v: 'new' },
      { k: 2, v: 'b' },
    ])
  })
})
