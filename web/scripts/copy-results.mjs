// Copy the offline results the Results page reads into public/results/ (dev and build).
import { copyFileSync, existsSync, mkdirSync } from 'node:fs'

const files = ['summary.json']
mkdirSync('public/results', { recursive: true })
for (const f of files) {
  const src = `../results/${f}`
  if (existsSync(src)) copyFileSync(src, `public/results/${f}`)
  else console.warn(`copy-results: ${src} not found`)
}
