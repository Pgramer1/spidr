import type {
  AlertDetail,
  AlertSummary,
  Drift,
  Neighborhood,
  RingDetail,
  RingSummary,
  Stats,
} from '../api/schema'
import { type DataSource, NotFound, type StreamEvent } from './source'

export class LiveSource implements DataSource {
  readonly mode = 'live' as const
  private readonly base: string

  constructor(base = '') {
    this.base = base
  }

  private async get<T>(path: string): Promise<T> {
    const r = await fetch(this.base + path)
    if (r.status === 404) throw new NotFound(path)
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}: ${path}`)
    return (await r.json()) as T
  }

  subscribe(onEvent: (e: StreamEvent) => void): () => void {
    const es = new EventSource(`${this.base}/api/stream`)
    const on = (kind: StreamEvent['kind']) => (m: MessageEvent<string>) =>
      onEvent({ kind, data: JSON.parse(m.data) } as StreamEvent)
    es.addEventListener('stats', on('stats'))
    es.addEventListener('alert', on('alert'))
    es.addEventListener('ring', on('ring'))
    return () => es.close()
  }

  statsHistory = () => this.get<Stats[]>('/api/stats/history?limit=300')
  alerts = (limit = 100) => this.get<AlertSummary[]>(`/api/alerts?limit=${limit}`)
  alert = (txnId: number) => this.get<AlertDetail>(`/api/alerts/${txnId}`)
  rings = (limit = 100) => this.get<RingSummary[]>(`/api/rings?limit=${limit}`)
  ring = (ringId: number) => this.get<RingDetail>(`/api/rings/${ringId}`)
  neighborhood = (account: string) =>
    this.get<Neighborhood>(`/api/accounts/${encodeURIComponent(account)}/neighborhood?hops=2`)
  drift = () => this.get<Drift>('/api/drift')
}
