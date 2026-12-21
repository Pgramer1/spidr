const dash = '—'

export function fmtMs(v: number | null | undefined): string {
  if (v == null) return dash
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ms`
}

export function fmtRate(v: number | null | undefined): string {
  if (v == null) return dash
  return `${v < 10 ? v.toFixed(1) : Math.round(v).toLocaleString('en-US')}/s`
}

export function fmtUsd(v: number): string {
  if (Math.abs(v) >= 1e6) return `$${(v / 1e6).toFixed(2)}M`
  if (Math.abs(v) >= 1e3) return `$${(v / 1e3).toFixed(1)}k`
  return `$${v.toFixed(2)}`
}

export function fmtScore(v: number): string {
  return v.toFixed(3)
}

export function fmtPct(v: number | null | undefined, digits = 1): string {
  return v == null ? dash : `${(100 * v).toFixed(digits)}%`
}

export function fmtInt(v: number | null | undefined): string {
  return v == null ? dash : Math.round(v).toLocaleString('en-US')
}

/** Stream timestamps are epoch seconds of the dataset's (naive) clock; show them as-is. */
export function fmtStreamTime(ts: number | null | undefined): string {
  if (ts == null) return dash
  return new Date(ts * 1000).toISOString().slice(0, 16).replace('T', ' ')
}

export function fmtHours(h: number): string {
  if (h < 1) return `${Math.round(h * 60)} min`
  return `${h.toFixed(1)} h`
}

/** Feature names are snake_case from the feature engine: make them readable. */
export function fmtFeature(name: string): string {
  return name.replace(/^fmt_/, 'format = ').replace(/^cur_pay_/, 'pay currency = ').replace(/_/g, ' ')
}
