"""Latency of POST /api/score against a running API: single requests, warm, keep-alive.

    docker compose run --rm -v ./bench:/app/bench -v ./results:/app/results api \\
        python bench/score_latency.py --api http://api:8000      # inside the compose network
    uv run python bench/score_latency.py                          # from the host

Bodies come from recent alerts (real accounts in the window), amounts in USD and varied.
Reports the client round trip and the server's own elapsed_ms; appends to
results/bench_score.json. Stdlib only, so it runs in the service image.

On Windows, Docker Desktop's port proxy adds ~45 ms to each request on a reused
connection (measured: 4.2 ms p50 inside the network vs 49 ms through localhost), so the
API's own figure comes from inside the network.
"""

from __future__ import annotations

import argparse
import http.client
import json
import socket
import time
from pathlib import Path
from urllib.parse import urlparse

import numpy as np


class Client:
    def __init__(self, url: str):
        u = urlparse(url)
        self.conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=10)
        self.conn.connect()
        self.conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body) if body is not None else None
        self.conn.request(method, path, body=data, headers={"content-type": "application/json"})
        r = self.conn.getresponse()
        payload = r.read()
        if r.status != 200:
            raise RuntimeError(f"{method} {path}: {r.status} {payload[:200]!r}")
        return json.loads(payload)


def bodies(alerts: list[dict], n: int) -> list[dict]:
    out = []
    for i in range(n):
        a = alerts[i % len(alerts)]
        (fb, fa), (tb, ta) = a["src"].split(":", 1), a["dst"].split(":", 1)
        amt = round(a["amount_usd"] * (1 + 0.01 * (i % 7)), 2)
        out.append(
            {
                "ts": a["ts"],
                "from_bank": int(fb),
                "from_account": fa,
                "to_bank": int(tb),
                "to_account": ta,
                "amount_paid": amt,
                "payment_currency": "US Dollar",
                "amount_received": amt,
                "receiving_currency": "US Dollar",
                "payment_format": a["format"],
            }
        )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--label", default="")
    ap.add_argument("--out", default="results/bench_score.json")
    a = ap.parse_args()
    c = Client(a.api)
    reqs = bodies(c.call("GET", "/api/alerts?limit=200"), a.n)
    for b in reqs[:50]:  # warm-up
        c.call("POST", "/api/score", b)
    rtt, srv = [], []
    for b in reqs:
        t0 = time.perf_counter()
        r = c.call("POST", "/api/score", b)
        rtt.append(1000 * (time.perf_counter() - t0))
        srv.append(r["elapsed_ms"])
    health = c.call("GET", "/health")

    def q(x):
        return {f"p{p}": round(float(np.percentile(x, p)), 2) for p in (50, 95, 99)}

    row = {
        "label": a.label,
        "api": a.api,
        "n": a.n,
        "client_ms": q(rtt),
        "server_ms": q(srv),
        "graph_edges": None,
        "replica_txn_id": health["replica_txn_id"],
        "when": time.strftime("%Y-%m-%d %H:%M"),
    }
    stats = c.call("GET", "/api/stats")
    row["graph_edges"] = (stats or {}).get("graph_edges")
    print(json.dumps(row))
    p = Path(a.out)
    rows = json.loads(p.read_text()) if p.exists() else []
    p.write_text(json.dumps(rows + [row], indent=1) + "\n")


if __name__ == "__main__":
    main()
