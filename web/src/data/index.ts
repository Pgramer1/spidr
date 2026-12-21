import { LiveSource } from './live'
import { fetchDemo, ReplaySource } from './replay'
import type { DataSource } from './source'

export function makeSource(): DataSource {
  return import.meta.env.VITE_DATA_SOURCE === 'replay'
    ? new ReplaySource(() => fetchDemo(import.meta.env.BASE_URL))
    : new LiveSource()
}
