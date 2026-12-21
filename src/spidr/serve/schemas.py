"""API payloads. The web client's types are generated from these (scripts/export_types.py)."""

from __future__ import annotations

from pydantic import BaseModel as _Base
from pydantic import ConfigDict, Field


class BaseModel(_Base):
    # fields with defaults are always present in responses: say so in the schema
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class Contribution(BaseModel):
    feature: str
    value: float
    contribution: float  # TreeSHAP, log-odds


class AlertSummary(BaseModel):
    txn_id: int
    ts: int
    src: str
    dst: str
    amount_usd: float
    format: str
    score: float


class AlertDetail(AlertSummary):
    threshold: float
    top_features: list[Contribution]
    produced_at: float | None = None
    scored_at: float
    is_laundering: int | None = None  # ground truth, demo stream only
    pattern: str | None = None


class RingEdge(BaseModel):
    txn_id: int
    ts: int
    src: str
    dst: str
    amount_usd: float
    score: float


class RingSummary(BaseModel):
    ring_id: int
    pattern_guess: str
    ring_score: float
    n_accounts: int
    n_transfers: int
    n_alerts: int
    first_seen: int  # stream time of the ring's first transfer
    first_detected_ts: int  # stream time of the ring's first ring alert
    detected_ts: int  # stream time of the latest ring alert (the ring may keep growing)
    ttd_h: float  # first_detected_ts - first_seen, hours


class RingDetail(RingSummary):
    accounts: list[str]
    txn_ids: list[int]
    edges: list[RingEdge]
    cycles: list[list[str]]
    fan_in_hubs: list[str]
    fan_out_hubs: list[str]
    merged_from: list[int]
    truth_laundering_share: float | None = None
    truth_attempts: dict[str, int] = Field(default_factory=dict)


class Stats(BaseModel):
    t: float  # wall clock of the tick
    throughput: float  # scored transfers / s, last tick
    alert_rate: float  # alerts / s, last tick
    p50_ms: float | None
    p95_ms: float | None
    p99_ms: float | None
    processed: int
    alerts: int
    rings: int
    stream_ts: int | None  # stream time of the newest scored transfer
    graph_edges: int | None  # edges in the API's window replica


class NeighborNode(BaseModel):
    id: str
    last_score: float | None
    alerts: int
    center: bool


class NeighborEdge(BaseModel):
    src: str
    dst: str
    count: int  # transfers in the window
    flagged: bool  # some alert between the pair is in the recent-alert buffer


class Neighborhood(BaseModel):
    account: str
    hops: int
    nodes: list[NeighborNode]
    edges: list[NeighborEdge]
    truncated: bool


class TransferIn(BaseModel):
    """One transfer in the IBM AML schema (amounts in their own currencies)."""

    ts: int = Field(description="epoch seconds")
    from_bank: int
    from_account: str
    to_bank: int
    to_account: str
    amount_paid: float
    payment_currency: str
    amount_received: float
    receiving_currency: str
    payment_format: str


class ScoreOut(BaseModel):
    score: float
    alert: bool
    threshold: float
    top_features: list[Contribution]
    graph_ts: int  # clock of the graph state scored against
    elapsed_ms: float


class DriftFeature(BaseModel):
    name: str
    psi: float
    status: str  # stable | warning | drift


class ScoreBin(BaseModel):
    upper: float | None
    reference_share: float
    window_share: float


class Drift(BaseModel):
    available: bool
    window: int | None = None
    features: list[DriftFeature] = Field(default_factory=list)
    updated: float | None = None
    score_mean: float | None = None
    alert_fraction: float | None = None
    score_bins: list[ScoreBin] = Field(default_factory=list)
    warn_at: float | None = None
    drift_at: float | None = None


class Health(BaseModel):
    status: str
    replica_ready: bool
    replica_txn_id: int | None
