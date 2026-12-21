import { createContext } from 'react'
import type { AlertSummary, RingSummary, Stats } from '../api/schema'
import type { DataSource } from './source'

export interface StreamState {
  source: DataSource
  stats: Stats[]
  alerts: AlertSummary[]
  rings: RingSummary[]
  lastEventAt: number | null
}

export const StreamCtx = createContext<StreamState | null>(null)
