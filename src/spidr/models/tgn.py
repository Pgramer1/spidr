"""R3 temporal GNN: TGN (Rossi et al., 2020) for causal edge classification on IBM AML.

The stream is processed in chronological batches of transfers. For batch k:

1. read node memories, applying each node's pending message (its latest earlier event)
   on the fly, so the GRU and message function get gradients from this batch's loss;
2. embed the endpoints with a TransformerConv over their most recent earlier neighbours;
3. classify each transfer from [z_src, z_dst, edge features];
4. only then commit: endpoints' memories absorb their pending messages, batch k becomes
   the new pending messages, and batch k joins the neighbour store.

So batch k's scores depend on transfers before batch k only. Memory is reset before
training and carried through validation into test, as a deployed system would run.

The memory is vectorised (pending message = one edge id per node, 'last' aggregation)
instead of PyG's ``TGNMemory``, whose per-node Python dict loops are too slow for
500k accounts and 5M events. Neighbours come from PyG's ``LastNeighborLoader``.
"""

from __future__ import annotations

import copy
import time

import numpy as np
import torch
from torch import nn
from torch_geometric.nn import TransformerConv
from torch_geometric.nn.models.tgn import LastNeighborLoader, TimeEncoder

from spidr.models.gnn_static import DEVICE, _apply_scaler, _fit_scaler, _pr_auc, _seed

HOUR = 3600.0


class TGNNet(nn.Module):
    def __init__(
        self,
        n_nodes: int,
        d_edge: int,
        memory_dim: int = 100,
        time_dim: int = 32,
        emb_dim: int = 100,
        heads: int = 2,
    ):
        super().__init__()
        self.n_nodes, self.memory_dim = n_nodes, memory_dim
        self.time_enc = TimeEncoder(time_dim)
        d_msg = 2 * memory_dim + d_edge + time_dim + 1  # +1: was this node the sender?
        self.msg = nn.Sequential(
            nn.Linear(d_msg, memory_dim), nn.ReLU(), nn.Linear(memory_dim, memory_dim)
        )
        self.gru = nn.GRUCell(memory_dim, memory_dim)
        self.conv = TransformerConv(
            memory_dim, emb_dim // heads, heads=heads, dropout=0.1, edge_dim=d_edge + time_dim + 1
        )
        self.target_in = nn.Linear(d_edge, emb_dim)
        self.head = nn.Sequential(nn.Linear(3 * emb_dim, emb_dim), nn.ReLU(), nn.Linear(emb_dim, 1))
        self.register_buffer("memory", torch.zeros(n_nodes, memory_dim))
        self.register_buffer("last_update", torch.zeros(n_nodes))
        self.register_buffer("pend_e", torch.full((n_nodes,), -1, dtype=torch.long))

    def resize(self, n_nodes: int) -> None:
        """New account set (another stream): memory is per account state, not weights."""
        dev = self.memory.device
        self.n_nodes = n_nodes
        self.memory = torch.zeros(n_nodes, self.memory_dim, device=dev)
        self.last_update = torch.zeros(n_nodes, device=dev)
        self.pend_e = torch.full((n_nodes,), -1, dtype=torch.long, device=dev)

    def reset_state(self) -> None:
        self.memory.zero_()
        self.last_update.zero_()
        self.pend_e.fill_(-1)

    def read_memory(self, n_id, src, dst, attr, t_h):
        """Memories of ``n_id`` with pending messages applied (not committed)."""
        e = self.pend_e[n_id]
        has = e >= 0
        mem, lu = self.memory[n_id], self.last_update[n_id]
        if not bool(has.any()):
            return mem, lu
        nh, eh = n_id[has], e[has]
        is_src = (src[eh] == nh).float().unsqueeze(-1)
        other = torch.where(src[eh] == nh, dst[eh], src[eh])
        dt = self.time_enc((t_h[eh] - self.last_update[nh]).unsqueeze(-1))
        m = self.msg(torch.cat([self.memory[nh], self.memory[other], attr[eh], dt, is_src], -1))
        new = self.gru(m, self.memory[nh])
        mem = mem.clone()
        mem[has] = new
        lu = lu.clone()
        lu[has] = t_h[eh]
        return mem, lu

    @torch.no_grad()
    def commit(self, nodes, mem_nodes, lu_nodes, b_src, b_dst, b_eid):
        """After scoring a batch: absorb pending messages, then queue the batch's events."""
        self.memory[nodes] = mem_nodes.detach()
        self.last_update[nodes] = lu_nodes
        self.pend_e[nodes] = -1
        ends = torch.cat([b_src, b_dst])
        eids = torch.cat([b_eid, b_eid])
        latest = torch.full((self.n_nodes,), -1, dtype=torch.long, device=ends.device)
        latest.scatter_reduce_(0, ends, eids, reduce="amax")
        self.pend_e[nodes] = latest[nodes]


