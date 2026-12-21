// Aliases over the generated OpenAPI types (types.ts is generated: npm run gen:types).
import type { components } from './types'

type S = components['schemas']
export type Stats = S['Stats']
export type AlertSummary = S['AlertSummary']
export type AlertDetail = S['AlertDetail']
export type Contribution = S['Contribution']
export type RingSummary = S['RingSummary']
export type RingDetail = S['RingDetail']
export type RingEdge = S['RingEdge']
export type Neighborhood = S['Neighborhood']
export type Drift = S['Drift']
export type DriftFeature = S['DriftFeature']
