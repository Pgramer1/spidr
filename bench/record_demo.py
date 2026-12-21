"""Record a few minutes of a live run for the dashboard's replay build.

    uv run python bench/record_demo.py --seconds 240     # with the full stack and producer running

Subscribes to /api/stream and keeps every stats tick and alert/ring event, tagged with
the tick it arrived before (ReplaySource plays a tick's events, then its stats). Alert
details and 2-hop neighbourhoods are fetched as alerts arrive, so each graph shows the
window at alert time; ring details are fetched at the end (their latest state). Writes
web/public/demo/session.json.
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import httpx


def record(api: str, seconds: float) -> dict:
    ticks: list[dict] = []
    events: list[dict] = []
    alerts: dict[str, dict] = {}
    neighborhoods: dict[str, dict] = {}
    client = httpx.Client(base_url=api, timeout=10)
    pool = ThreadPoolExecutor(4)

    def fetch_alert(a: dict) -> None:
        try:
            detail = client.get(f"/api/alerts/{a['txn_id']}").raise_for_status()
            alerts[str(a["txn_id"])] = detail.json()
            if a["src"] not in neighborhoods:
                nb = client.get(f"/api/accounts/{quote(a['src'], safe='')}/neighborhood")
                neighborhoods[a["src"]] = nb.raise_for_status().json()
        except httpx.HTTPError as e:
            print(f"  skipped alert {a['txn_id']}: {e}")

    end = time.time() + seconds
    with httpx.stream("GET", f"{api}/api/stream", timeout=30) as r:
        kind = None
        for line in r.iter_lines():
            if line.startswith("event: "):
                kind = line.removeprefix("event: ")
            elif line.startswith("data: ") and kind:
                data = json.loads(line.removeprefix("data: "))
                if kind == "stats":
                    if ticks or data["throughput"] > 0:  # start with the stream moving
                        ticks.append(data)
                        if len(ticks) % 30 == 0:
                            print(f"  {len(ticks)} s, {len(events)} events")
                elif ticks:
                    events.append({"tick": len(ticks), "kind": kind, "data": data})
                    if kind == "alert":
                        pool.submit(fetch_alert, data)
                kind = None
            if ticks and time.time() > end:
                break
    pool.shutdown(wait=True)
    n = len(ticks)
    events = [e for e in events if e["tick"] < n]  # events after the last tick have no stats
    rings = {}
    for rid in {e["data"]["ring_id"] for e in events if e["kind"] == "ring"}:
        resp = client.get(f"/api/rings/{rid}")
        if resp.status_code == 200:
            rings[str(rid)] = resp.json()
    kept = {str(e["data"]["txn_id"]) for e in events if e["kind"] == "alert"}
    return {
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ticks": ticks,
        "events": [e for e in events if e["kind"] != "alert" or str(e["data"]["txn_id"]) in alerts],
        "alerts": {k: v for k, v in alerts.items() if k in kept},
        "rings": rings,
        "neighborhoods": neighborhoods,
        "drift": client.get("/api/drift").json(),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--seconds", type=float, default=240)
    ap.add_argument("--out", default="web/public/demo/session.json")
    a = ap.parse_args()
    s = record(a.api, a.seconds)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(s, separators=(",", ":")))
    n_alerts = sum(e["kind"] == "alert" for e in s["events"])
    print(
        f"wrote {out}: {len(s['ticks'])} ticks, {n_alerts} alerts, {len(s['rings'])} rings, "
        f"{len(s['neighborhoods'])} neighbourhoods, {out.stat().st_size / 1e6:.1f} MB"
    )


if __name__ == "__main__":
    main()
