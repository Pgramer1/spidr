import type {
  AlertDetail,
  AlertSummary,
  Drift,
  Neighborhood,
  RingDetail,
  RingSummary,
  Stats,
} from '../api/schema'
import { type DataSource, loneNode, NotFound, type StreamEvent } from './source'

/** A recorded live session (bench/record_demo.py): one stats tick per second. */
export interface DemoSession {
  recorded_at: string
  ticks: Stats[]
  events: ({ tick: number } & (
    | { kind: 'alert'; data: AlertSummary }
    | { kind: 'ring'; data: RingSummary }
  ))[]
  alerts: Record<string, AlertDetail>
  rings: Record<string, RingDetail>
  neighborhoods: Record<string, Neighborhood>
  drift: Drift
}

/** Plays a DemoSession on a timer, looping, as if it were the live stream. */
export class ReplaySource implements DataSource {
  readonly mode = 'replay' as const
  private readonly session: Promise<DemoSession>
  private readonly intervalMs: number
  private readonly listeners = new Set<(e: StreamEvent) => void>()
  private timer: ReturnType<typeof setInterval> | null = null
  private played = 0 // ticks played so far, across loops

  constructor(load: () => Promise<DemoSession>, intervalMs = 1000) {
    this.session = load()
    this.intervalMs = intervalMs
  }

  subscribe(onEvent: (e: StreamEvent) => void): () => void {
    this.listeners.add(onEvent)
    this.timer ??= setInterval(() => void this.step(), this.intervalMs)
    return () => {
      this.listeners.delete(onEvent)
      if (this.listeners.size === 0 && this.timer !== null) {
        clearInterval(this.timer)
        this.timer = null
      }
    }
  }

  /** Emit the events recorded during the next tick, then the tick's stats. */
  async step(): Promise<void> {
    const s = await this.session
    const i = this.played % s.ticks.length
    const emit = (e: StreamEvent) => this.listeners.forEach((fn) => fn(e))
    for (const e of s.events) {
      if (e.tick === i) emit(e.kind === 'alert' ? { kind: 'alert', data: e.data } : { kind: 'ring', data: e.data })
    }
    emit({ kind: 'stats', data: { ...s.ticks[i], t: Date.now() / 1000 } })
    this.played += 1
  }

  /** Events already played, newest first (everything once the recording has looped). */
  private async playedEvents<K extends 'alert' | 'ring'>(kind: K) {
    const s = await this.session
    const pos = this.played % s.ticks.length
    const looped = this.played >= s.ticks.length
    const ev = s.events.filter((e) => e.kind === kind)
    const recent = ev.filter((e) => e.tick < pos)
    const older = looped ? ev.filter((e) => e.tick >= pos) : []
    return [...older, ...recent].reverse() as Extract<DemoSession['events'][number], { kind: K }>[]
  }

  async statsHistory(): Promise<Stats[]> {
    return []
  }

  async alerts(limit = 100): Promise<AlertSummary[]> {
    return (await this.playedEvents('alert')).slice(0, limit).map((e) => e.data)
  }

  async alert(txnId: number): Promise<AlertDetail> {
    const a = (await this.session).alerts[String(txnId)]
    if (!a) throw new NotFound(`alert ${txnId}`)
    return a
  }

  async rings(limit = 100): Promise<RingSummary[]> {
    const seen = new Set<number>()
    const out: RingSummary[] = []
    for (const e of await this.playedEvents('ring')) {
      if (!seen.has(e.data.ring_id)) out.push(e.data) // newest version of each ring
      seen.add(e.data.ring_id)
    }
    return out.slice(0, limit)
  }

  async ring(ringId: number): Promise<RingDetail> {
    const r = (await this.session).rings[String(ringId)]
    if (!r) throw new NotFound(`ring ${ringId}`)
    return r
  }

  async neighborhood(account: string): Promise<Neighborhood> {
    return (await this.session).neighborhoods[account] ?? loneNode(account)
  }

  async drift(): Promise<Drift> {
    return (await this.session).drift
  }
}

export async function fetchDemo(base: string): Promise<DemoSession> {
  const r = await fetch(`${base}demo/session.json`)
  if (!r.ok) throw new Error(`demo recording missing (${r.status})`)
  return (await r.json()) as DemoSession
}
