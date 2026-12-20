"""Expected cost of classification errors, in dollars.

cost(t) = sum(amount_usd of missed laundering transfers) * loss_rate
        + (number of alerts) * review_cost_usd

The defaults are assumptions, so state them wherever the numbers are reported.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class CostModel:
    review_cost_usd: float = 25.0  # analyst time per alert
    loss_rate: float = 1.0  # fraction of a missed laundered amount that is lost

    def cost(self, y, scores, amounts, threshold: float) -> float:
        y, s, a = _arrays(y, scores, amounts)
        flagged = s > threshold
        missed = (y == 1) & ~flagged
        return float(a[missed].sum() * self.loss_rate + flagged.sum() * self.review_cost_usd)

    def best_threshold(self, y, scores, amounts) -> float:
        """Threshold minimising cost (flag ``score > t``). Fit on validation only."""
        y, s, a = _arrays(y, scores, amounts)
        order = np.argsort(-s, kind="mergesort")
        s_sorted = s[order]
        fraud_amt = np.where(y[order] == 1, a[order], 0.0)
        # Flagging the top k: cost = (total fraud - flagged fraud) * loss + k * review.
        total = fraud_amt.sum() * self.loss_rate
        k = np.arange(1, s.size + 1)
        cost_top_k = total - np.cumsum(fraud_amt) * self.loss_rate + k * self.review_cost_usd
        last_of_run = np.r_[s_sorted[1:] != s_sorted[:-1], True]  # only cut between distinct scores
        candidates = np.r_[total, cost_top_k[last_of_run]]  # index 0 = flag nothing
        i = int(np.argmin(candidates))
        if i == 0:
            return float(np.inf)
        cut = s_sorted[last_of_run][i - 1]
        return float(np.nextafter(cut, -np.inf))  # flag exactly scores >= cut


def _arrays(y, scores, amounts):
    y = np.asarray(y).astype(int).ravel()
    s = np.asarray(scores, dtype=float).ravel()
    a = np.asarray(amounts, dtype=float).ravel()
    if not (y.shape == s.shape == a.shape):
        raise ValueError("y, scores and amounts must have the same shape")
    return y, s, a


def cost_summary(y_val, s_val, a_val, y_test, s_test, a_test, cm: CostModel | None = None) -> dict:
    """Cost-optimal threshold from validation, applied to test, plus the reference policies."""
    cm = cm or CostModel()
    t = cm.best_threshold(y_val, s_val, a_val)
    return {
        "test_cost_usd": cm.cost(y_test, s_test, a_test, t),
        "test_cost_flag_none_usd": cm.cost(y_test, s_test, a_test, np.inf),
        "test_alerts_at_cost_threshold": int((np.asarray(s_test) > t).sum()),
    }
