import { fmtFeature, fmtHours, fmtMs, fmtPct, fmtRate, fmtStreamTime, fmtUsd } from './format'
import { fmtAgg, psiTone } from './metrics'

describe('formatting', () => {
  it('formats latency, rates and money', () => {
    expect(fmtMs(null)).toBe('—')
    expect(fmtMs(4.26)).toBe('4.3 ms')
    expect(fmtMs(62.4)).toBe('62 ms')
    expect(fmtRate(2999.6)).toBe('3,000/s')
    expect(fmtRate(0.25)).toBe('0.3/s')
    expect(fmtUsd(1_234_567)).toBe('$1.23M')
    expect(fmtUsd(9_870)).toBe('$9.9k')
    expect(fmtUsd(12.5)).toBe('$12.50')
    expect(fmtPct(0.0151)).toBe('1.5%')
  })

  it('shows stream time on the dataset clock (no local-time shift)', () => {
    expect(fmtStreamTime(Date.UTC(2022, 8, 10, 14, 5) / 1000)).toBe('2022-09-10 14:05')
  })

  it('formats durations and feature names', () => {
    expect(fmtHours(0.5)).toBe('30 min')
    expect(fmtHours(26.04)).toBe('26.0 h')
    expect(fmtFeature('fmt_ACH')).toBe('format = ACH')
    expect(fmtFeature('out_deg_24h')).toBe('out deg 24h')
  })

  it('formats seed aggregates and PSI bands', () => {
    expect(fmtAgg({ mean: 0.4981, std: 0.0123 })).toBe('0.498 ± 0.012')
    expect(fmtAgg({ mean: 0.5, std: 0 })).toBe('0.500')
    expect(fmtAgg(null)).toBe('—')
    expect([0.05, 0.1, 0.3].map((value) => psiTone(value))).toEqual(['green', 'amber', 'red'])
  })
})
