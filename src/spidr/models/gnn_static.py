"""R2 static GNNs.

- Elliptic (node classification): GraphSAGE / GAT, full batch, jumping-knowledge 'cat'
  readout so the raw node features stay available to the classifier.
- IBM AML (edge classification): a GINe-style edge-feature GNN with reverse message
  passing and edge updates, run **causally**: the stream is cut into chunks, and edges in
  chunk [t, t + C) are classified from node embeddings computed on the trailing window
  [t - W, t) of strictly earlier transfers. No message ever passes over a future edge.

Both wrappers expose ``needs_graph = True`` with ``fit_graph(data)`` / ``predict_graph(data)``
so the experiment harness can treat them like any other model.
"""

from __future__ import annotations

import copy
import time

import numpy as np
import torch
from sklearn.metrics import average_precision_score
from torch import nn
from torch_geometric.nn import GATConv, SAGEConv
from torch_geometric.utils import to_undirected

DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")


def _seed(seed: int) -> None:
    torch.manual_seed(seed)
    np.random.seed(seed)


def _fit_scaler(X: np.ndarray, fit_rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    Xf = np.nan_to_num(X[fit_rows].astype(np.float32))
    mu, sd = Xf.mean(0), Xf.std(0)
    sd[sd < 1e-6] = 1.0
    return mu, sd


def _apply_scaler(X: np.ndarray, scaler: tuple, clip: float = 10.0) -> np.ndarray:
    mu, sd = scaler
    return np.clip((np.nan_to_num(X.astype(np.float32)) - mu) / sd, -clip, clip).astype(np.float32)


def _standardize(X: np.ndarray, fit_rows: np.ndarray, clip: float = 10.0) -> np.ndarray:
    return _apply_scaler(X, _fit_scaler(X, fit_rows), clip)


def _pr_auc(y: np.ndarray, s: np.ndarray) -> float:
    return float(average_precision_score(y, s)) if y.any() else 0.0


# --------------------------------------------------------------------------- Elliptic


class NodeGNN(nn.Module):
    def __init__(
        self,
        d_in: int,
        hidden: int,
        kind: str,
        layers: int = 2,
        heads: int = 4,
        dropout: float = 0.3,
    ):
        super().__init__()
        if kind == "mlp":  # control: same network without message passing
            layers = 0
        self.inp = nn.Linear(d_in, hidden)
        self.convs = nn.ModuleList()
        for _ in range(layers):
            if kind == "sage":
                self.convs.append(SAGEConv(hidden, hidden))
            elif kind == "gat":
                self.convs.append(GATConv(hidden, hidden // heads, heads=heads, dropout=dropout))
            else:
                raise ValueError(kind)
        self.norms = nn.ModuleList(nn.LayerNorm(hidden) for _ in range(layers))
        self.drop = nn.Dropout(dropout)
        self.out = nn.Sequential(
            nn.Linear(hidden * (layers + 1), hidden),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, 1),
        )

    def forward(self, x, edge_index):
        h = torch.relu(self.inp(x))
        hs = [h]
        for conv, norm in zip(self.convs, self.norms, strict=True):
            h = self.drop(torch.relu(norm(conv(h, edge_index))))
            hs.append(h)
        return self.out(torch.cat(hs, dim=-1)).squeeze(-1)


class EllipticGNN:
    """Full-batch node classifier. Unlabeled nodes take part in message passing only."""

    needs_graph = True

    def __init__(
        self,
        kind: str = "sage",
        seed: int = 0,
        hidden: int = 128,
        lr: float = 3e-3,
        weight_decay: float = 1e-4,
        max_epochs: int = 600,
        patience: int = 60,
        dropout: float = 0.3,
    ):
        self.kind, self.seed, self.hidden, self.lr = kind, seed, hidden, lr
        self.wd, self.max_epochs, self.patience, self.dropout = (
            weight_decay,
            max_epochs,
            patience,
            dropout,
        )
        self.best_epoch = -1

    def _tensors(self, data):
        g = data.meta
        x = _standardize(g["X_nodes"], g["node_split"] == 0)
        ei = to_undirected(torch.as_tensor(g["edge_index"], dtype=torch.long))
        return torch.as_tensor(x, device=DEVICE), ei.to(DEVICE)

    def fit_graph(self, data) -> EllipticGNN:
        _seed(self.seed)
        x, ei = self._tensors(data)
        rows = torch.as_tensor(data.meta["node_rows"], device=DEVICE)  # labeled node ids
        y = torch.as_tensor(data.y, dtype=torch.float32, device=DEVICE)
        tr = torch.as_tensor(data.split.train, device=DEVICE)
        va = data.split.val
        self.model = NodeGNN(x.shape[1], self.hidden, self.kind, dropout=self.dropout).to(DEVICE)
        opt = torch.optim.AdamW(self.model.parameters(), lr=self.lr, weight_decay=self.wd)
        pos_w = (1 - y[tr]).sum() / y[tr].sum().clamp(min=1)
        loss_fn = nn.BCEWithLogitsLoss(pos_weight=pos_w)
        best, best_state, bad = -1.0, None, 0
        for epoch in range(self.max_epochs):
            self.model.train()
            opt.zero_grad()
            logits = self.model(x, ei)[rows]
            loss = loss_fn(logits[tr], y[tr])
            loss.backward()
            opt.step()
            self.model.eval()
            with torch.no_grad():
                s = self.model(x, ei)[rows].cpu().numpy()
            score = _pr_auc(data.y[va], s[va])
            if score > best:
                best, best_state, bad, self.best_epoch = (
                    score,
                    copy.deepcopy(self.model.state_dict()),
                    0,
                    epoch,
                )
            else:
                bad += 1
                if bad >= self.patience:
                    break
        self.model.load_state_dict(best_state)
        self._x, self._ei = x, ei
        return self

    @torch.no_grad()
    def predict_graph(self, data) -> np.ndarray:
        self.model.eval()
        rows = torch.as_tensor(data.meta["node_rows"], device=DEVICE)
        return torch.sigmoid(self.model(self._x, self._ei)[rows]).cpu().numpy()

    @torch.no_grad()
    def embeddings(self, data) -> np.ndarray:
        """Final-layer node embeddings for the labeled rows (for GNN + XGB hybrids)."""
        self.model.eval()
        m = self.model
        h = torch.relu(m.inp(self._x))
        for conv, norm in zip(m.convs, m.norms, strict=True):
            h = torch.relu(norm(conv(h, self._ei)))
        rows = torch.as_tensor(data.meta["node_rows"], device=DEVICE)
        return h[rows].cpu().numpy()


class GNNEmbeddingXGB:
    """Hybrid: GraphSAGE node embeddings appended to the tabular features, then XGBoost.

    Train-row embeddings come from a GNN fit on those rows' labels, so XGBoost sees
    slightly optimistic train features. Validation/test rows are unaffected.
    """

    needs_graph = True

    def __init__(self, seed: int = 0, kind: str = "sage", **gnn_params):
        self.seed, self.kind, self.gnn_params = seed, kind, gnn_params

    def fit_graph(self, data) -> GNNEmbeddingXGB:
        from spidr.models.baselines import XGB

        gnn = EllipticGNN(kind=self.kind, seed=self.seed, **self.gnn_params).fit_graph(data)
        self.X2 = np.hstack([data.X, gnn.embeddings(data)])
        sp = data.split
        self.xgb = XGB(seed=self.seed).fit(
            self.X2[sp.train], data.y[sp.train], self.X2[sp.val], data.y[sp.val]
        )
        self.best_iteration = self.xgb.best_iteration
        return self

    def predict_graph(self, data) -> np.ndarray:
        return self.xgb.predict(self.X2)


# --------------------------------------------------------------------------- IBM AML


def _mlp(d_in: int, d_out: int, hidden: int) -> nn.Sequential:
    return nn.Sequential(nn.Linear(d_in, hidden), nn.ReLU(), nn.Linear(hidden, d_out))


class EdgeLayer(nn.Module):
    """GINe-style layer: messages carry edge features; in- and out-edges aggregate
    separately (reverse message passing, mean over sampled edges); edges are updated
    from their endpoints (skipped in the last layer, whose edge states are unused)."""

    def __init__(self, h: int, update_edges: bool = True):
        super().__init__()
        self.msg_in = _mlp(2 * h, h, h)
        self.msg_out = _mlp(2 * h, h, h)
        self.node = _mlp(3 * h, h, h)
        self.norm_n = nn.LayerNorm(h)
        self.update_edges = update_edges
        if update_edges:
            self.edge = _mlp(3 * h, h, h)
            self.norm_e = nn.LayerNorm(h)

    def forward(self, h, e, src, dst):
        n = h.shape[0]
        ones = torch.ones(len(src), 1, device=h.device)
        cnt_in = torch.zeros(n, 1, device=h.device).index_add_(0, dst, ones).clamp(min=1)
        cnt_out = torch.zeros(n, 1, device=h.device).index_add_(0, src, ones).clamp(min=1)
        m_in = torch.zeros_like(h).index_add_(0, dst, self.msg_in(torch.cat([h[src], e], -1)))
        m_out = torch.zeros_like(h).index_add_(0, src, self.msg_out(torch.cat([h[dst], e], -1)))
        h = self.norm_n(h + self.node(torch.cat([h, m_in / cnt_in, m_out / cnt_out], -1)))
        if self.update_edges:
            e = self.norm_e(e + self.edge(torch.cat([h[src], h[dst], e], -1)))
        return h, e


class EdgeGNN(nn.Module):
    """Node inputs are log true window in/out degrees, so hub information survives
    neighbour sampling."""

    def __init__(self, d_edge: int, hidden: int = 64, layers: int = 2):
        super().__init__()
        self.node_in = nn.Linear(2, hidden)
        self.edge_in = nn.Linear(d_edge + 1, hidden)  # +1: edge age within the window
        self.layers = nn.ModuleList(
            EdgeLayer(hidden, update_edges=i < layers - 1) for i in range(layers)
        )
        self.target_in = nn.Linear(d_edge, hidden)
        self.head = nn.Sequential(nn.Linear(3 * hidden, hidden), nn.ReLU(), nn.Linear(hidden, 1))

    def node_states(self, node_x, src, dst, e_attr):
        h = self.node_in(node_x)
        e = self.edge_in(e_attr)
        for layer in self.layers:
            h, e = layer(h, e, src, dst)
        return h

    def forward(self, node_x, src, dst, e_attr, t_src, t_dst, t_attr):
        h = self.node_states(node_x, src, dst, e_attr)
        return self.head(torch.cat([h[t_src], h[t_dst], self.target_in(t_attr)], -1)).squeeze(-1)


def recent_incident(win_src, win_dst, nodes, k):
    """For each node in ``nodes``: its ``k`` most recent incident window edges.

    Returns (window-relative edge ids, the other endpoint of each kept pair).
    Window edges are time-sorted, so a larger id means more recent.
    """
    ms, md = torch.isin(win_src, nodes), torch.isin(win_dst, nodes)
    es, ed = torch.nonzero(ms).squeeze(1), torch.nonzero(md).squeeze(1)
    node = torch.cat([win_src[es], win_dst[ed]])
    other = torch.cat([win_dst[es], win_src[ed]])
    eid = torch.cat([es, ed])
    if eid.numel() == 0:
        return eid, other
    order = torch.argsort(eid, descending=True)
    node, other, eid = node[order], other[order], eid[order]
    order = torch.argsort(node, stable=True)  # group by node, most recent first
    node, other, eid = node[order], other[order], eid[order]
    pos = torch.arange(len(node), device=node.device)
    start = torch.ones_like(node, dtype=torch.bool)
    start[1:] = node[1:] != node[:-1]
    group_start = torch.cummax(torch.where(start, pos, torch.zeros_like(pos)), 0).values
    keep = (pos - group_start) < k
    return eid[keep], other[keep]


class IBMEdgeGNN:
    """Causal chunked training/inference over a time-sorted edge stream."""

    needs_graph = True

    def __init__(
        self,
        seed: int = 0,
        hidden: int = 64,
        layers: int = 2,
        window_h: int = 72,
        chunk_min: int = 15,
        lr: float = 1e-3,
        pos_weight: float = 50.0,
        max_epochs: int = 12,
        patience: int = 3,
        k1: int = 20,
        k2: int = 10,
    ):
        if layers != 2:
            raise ValueError("neighbour sampling is implemented for 2 layers")
        self.seed, self.hidden, self.layers = seed, hidden, layers
        self.window, self.chunk = window_h * 3600, chunk_min * 60
        self.lr, self.pos_weight = lr, pos_weight
        self.max_epochs, self.patience = max_epochs, patience
        self.k1, self.k2 = k1, k2
        self.best_epoch = -1
        self.log: list[dict] = []
        self.scaler: tuple | None = None  # fit on the training stream's train rows, then frozen

    def _setup(self, data) -> None:
        m = data.meta
        self.ts = m["ts"]
        self.n_nodes = int(max(m["src"].max(), m["dst"].max())) + 1
        if self.scaler is None:
            self.scaler = _fit_scaler(data.X, data.split.train)
        attr = _apply_scaler(data.X, self.scaler)
        self.attr = torch.as_tensor(attr, device=DEVICE)
        self.src = torch.as_tensor(np.asarray(m["src"], dtype=np.int64), device=DEVICE)
        self.dst = torch.as_tensor(np.asarray(m["dst"], dtype=np.int64), device=DEVICE)
        self.ts_t = torch.as_tensor(self.ts, dtype=torch.float32, device=DEVICE)
        t0, t1 = self.ts.min(), self.ts.max()
        starts = np.arange(t0 - t0 % self.chunk, t1 + 1, self.chunk)
        self.bounds = np.append(np.searchsorted(self.ts, starts), len(self.ts))
        self.starts = starts

    def _chunk_batches(self, mask: np.ndarray):
        """(chunk start, window lo, window hi, target indices) for chunks with rows in mask.

        The window is [t - W, t): strictly before the chunk, so targets never see
        each other or anything later.
        """
        for k, t in enumerate(self.starts):
            a, b = self.bounds[k], self.bounds[k + 1]
            if a == b:
                continue
            tgt = np.nonzero(mask[a:b])[0] + a
            if tgt.size == 0:
                continue
            lo = int(np.searchsorted(self.ts, t - self.window))
            yield t, lo, a, tgt

    def _sample(self, lo: int, hi: int, tg: torch.Tensor) -> torch.Tensor:
        """Global ids of the sampled window edges around the targets' endpoints."""
        win_src, win_dst = self.src[lo:hi], self.dst[lo:hi]
        n0 = torch.unique(torch.cat([self.src[tg], self.dst[tg]]))
        e1, nb1 = recent_incident(win_src, win_dst, n0, self.k1)
        n1 = torch.unique(torch.cat([n0, nb1]))
        e2, _ = recent_incident(win_src, win_dst, n1, self.k2)
        return torch.unique(torch.cat([e1, e2])) + lo

    def _forward(self, t, lo, hi, tgt):
        tg = torch.as_tensor(tgt, device=DEVICE)
        idx = self._sample(lo, hi, tg)
        self._last_sub_edges = int(idx.numel())
        deg_in = torch.bincount(self.dst[lo:hi], minlength=self.n_nodes)
        deg_out = torch.bincount(self.src[lo:hi], minlength=self.n_nodes)
        node_x = torch.log1p(torch.stack([deg_in, deg_out], -1).float())
        age = ((t - self.ts_t[idx]) / self.window).unsqueeze(-1)
        e_attr = torch.cat([self.attr[idx], age], -1)
        return self.model(
            node_x, self.src[idx], self.dst[idx], e_attr, self.src[tg], self.dst[tg], self.attr[tg]
        )

    @torch.no_grad()
    def _score(self, mask: np.ndarray) -> np.ndarray:
        self.model.eval()
        out = np.zeros(len(self.ts), dtype=np.float32)
        for t, lo, hi, tgt in self._chunk_batches(mask):
            out[tgt] = torch.sigmoid(self._forward(t, lo, hi, tgt)).float().cpu().numpy()
        return out

    def fit_graph(self, data) -> IBMEdgeGNN:
        _seed(self.seed)
        self.scaler = None
        self._setup(data)
        y = torch.as_tensor(data.y, dtype=torch.float32, device=DEVICE)
        self.model = EdgeGNN(data.X.shape[1], self.hidden, self.layers).to(DEVICE)
        opt = torch.optim.AdamW(self.model.parameters(), lr=self.lr, weight_decay=1e-4)
        loss_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(self.pos_weight, device=DEVICE))
        batches = list(self._chunk_batches(data.split.train))
        rng = np.random.default_rng(self.seed)
        best, best_state, bad = -1.0, None, 0
        for epoch in range(self.max_epochs):
            t_start = time.perf_counter()
            self.model.train()
            total = 0.0
            for i in rng.permutation(len(batches)):
                t, lo, hi, tgt = batches[i]
                opt.zero_grad()
                logits = self._forward(t, lo, hi, tgt)
                loss = loss_fn(logits, y[torch.as_tensor(tgt, device=DEVICE)])
                loss.backward()
                nn.utils.clip_grad_norm_(self.model.parameters(), 1.0)
                opt.step()
                total += loss.item()
            s = self._score(data.split.val)
            score = _pr_auc(data.y[data.split.val], s[data.split.val])
            self.log.append(
                {
                    "epoch": epoch,
                    "loss": total / len(batches),
                    "val_pr_auc": score,
                    "seconds": round(time.perf_counter() - t_start, 1),
                }
            )
            print(
                f"    epoch {epoch} loss {total / len(batches):.4f} val PR-AUC {score:.4f} "
                f"({self.log[-1]['seconds']}s)",
                flush=True,
            )
            if score > best:
                best, best_state, bad, self.best_epoch = (
                    score,
                    copy.deepcopy(self.model.state_dict()),
                    0,
                    epoch,
                )
            else:
                bad += 1
                if bad >= self.patience:
                    break
        self.model.load_state_dict(best_state)
        return self

    def predict_graph(self, data) -> np.ndarray:
        """Score val + test of ``data``, which may be another stream (e.g. LI-Small)."""
        self._setup(data)
        return self._score(data.split.val | data.split.test)
