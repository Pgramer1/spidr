"""Bounded sliding-window transaction multigraph with O(1) per-account aggregates.

Eviction is exact: an edge leaves the window as soon as ``ts < now - window``. All
structures are updated on insert and on evict, so memory is bounded by the number of
edges inside the window, and every lookup is a dict access.
"""

from __future__ import annotations

from collections import deque


class WindowAgg:
    """Per-account out/in counts and sums over a trailing window (no adjacency)."""

    __slots__ = ("window", "edges", "out_cnt", "out_sum", "in_cnt", "in_sum")

    def __init__(self, window: int):
        self.window = window
        self.edges: deque = deque()
        self.out_cnt: dict = {}
        self.out_sum: dict = {}
        self.in_cnt: dict = {}
        self.in_sum: dict = {}

    def evict(self, now: int) -> None:
        lim = now - self.window
        edges = self.edges
        oc, os_, ic, is_ = self.out_cnt, self.out_sum, self.in_cnt, self.in_sum
        while edges and edges[0][0] < lim:
            _, u, v, a = edges.popleft()
            c = oc[u] - 1
            if c:
                oc[u] = c
                os_[u] -= a
            else:
                del oc[u], os_[u]
            c = ic[v] - 1
            if c:
                ic[v] = c
                is_[v] -= a
            else:
                del ic[v], is_[v]

    def add(self, edge: tuple) -> None:
        _, u, v, a = edge
        self.edges.append(edge)
        self.out_cnt[u] = self.out_cnt.get(u, 0) + 1
        self.out_sum[u] = self.out_sum.get(u, 0.0) + a
        self.in_cnt[v] = self.in_cnt.get(v, 0) + 1
        self.in_sum[v] = self.in_sum.get(v, 0.0) + a


class GraphState:
    """Full-window aggregates + counterparty adjacency + shorter sub-window aggregates.

    ``out_cp[u]`` maps each counterparty v to the number of u->v edges in the window
    (``in_cp`` is the reverse). ``last_out[u]`` / ``last_in[v]`` hold the timestamp of
    the latest edge still inside the window.
    """

    def __init__(self, window: int, sub_windows: tuple[int, ...] = (3600, 86400)):
        if any(w > window for w in sub_windows):
            raise ValueError("sub-windows must not exceed the main window")
        self.window = window
        self.full = WindowAgg(window)
        self.subs = tuple(WindowAgg(w) for w in sub_windows)
        self.out_cp: dict[int, dict[int, int]] = {}
        self.in_cp: dict[int, dict[int, int]] = {}
        self.last_out: dict[int, int] = {}
        self.last_in: dict[int, int] = {}
        self.now = -(2**62)

    def advance(self, now: int) -> None:
        """Move the clock forward and evict everything that fell out of each window."""
        if now < self.now:
            raise ValueError("events must arrive in timestamp order")
        self.now = now
        for s in self.subs:
            s.evict(now)
        lim = now - self.window
        full = self.full
        edges = full.edges
        oc, os_, ic, is_ = full.out_cnt, full.out_sum, full.in_cnt, full.in_sum
        out_cp, in_cp, last_out, last_in = self.out_cp, self.in_cp, self.last_out, self.last_in
        while edges and edges[0][0] < lim:
            _, u, v, a = edges.popleft()
            c = oc[u] - 1
            if c:
                oc[u] = c
                os_[u] -= a
            else:
                del oc[u], os_[u], last_out[u]
            c = ic[v] - 1
            if c:
                ic[v] = c
                is_[v] -= a
            else:
                del ic[v], is_[v], last_in[v]
            d = out_cp[u]
            c = d[v] - 1
            if c:
                d[v] = c
            else:
                del d[v]
                if not d:
                    del out_cp[u]
            d = in_cp[v]
            c = d[u] - 1
            if c:
                d[u] = c
            else:
                del d[u]
                if not d:
                    del in_cp[v]

    def insert(self, ts: int, u: int, v: int, a: float) -> None:
        edge = (ts, u, v, a)
        self.full.add(edge)
        for s in self.subs:
            s.add(edge)
        d = self.out_cp.get(u)
        if d is None:
            self.out_cp[u] = {v: 1}
        else:
            d[v] = d.get(v, 0) + 1
        d = self.in_cp.get(v)
        if d is None:
            self.in_cp[v] = {u: 1}
        else:
            d[u] = d.get(u, 0) + 1
        self.last_out[u] = ts
        self.last_in[v] = ts

    def n_edges(self) -> int:
        return len(self.full.edges)
