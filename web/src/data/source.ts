import type {
  AlertDetail,
  AlertSummary,
  Drift,
  Neighborhood,
  RingDetail,
  RingSummary,
  Stats,
} from '../api/schema'

export type StreamEvent =
  | { kind: 'stats'; data: Stats }
  | { kind: 'alert'; data: AlertSummary }
  | { kind: 'ring'; data: RingSummary }

/** Everything a page reads. LiveSource talks to the API; ReplaySource plays a recording. */
export interface DataSource {
  readonly mode: 'live' | 'replay'
  subscribe(onEvent: (e: StreamEvent) => void): () => void
  statsHistory(): Promise<Stats[]>
  alerts(limit?: number): Promise<AlertSummary[]>
  alert(txnId: number): Promise<AlertDetail>
  rings(limit?: number): Promise<RingSummary[]>
  ring(ringId: number): Promise<RingDetail>
  neighborhood(account: string): Promise<Neighborhood>
  drift(): Promise<Drift>
}

export class NotFound extends Error {}

export function loneNode(account: string): Neighborhood {
  return {
    account,
    hops: 2,
    truncated: false,
    nodes: [{ id: account, last_score: null, alerts: 0, center: true }],
    edges: [],
  }
}