class TGN:
    """Harness wrapper (``needs_graph``): chronological training, early stop on val PR-AUC."""

    needs_graph = True

    def __init__(
        self,
        seed: int = 0,
        batch_size: int = 1000,
        memory_dim: int = 100,
        time_dim: int = 32,
        emb_dim: int = 100,
        n_neighbors: int = 10,
        lr: float = 1e-3,
        pos_weight: float = 50.0,
        max_epochs: int = 10,
        patience: int = 3,
    ):
        self.seed, self.batch_size = seed, batch_size
        self.dims = {"memory_dim": memory_dim, "time_dim": time_dim, "emb_dim": emb_dim}
        self.n_neighbors, self.lr, self.pos_weight = n_neighbors, lr, pos_weight
        self.max_epochs, self.patience = max_epochs, patience
        self.best_epoch = -1
        self.log: list[dict] = []
        self.scaler: tuple | None = None  # fit on the training stream's train rows, then frozen

    def _setup(self, data) -> None:
        m = data.meta
        self.n_nodes = int(max(m["src"].max(), m["dst"].max())) + 1
        if self.scaler is None:
            self.scaler = _fit_scaler(data.X, data.split.train)
        self.attr = torch.as_tensor(_apply_scaler(data.X, self.scaler), device=DEVICE)
        self.src = torch.as_tensor(np.asarray(m["src"], dtype=np.int64), device=DEVICE)
        self.dst = torch.as_tensor(np.asarray(m["dst"], dtype=np.int64), device=DEVICE)
        ts = np.asarray(m["ts"], dtype=np.float64)
        self.t_h = torch.as_tensor((ts - ts.min()) / HOUR, dtype=torch.float32, device=DEVICE)
        self.loader = LastNeighborLoader(self.n_nodes, self.n_neighbors, device=DEVICE)

    def _reset(self) -> None:
        self.net.reset_state()
        self.loader.reset_state()

    def _step(self, a: int, b: int):
        """Score events [a, b) from strictly earlier state; returns (logits, commit args)."""
        net = self.net
        eid = torch.arange(a, b, device=DEVICE)
        b_src, b_dst = self.src[a:b], self.dst[a:b]
        ends = torch.cat([b_src, b_dst]).unique()
        n_id, edge_index, e_id = self.loader(ends)  # neighbours from earlier batches only
        mem, lu = net.read_memory(n_id, self.src, self.dst, self.attr, self.t_h)
        t_now = self.t_h[a]
        centre = n_id[edge_index[1]]
        sent = (self.src[e_id] == centre).float().unsqueeze(-1)
        rel = net.time_enc((t_now - self.t_h[e_id]).unsqueeze(-1))
        z = net.conv(mem, edge_index, torch.cat([self.attr[e_id], rel, sent], -1))
        assoc = torch.empty(self.n_nodes, dtype=torch.long, device=DEVICE)
        assoc[n_id] = torch.arange(len(n_id), device=DEVICE)
        logits = net.head(
            torch.cat([z[assoc[b_src]], z[assoc[b_dst]], net.target_in(self.attr[a:b])], -1)
        ).squeeze(-1)
        pos = assoc[ends]
        return logits, (ends, mem[pos], lu[pos], b_src, b_dst, eid)

    def _commit(self, args) -> None:
        self.net.commit(*args)
        self.loader.insert(args[3], args[4])

    def _bounds(self, lo: int, hi: int):
        return [(a, min(a + self.batch_size, hi)) for a in range(lo, hi, self.batch_size)]

    @torch.no_grad()
    def _run_eval(self, lo: int, hi: int, out: np.ndarray) -> None:
        self.net.eval()
        for a, b in self._bounds(lo, hi):
            logits, args = self._step(a, b)
            out[a:b] = torch.sigmoid(logits).cpu().numpy()
            self._commit(args)

    def fit_graph(self, data) -> TGN:
        _seed(self.seed)
        self.scaler = None
        self._setup(data)
        sp = data.split
        train_end = int(np.nonzero(sp.train)[0].max()) + 1
        val_end = int(np.nonzero(sp.val)[0].max()) + 1
        y = torch.as_tensor(data.y, dtype=torch.float32, device=DEVICE)
        is_train = torch.as_tensor(sp.train, device=DEVICE)
        self.net = TGNNet(self.n_nodes, data.X.shape[1], **self.dims).to(DEVICE)
        opt = torch.optim.AdamW(self.net.parameters(), lr=self.lr, weight_decay=1e-4)
        loss_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(self.pos_weight, device=DEVICE))
        best, best_state, bad = -1.0, None, 0
        scores = np.zeros(len(data.y), dtype=np.float32)
        for epoch in range(self.max_epochs):
            t0 = time.perf_counter()
            self._reset()
            self.net.train()
            total, n = 0.0, 0
            for a, b in self._bounds(0, train_end):
                logits, args = self._step(a, b)
                keep = is_train[a:b]
                if bool(keep.any()):
                    loss = loss_fn(logits[keep], y[a:b][keep])
                    opt.zero_grad()
                    loss.backward()
                    nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                    opt.step()
                    total, n = total + loss.item(), n + 1
                self._commit(args)
            self._run_eval(train_end, val_end, scores)  # memory carried on from train
            score = _pr_auc(data.y[sp.val], scores[sp.val])
            self.log.append(
                {
                    "epoch": epoch,
                    "loss": total / max(n, 1),
                    "val_pr_auc": score,
                    "seconds": round(time.perf_counter() - t0, 1),
                }
            )
            print(
                f"    epoch {epoch} loss {total / max(n, 1):.4f} val PR-AUC {score:.4f} "
                f"({self.log[-1]['seconds']}s)",
                flush=True,
            )
            if score > best:
                best, bad, self.best_epoch = score, 0, epoch
                best_state = copy.deepcopy(
                    {
                        k: v
                        for k, v in self.net.state_dict().items()
                        if k not in ("memory", "last_update", "pend_e")
                    }
                )
            else:
                bad += 1
                if bad >= self.patience:
                    break
        self.net.load_state_dict(best_state, strict=False)
        return self

    def predict_graph(self, data) -> np.ndarray:
        """Replay the stream from an empty memory up to the end of test with the best weights."""
        sp = data.split
        end = int(np.nonzero(sp.test)[0].max()) + 1
        out = np.zeros(len(data.y), dtype=np.float32)
        self._setup(data)  # may be another stream (injected rings, LI-Small)
        if self.n_nodes != self.net.n_nodes:
            self.net.resize(self.n_nodes)  # memory is reset below anyway
        self._reset()
        t0 = time.perf_counter()
        self._run_eval(0, end, out)
        torch.cuda.synchronize() if DEVICE.type == "cuda" else None
        self.replay_seconds = time.perf_counter() - t0
        self.us_per_edge = self.replay_seconds / end * 1e6
        return out
