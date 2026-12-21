import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Stats } from '../api/schema'

export interface Series {
  key: keyof Stats
  name: string
  color: string
}

/** Stats ticks over wall-clock time (last few minutes). */
export function TimeChart({ data, series, unit, height = 180 }: { data: Stats[]; series: Series[]; unit: string; height?: number }) {
  const rows = data.map((s) => ({ ...s, x: s.t * 1000 }))
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={rows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="#f1f5f9" />
        <XAxis
          dataKey="x"
          type="number"
          domain={['dataMin', 'dataMax']}
          tickFormatter={(v: number) => new Date(v).toLocaleTimeString([], { minute: '2-digit', second: '2-digit' })}
          fontSize={10}
          stroke="#94a3b8"
        />
        <YAxis fontSize={10} stroke="#94a3b8" width={44} unit={unit} />
        <Tooltip
          labelFormatter={(v) => new Date(Number(v)).toLocaleTimeString()}
          formatter={(v) => (typeof v === 'number' ? `${v.toFixed(1)}${unit}` : String(v))}
        />
        {series.length > 1 && <Legend wrapperStyle={{ fontSize: 11 }} />}
        {series.map((s) => (
          <Line key={s.key} dataKey={s.key} name={s.name} stroke={s.color} dot={false} isAnimationActive={false} strokeWidth={1.5} connectNulls />
        ))}
      </LineChart>
    </ResponsiveContainer>
  )
}
