import { fmtPct } from './format'

export interface Agg {
  mean: number
  std: number
}

export function fmtAgg(a: Agg | null, pct = false): string {
  if (!a) return '—'
  if (pct) return `${fmtPct(a.mean)} ± ${fmtPct(a.std)}`
  return a.std > 0 ? `${a.mean.toFixed(3)} ± ${a.std.toFixed(3)}` : a.mean.toFixed(3)
}

export const PSI_WARN = 0.1
export const PSI_DRIFT = 0.25

export function psiTone(psi: number, warnAt = PSI_WARN, driftAt = PSI_DRIFT): 'green' | 'amber' | 'red' {
  return psi >= driftAt ? 'red' : psi >= warnAt ? 'amber' : 'green'
}

/** Score -> colour on a grey..red ramp, for edges and nodes. */
export function scoreColor(score: number | null | undefined): string {
  if (score == null) return '#cbd5e1'
  const t = Math.max(0, Math.min(1, score))
  const mix = (a: number, b: number) => Math.round(a + (b - a) * t)
  return `rgb(${mix(203, 220)}, ${mix(213, 38)}, ${mix(225, 38)})`
}

/** Keep the first occurrence of each key (inputs are newest first). */
export function mergeBy<T>(items: T[], key: (x: T) => number): T[] {
  const seen = new Set<number>()
  return items.filter((x) => {
    const k = key(x)
    if (seen.has(k)) return false
    seen.add(k)
    return true
  })
}
