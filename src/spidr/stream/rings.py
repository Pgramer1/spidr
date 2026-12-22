"""Tier 2 building blocks: from scored transfers to ring candidates, patterns and ring ids.

Pure logic, no I/O; ``stream/ring_detector.py`` wires it to the topics.

* ``RingGraph`` keeps the *suspicious* transfers of a sliding window: those whose score
  passes a low edge threshold (a few % of traffic). It is bounded by the window and by
  per-account caps, and is the only graph Tier 2 searches.
* ``candidate`` grows the weakly connected component of suspicious edges around an
  alerted transfer (node budget and fan-out cap keep the search bounded).
* ``describe`` runs the structure checks (simple cycles up to 6 edges, fan-in/fan-out
  hubs, scatter-gather and layered shapes) and makes a rule-based pattern guess named
  after the AMLworld patterns.
* ``RingTracker`` turns components into stable rings: a component that shares an account
  with a known ring extends it (two rings it bridges are merged into the older id).
"""

from __future__ import annotations

import itertools
from collections import defaultdict, deque
from dataclasses import dataclass, field

CYCLE_MAX_LEN = 6
NODE_BUDGET = 200  # accounts per candidate component
FANOUT_CAP = 50  # suspicious edges followed per account
CYCLE_STEP_BUDGET = 200_000  # edges followed per component in the cycle search
HUB_MIN = 3  # distinct counterparties that make a fan-in / fan-out hub


@dataclass(frozen=True)
class Edge:
    txn_id: int
    ts: int
    src: str
    dst: str
    amount: float
    score: float


class RingGraph:
    """Suspicious transfers of the last ``window`` seconds, with per-account adjacency."""

    def __init__(self, window: int, per_account_cap: int = 500):
        self.window = window
        self.cap = per_account_cap
        self.edges: deque[Edge] = deque()
        self.out: dict[str, dict[int, Edge]] = defaultdict(dict)
        self.inn: dict[str, dict[int, Edge]] = defaultdict(dict)
        self.by_txn: dict[int, Edge] = {}
        self.now = -(2**62)

    def add(self, e: Edge) -> None:
        self.advance(e.ts)
        if len(self.out[e.src]) >= self.cap or len(self.inn[e.dst]) >= self.cap:
            return  # a hub this busy is not a ring member we can reason about
        self.edges.append(e)
        self.by_txn[e.txn_id] = e
        self.out[e.src][e.txn_id] = e
        self.inn[e.dst][e.txn_id] = e

    def advance(self, now: int) -> None:
        self.now = max(self.now, now)
        lim = self.now - self.window
        while self.edges and self.edges[0].ts < lim:
            e = self.edges.popleft()
            self.by_txn.pop(e.txn_id, None)
            for side, key in ((self.out, e.src), (self.inn, e.dst)):
                d = side.get(key)
                if d is not None:
                    d.pop(e.txn_id, None)
                    if not d:
                        del side[key]

    def neighbours(self, a: str):
        for i, e in enumerate(self.out.get(a, {}).values()):
            if i >= FANOUT_CAP:
                break
            yield e
        for i, e in enumerate(self.inn.get(a, {}).values()):
            if i >= FANOUT_CAP:
                break
            yield e

    def __len__(self) -> int:
        return len(self.edges)


def candidate(g: RingGraph, seed: str) -> list[Edge]:
    """Edges of the weakly connected suspicious component around ``seed`` (bounded)."""
    seen, queue, edges = {seed}, deque([seed]), {}
    while queue:
        a = queue.popleft()
        for e in g.neighbours(a):
            edges[e.txn_id] = e
            b = e.dst if e.src == a else e.src
            if b not in seen and len(seen) < NODE_BUDGET:
                seen.add(b)
                queue.append(b)
    return sorted(edges.values(), key=lambda e: (e.ts, e.txn_id))


def simple_cycles(edges: list[Edge], max_len: int = CYCLE_MAX_LEN) -> list[list[str]]:
    """Directed simple cycles of 2..max_len accounts, each reported once (from its least
    account). Self-transfers are not cycles here. The search stops after
    ``CYCLE_STEP_BUDGET`` steps and returns what it has: a dense component has far more
    cycles than an alert needs, and listing them all would stall the detector."""
    succ: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        if e.src != e.dst:
            succ[e.src].add(e.dst)
    adj = {a: sorted(s) for a, s in succ.items()}  # fixed order, so a cut-off is repeatable
    found = []
    steps = 0
    for start in sorted(adj):
        stack = [(start, [start])]
        while stack:
            node, path = stack.pop()
            for nxt in adj.get(node, ()):
                steps += 1
                if steps > CYCLE_STEP_BUDGET:
                    return found
                if nxt == start and len(path) >= 2:
                    found.append(path)
                elif nxt > start and nxt not in path and len(path) < max_len:
                    stack.append((nxt, [*path, nxt]))
    return found


@dataclass
class Shape:
    accounts: list[str]
    txn_ids: list[int]
    cycles: list[list[str]]
    fan_in_hubs: list[str]
    fan_out_hubs: list[str]
    pattern_guess: str
    score: float
    first_seen: int


def describe(edges: list[Edge]) -> Shape:
    """Structure checks and a rule-based pattern guess for one component."""
    outs: dict[str, set[str]] = defaultdict(set)
    ins: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        if e.src != e.dst:
            outs[e.src].add(e.dst)
            ins[e.dst].add(e.src)
    accounts = sorted(outs.keys() | ins.keys() | {e.src for e in edges})
    cycles = simple_cycles(edges)
    fan_in = sorted(a for a in accounts if len(ins[a]) >= HUB_MIN)
    fan_out = sorted(a for a in accounts if len(outs[a]) >= HUB_MIN)
    scores = sorted((e.score for e in edges), reverse=True)
    return Shape(
        accounts=accounts,
        txn_ids=[e.txn_id for e in edges],
        cycles=cycles,
        fan_in_hubs=fan_in,
        fan_out_hubs=fan_out,
        pattern_guess=guess_pattern(accounts, outs, ins, cycles),
        score=sum(scores[:3]) / min(3, len(scores)) if scores else 0.0,  # top-3 mean
        first_seen=min((e.ts for e in edges), default=0),
    )


