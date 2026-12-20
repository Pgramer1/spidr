# 09 · Serving API and React analyst dashboard

**Status:** ⬜ not started · **Depends on:** 07, 08 (11 for the Monitoring page)

## Goal
Make the system visible and usable. The browser talks only to a FastAPI backend. A React dashboard lets an analyst watch the stream, investigate alerts and rings, and see system health. A static replay build runs as a public demo with no backend.

The dashboard comes second: the ML pipeline and its evaluation are the main selling point. Keep the UI clean and functional, and don't gold-plate it.

## Backend: `serve/api.py` (FastAPI)
A background task consumes the `scores`, `alerts` and `ring_alerts` topics into bounded in-memory ring buffers. Graph context and drift state come from Redis.

| Endpoint | Purpose |
|---|---|
| `GET /api/stream` | Server-Sent Events: a stats tick every 1 s (throughput, p50/p95/p99, alert rate), plus each new alert and ring alert. |
| `GET /api/alerts?limit=` · `GET /api/alerts/{txn_id}` | Alert list. Detail includes the score, top SHAP contributions and the transfer fields. |
| `GET /api/accounts/{id}/neighborhood?hops=2` | Subgraph around an account from the current window, for the graph view. |
| `GET /api/rings` · `GET /api/rings/{id}` · `GET /api/rings/{id}/explain` | Ring alerts, ring detail, and on-demand GNNExplainer edge importances. |
| `GET /api/stats` · `GET /api/drift` | Current system stats; PSI per monitored feature and score. |
| `POST /api/score` | Score one transfer (IBM AML schema) against the current graph **without changing it**. Returns score + contributions. |
| `GET /health` · `GET /metrics` | Liveness; Prometheus-format counters and histograms. |

Pydantic models define every payload. `scripts/export_types.py` writes the OpenAPI schema, and `openapi-typescript` generates `web/src/api/types.ts`, so the frontend and backend types can't drift apart.

## Frontend: `web/` (Vite + React + TypeScript)
- Libraries: Tailwind CSS, TanStack Query for fetching, Recharts for charts, Cytoscape.js (`react-cytoscapejs`) for network graphs, and React Router.
- Pages:
  1. **Live:** throughput, latency p50/p95/p99 and alert rate over time, and a streaming alert feed.
  2. **Alert detail:** score, a bar chart of the top contributing features, the transfer fields, and a 2-hop account neighborhood graph with flagged edges highlighted.
  3. **Rings:** a list of ring alerts (pattern guess, size, score, time-to-detection). Detail shows the ring graph with GNNExplainer-weighted edges.
  4. **Monitoring:** PSI per feature with warning and drift bands, the score distribution against the reference, and the alert rate.
  5. **Results:** the offline benchmark tables and plots (ladder, ablations, robustness, latency), read from the exported `results/*.json`.
- **Data-source layer** (`web/src/data/`): one interface with two implementations.
  - `LiveSource` reads from SSE and REST.
  - `ReplaySource` plays back a recorded session from `public/demo/*.json` on a timer.

  `VITE_DATA_SOURCE=live|replay` picks between them at build time. Every page works in both modes.
- `bench/record_demo.py` records a few minutes of a live run (stats ticks, alerts, rings, neighborhoods, explanations) into `web/public/demo/`.

## Deploy
- **Local, full stack:** `docker compose up`. The `web` service is a multi-stage build (node → nginx) and proxies `/api` and `/health` to `api`.
- **Public demo:** the replay build as a static site on GitHub Pages, deployed by a GitHub Action on push to `main`. No servers to keep alive.
- A 60–90 s screen recording: GIF in the README, MP4 linked.

## Acceptance criteria
- [ ] `POST /api/score` responds in < 20 ms p95 locally (single request, warm).
- [ ] With the full stack running, the Live page updates every second and alerts appear within 1 s of being published.
- [ ] Clicking an alert opens its detail with contributions and a neighborhood graph. Clicking a ring shows its explained graph.
- [ ] The replay build runs with no backend. The public link works from a logged-out browser.
- [ ] `npm run build`, `npm run lint` and `npm test` pass in CI.

## Tests
- API: FastAPI `TestClient` tests for each endpoint with fake topic and Redis data. `/api/score` is deterministic and leaves the graph unchanged.
- Web:
  - Vitest for `ReplaySource` and the formatting helpers.
  - A single Playwright smoke test against the replay build: the Live page renders, an alert appears, and its detail page opens with a graph.
