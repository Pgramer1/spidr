import numpy as np
import pytest

from spidr.eval.cost import CostModel, cost_summary


def test_cost_hand_computed():
    cm = CostModel(review_cost_usd=10, loss_rate=1.0)
    y = [1, 1, 0, 0]
    s = [0.9, 0.2, 0.8, 0.1]
    a = [1000, 500, 50, 50]
    # threshold 0.5 flags txns 0 and 2: misses 500, two alerts
    assert cm.cost(y, s, a, 0.5) == 500 + 2 * 10
    assert cm.cost(y, s, a, np.inf) == 1500  # flag nothing


def test_best_threshold_is_optimal():
    rng = np.random.default_rng(0)
    y = (rng.random(3000) < 0.05).astype(int)
    s = rng.normal(size=3000) + 1.5 * y
    a = rng.lognormal(6, 1, size=3000)
    cm = CostModel()
    t = cm.best_threshold(y, s, a)
    best = cm.cost(y, s, a, t)
    for cand in [np.inf, -np.inf, *np.quantile(s, np.linspace(0, 1, 300))]:
        assert cm.cost(y, s, a, cand) >= best - 1e-6


def test_flag_none_when_reviews_too_expensive():
    cm = CostModel(review_cost_usd=1e9)
    assert cm.best_threshold([1, 0], [0.9, 0.1], [100, 100]) == np.inf


def test_cost_summary_keys():
    out = cost_summary([1, 0], [0.9, 0.1], [100, 5], [1, 0], [0.95, 0.2], [100, 5])
    assert out["test_cost_usd"] == pytest.approx(25.0)
    assert out["test_cost_flag_none_usd"] == 100


def test_loss_cap_limits_missed_amounts():
    cm = CostModel(review_cost_usd=0, loss_cap_usd=100)
    assert cm.cost([1, 1], [0.1, 0.1], [1e9, 50], 0.5) == 150