def guess_pattern(accounts, outs, ins, cycles, dominant: float = 0.6) -> str:
    """AMLworld pattern names from topology.

    Components often carry a few extra suspicious edges or miss part of a ring, so each
    shape is matched by the share of the component's edges it explains (``dominant``),
    from the most to the least specific shape; what fits nothing is RANDOM.
    """
    pairs = {(u, v) for u in outs for v in outs[u]}
    m = len(pairs)
    if m == 0:
        return "RANDOM"
    deg_in = {a: len(ins[a]) for a in accounts}
    deg_out = {a: len(outs[a]) for a in accounts}

    def covers(edges) -> bool:
        return len(edges) >= dominant * m

    # a cycle through most accounts
    if cycles and max(len(c) for c in cycles) >= max(3, dominant * len(accounts)):
        return "CYCLE"
    # s -> {m_i} -> t with >= 2 intermediaries
    best_sg: set = set()
    for s in accounts:
        if deg_out[s] < 2:
            continue
        via: dict[str, list[str]] = defaultdict(list)
        for mid in outs[s]:
            for t in outs[mid]:
                if t not in (s, mid):
                    via[t].append(mid)
        for t, mids in via.items():
            if len(mids) >= 2:
                e = {(s, x) for x in mids} | {(x, t) for x in mids}
                best_sg = max(best_sg, e, key=len)
    if covers(best_sg):
        return "SCATTER-GATHER"
    # many -> hub -> many
    for h in accounts:
        if deg_in[h] >= 2 and deg_out[h] >= 2:
            if covers({(u, h) for u in ins[h]} | {(h, v) for v in outs[h]}):
                return "GATHER-SCATTER"
    hub_out = max(accounts, key=lambda a: deg_out[a])
    hub_in = max(accounts, key=lambda a: deg_in[a])
    if deg_out[hub_out] >= HUB_MIN and covers({(hub_out, v) for v in outs[hub_out]}):
        return "FAN-OUT"
    if deg_in[hub_in] >= HUB_MIN and covers({(u, hub_in) for u in ins[hub_in]}):
        return "FAN-IN"
    # layers: depth = longest path from a source (DAG part only)
    depth = _layers(accounts, outs, ins)
    if depth is not None:
        layered = {(u, v) for u, v in pairs if depth[v] == depth[u] + 1}
        n_layers = max(depth.values()) + 1
        widths = [sum(1 for a in depth if depth[a] == k) for k in range(n_layers)]
        if covers(layered) and min(widths) >= 2:
            return "BIPARTITE" if n_layers == 2 else "STACK"
    if cycles:
        return "CYCLE"
    # an unbranched chain a -> b -> c: AMLworld's STACK is many such parallel layering
    # chains, each its own component (its RANDOM walks revisit accounts: cycles)
    if all(deg_in[a] <= 1 and deg_out[a] <= 1 for a in accounts):
        return "STACK"
    return "RANDOM"


def _layers(accounts, outs, ins) -> dict[str, int] | None:
    """Longest-path depth of each account, or None if the edges contain a cycle."""
    indeg = {a: len(ins[a] - {a}) for a in accounts}
    queue = deque(a for a in accounts if indeg[a] == 0)
    depth = {a: 0 for a in queue}
    seen = 0
    while queue:
        u = queue.popleft()
        seen += 1
        for v in outs[u] - {u}:
            depth[v] = max(depth.get(v, 0), depth[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    return depth if seen == len(accounts) else None


@dataclass
class Ring:
    ring_id: int
    accounts: set[str]
    txn_ids: set[int]
    first_seen: int
    last_seen: int
    shape: Shape | None = None
    emitted_txns: int = 0  # size at the last emission
    merged_from: list[int] = field(default_factory=list)


class RingTracker:
    """Stable ring ids across intervals; rings expire ``ttl`` seconds after last growth."""

    def __init__(self, ttl: int):
        self.ttl = ttl
        self.rings: dict[int, Ring] = {}
        self.by_account: dict[str, int] = {}
        self._ids = itertools.count(1)

    def update(self, shape: Shape, now: int) -> Ring:
        hits = sorted({self.by_account[a] for a in shape.accounts if a in self.by_account})
        if hits:
            ring = self.rings[hits[0]]  # the oldest ring absorbs the others
            for rid in hits[1:]:
                other = self.rings.pop(rid)
                ring.accounts |= other.accounts
                ring.txn_ids |= other.txn_ids
                ring.first_seen = min(ring.first_seen, other.first_seen)
                ring.merged_from.append(rid)
        else:
            ring = Ring(next(self._ids), set(), set(), shape.first_seen, now)
            self.rings[ring.ring_id] = ring
        ring.accounts |= set(shape.accounts)
        ring.txn_ids |= set(shape.txn_ids)
        ring.first_seen = min(ring.first_seen, shape.first_seen)
        ring.last_seen = now
        ring.shape = shape
        for a in ring.accounts:
            self.by_account[a] = ring.ring_id
        return ring

    def expire(self, now: int) -> list[int]:
        gone = [rid for rid, r in self.rings.items() if r.last_seen < now - self.ttl]
        for rid in gone:
            for a in self.rings.pop(rid).accounts:
                if self.by_account.get(a) == rid:
                    del self.by_account[a]
        return gone
