"""FastAPI backend: REST + Server-Sent Events over the stream's topics.

    uv run --extra stream uvicorn spidr.serve.api:app --port 8000

Background threads consume ``scores`` (stats, account cache), ``alerts`` and
``ring_alerts`` into bounded buffers (``serve.state.Feed``), and ``txns`` into a read
replica of the window graph (``GraphReplica``, started from the processor's warm
snapshot) for neighbourhoods and ``POST /api/score``. A 1 s task turns the counters
into a stats tick. Drift state (feature 11) is read from Redis when present.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse, StreamingResponse

from spidr.serve.schemas import (
    AlertDetail,
    AlertSummary,
    Drift,
    Health,
    Neighborhood,
    RingDetail,
    RingSummary,
    ScoreOut,
    Stats,
    TransferIn,
)
from spidr.serve.state import ALERTS_KEPT, RINGS_KEPT, Feed, GraphReplica, summary_ring
from spidr.stream.common import Settings

NEIGHBOR_CAP = 12  # counterparties expanded per account in the neighbourhood view


def _consume(cfg: Settings, topics: dict[str, int], handle, stop: threading.Event) -> None:
    """Consume ``topic -> start offset`` (negative = that many before the end)."""
    from confluent_kafka import Consumer, TopicPartition

    c = Consumer(
        {
            "bootstrap.servers": cfg.bootstrap,
            "group.id": f"spidr-api-{time.time()}",
            "fetch.wait.max.ms": 10,
        }
    )
    parts = []
    for t, off in topics.items():
        lo, hi = c.get_watermark_offsets(TopicPartition(cfg.topic(t), 0), timeout=30)
        parts.append(TopicPartition(cfg.topic(t), 0, max(lo, hi + off) if off < 0 else off))
    c.assign(parts)
    while not stop.is_set():
        msgs = c.consume(1000, timeout=0.1)
        by: dict[str, list] = {}
        for m in msgs:
            if not m.error():
                by.setdefault(m.topic().removeprefix(cfg.topic_prefix), []).append(
                    json.loads(m.value())
                )
        for t, vals in by.items():
            handle(t, vals)
    c.close()


def _start_background(cfg: Settings, feed: Feed, replica: GraphReplica, stop: threading.Event):
    from spidr.stream.common import ensure_topics
    from spidr.stream.processor import snapshot_paths
    from spidr.stream.scorer import OnlineScorer

    ensure_topics(cfg.bootstrap, cfg.topic_prefix)

    def on_feed(topic: str, vals: list[dict]) -> None:
        if topic == "scores":
            feed.add_scores(vals)
        elif topic == "alerts":
            for a in vals:
                feed.add_alert(a)
        elif topic == "ring_alerts":
            for r in vals:
                feed.add_ring(r)

    def feed_loop():
        topics = {"scores": -1, "alerts": -ALERTS_KEPT, "ring_alerts": -10 * RINGS_KEPT}
        _consume(cfg, topics, on_feed, stop)

    def replica_loop():
        _, warm = snapshot_paths(cfg)
        while not warm.exists() and not stop.is_set():  # the processor writes it
            time.sleep(2)
        if stop.is_set():
            return
        replica.load(OnlineScorer.restore(replica.bundle, warm))
        _consume(cfg, {"txns": 0}, lambda _t, v: replica.apply(v), stop)

    for fn in (feed_loop, replica_loop):
        threading.Thread(target=fn, daemon=True, name=fn.__name__).start()


def create_app(
    cfg: Settings | None = None,
    feed: Feed | None = None,
    replica: GraphReplica | None = None,
    start_background: bool = True,
    redis_client=None,
) -> FastAPI:
    cfg = cfg or Settings.from_env()
    feed = feed or Feed()
    if replica is None:
        from spidr.stream.bundle import Bundle

        replica = GraphReplica(Bundle.load(cfg.bundle))
    if redis_client is None and cfg.redis_url and start_background:
        import redis

        redis_client = redis.Redis.from_url(cfg.redis_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()
        tasks = []
        if start_background:
            _start_background(cfg, feed, replica, stop)

            async def ticker():
                last = time.perf_counter()
                while True:
                    await asyncio.sleep(1.0)
                    now = time.perf_counter()
                    feed.tick(now - last, replica.n_edges())
                    last = now

            tasks.append(asyncio.create_task(ticker()))
        yield
        stop.set()
        for t in tasks:
            t.cancel()

    app = FastAPI(title="SPIDR", version="0.1.0", lifespan=lifespan)
    app.state.feed, app.state.replica = feed, replica

    @app.get("/health", response_model=Health)
    def health():
        s = replica.scorer
        return Health(
            status="ok",
            replica_ready=replica.ready,
            replica_txn_id=s.last_txn_id if s else None,
        )

    @app.get("/api/stats", response_model=Stats | None)
    def stats():
        return feed.latest_stats()

    @app.get("/api/stats/history", response_model=list[Stats])
    def stats_history(limit: int = Query(300, ge=1, le=600)):
        with feed.lock:
            return list(feed.history)[-limit:]

    @app.get("/api/alerts", response_model=list[AlertSummary])
    def alerts(limit: int = Query(50, ge=1, le=ALERTS_KEPT)):
        with feed.lock:
            items = list(feed.alerts.values())[-limit:]
        return items[::-1]

    @app.get("/api/alerts/{txn_id}", response_model=AlertDetail)
    def alert(txn_id: int):
        with feed.lock:
            a = feed.alerts.get(txn_id)
        if a is None:
            raise HTTPException(404, "alert not in the recent-alert buffer")
        return a

    @app.get("/api/rings", response_model=list[RingSummary])
    def rings(limit: int = Query(100, ge=1, le=RINGS_KEPT)):
        with feed.lock:
            items = list(feed.rings.values())[-limit:]
        return [summary_ring(r) for r in items[::-1]]

    @app.get("/api/rings/{ring_id}", response_model=RingDetail)
    def ring(ring_id: int):
        with feed.lock:
            r = feed.rings.get(ring_id)
        if r is None:
            raise HTTPException(404, "ring not in the recent-ring buffer")
        lists = ("accounts", "txn_ids", "edges", "cycles", "fan_in_hubs", "fan_out_hubs")
        return (
            summary_ring(r)
            | {k: r.get(k) or [] for k in (*lists, "merged_from")}
            | {"truth_laundering_share": r.get("truth_laundering_share")}
            | {"truth_attempts": {str(k): v for k, v in (r.get("truth_attempts") or {}).items()}}
        )

    @app.get("/api/accounts/{account}/neighborhood", response_model=Neighborhood)
    def neighborhood(account: str, hops: int = Query(2, ge=1, le=2)):
        if not replica.ready:
            raise HTTPException(503, "graph replica still loading")
        nodes, edges, truncated = replica.neighborhood(account, hops, NEIGHBOR_CAP)
        with feed.lock:
            info = {n: feed.accounts.get(n) for n in nodes}
            flagged = {pair for pair in edges if pair in feed.flagged_pairs}
        return {
            "account": account,
            "hops": hops,
            "truncated": truncated,
            "nodes": [
                {
                    "id": n,
                    "last_score": (info[n] or [None])[0],
                    "alerts": (info[n] or [None, 0])[1],
                    "center": n == account,
                }
                for n in sorted(nodes)
            ],
            "edges": [
                {"src": a, "dst": b, "count": c, "flagged": (a, b) in flagged}
                for (a, b), c in sorted(edges.items())
            ],
        }

    @app.post("/api/score", response_model=ScoreOut)
    def score(t: TransferIn):
        if not replica.ready:
            raise HTTPException(503, "graph replica still loading")
        t0 = time.perf_counter()
        threshold = replica.bundle.thresholds[cfg.alert_tag]
        try:
            p, contrib, graph_ts = replica.score(t.model_dump() | {"txn_id": -1})
        except ValueError as e:  # e.g. a currency without a USD rate
            raise HTTPException(422, str(e)) from e
        return {
            "score": p,
            "alert": p > threshold,
            "threshold": threshold,
            "top_features": contrib,
            "graph_ts": graph_ts,
            "elapsed_ms": 1000 * (time.perf_counter() - t0),
        }

    @app.get("/api/drift", response_model=Drift)
    def drift():
        raw = redis_client.get("spidr:drift") if redis_client is not None else None
        return json.loads(raw) | {"available": True} if raw else {"available": False}

    @app.get("/api/stream")
    async def stream():
        q = feed.subscribe()

        async def events():
            try:
                last = feed.latest_stats()
                if last:
                    yield f"event: stats\ndata: {json.dumps(last)}\n\n"
                while True:
                    try:
                        kind, data = await asyncio.wait_for(q.get(), timeout=15)
                        yield f"event: {kind}\ndata: {json.dumps(data)}\n\n"
                    except TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                feed.unsubscribe(q)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        s = feed.latest_stats() or {}
        lines = [
            "# TYPE spidr_scored_total counter",
            f"spidr_scored_total {feed.processed}",
            "# TYPE spidr_alerts_total counter",
            f"spidr_alerts_total {feed.n_alerts}",
            "# TYPE spidr_rings_total counter",
            f"spidr_rings_total {feed.n_rings}",
            "# TYPE spidr_throughput gauge",
            f"spidr_throughput {s.get('throughput', 0)}",
        ]
        for q in ("p50", "p95", "p99"):
            v = s.get(f"{q}_ms")
            if v is not None:
                lines.append(f'spidr_latency_ms{{quantile="{q[1:]}"}} {v}')
        edges = replica.n_edges()
        if edges is not None:
            lines.append(f"spidr_window_edges {edges}")
        drift_data = drift()
        if drift_data["available"]:
            lines.append("# TYPE spidr_psi gauge")
            for feature in drift_data["features"]:
                # Prometheus label values escape backslash, double quote and newline.
                name = (
                    feature["name"].replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
                )
                lines.append(f'spidr_psi{{feature="{name}"}} {feature["psi"]}')
        return "\n".join(lines) + "\n"

    return app


def __getattr__(name: str):  # `uvicorn spidr.serve.api:app` builds the app on first access
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.environ.get("SPIDR_API_PORT", "8000")))
