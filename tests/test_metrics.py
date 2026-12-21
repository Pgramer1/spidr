import numpy as np
import pytest
from sklearn.metrics import average_precision_score, f1_score

from spidr.eval import metrics as m


@pytest.fixture
def scored():
    rng = np.random.default_rng(0)
    y = (rng.random(5000) < 0.03).astype(int)
    s = rng.normal(size=5000) + 2.0 * y
    return y, s


def test_pr_auc_matches_sklearn(scored):
    y, s = scored
    assert m.pr_auc(y, s) == pytest.approx(average_precision_score(y, s))


@pytest.mark.parametrize("fpr", [0.1, 0.01, 0.001])
def test_threshold_respects_fpr(scored, fpr):
    y, s = scored
    t = m.threshold_at_fpr(y, s, fpr)
    assert m.fpr_at_threshold(y, s, t) <= fpr
    # and it is the loosest such threshold: one step lower would exceed the budget
    neg = np.sort(s[y == 0])[::-1]
    k = int(np.floor(fpr * neg.size))
    assert (neg > t).sum() == k


def test_threshold_handles_ties():
    y = np.array([0, 0, 0, 0, 1])
    s = np.array([0.5, 0.5, 0.5, 0.1, 0.9])
    t = m.threshold_at_fpr(y, s, 0.5)  # can't flag 2 of 3 tied negatives without the third
    assert m.fpr_at_threshold(y, s, t) <= 0.5


def test_recall_at_fpr_perfect_separation():
    y = np.array([0] * 100 + [1] * 10)
    s = np.r_[np.zeros(100), np.ones(10)]
    assert m.recall_at_fpr(y, s, 0.0) == 1.0


def test_best_f1_threshold_is_optimal(scored):
    y, s = scored
    t = m.best_f1_threshold(y, s)
    best = m.minority_f1(y, s, t)
    for cand in np.quantile(s, np.linspace(0.5, 0.999, 200)):
        assert f1_score(y, (s > cand).astype(int), zero_division=0) <= best + 1e-12


def test_rejects_unknown_labels():
    with pytest.raises(ValueError):
        m.pr_auc([0, 1, -1], [0.1, 0.2, 0.3])


def test_ring_recall_and_patterns():
    attempts = [None, "a", "a", "b", "b", "c", None]
    flagged = [True, False, True, False, False, True, False]
    out = m.ring_recall(attempts, flagged, pattern_of={"a": "CYCLE", "b": "CYCLE", "c": "FAN-IN"})
    assert out["all"] == pytest.approx(2 / 3)
    assert out["CYCLE"] == 0.5 and out["FAN-IN"] == 1.0
    assert m.ring_recall(attempts, flagged, min_flagged=2)["all"] == 0.0


def test_time_to_detection():
    attempts = ["a", "a", "a", "b", "b"]
    ts = [10, 12, 15, 20, 21]
    flagged = [False, False, True, False, False]
    ttd = m.time_to_detection(attempts, ts, flagged)
    assert ttd["a"] == 5 and ttd["b"] == np.inf


def test_summarize_keys(scored):
    y, s = scored
    out = m.summarize(y[:2500], s[:2500], y[2500:], s[2500:])
    assert {"test_pr_auc", "test_recall@fpr0.01", "test_f1"} <= out.keys()
    assert out["test_realised_fpr@0.01"] < 0.03


def test_roc_recall_is_immune_to_a_val_test_score_shift(scored):
    # Same ranking quality on test, but every test score shifted up: the val threshold
    # now flags far more than 1% of test negatives, and its recall is inflated by that.
    # The ROC point reads the test curve at exactly 1% FPR, so it doesn't move.
    y, s = scored
    base = m.summarize(y[:2500], s[:2500], y[2500:], s[2500:])
    shifted = m.summarize(y[:2500], s[:2500], y[2500:], s[2500:] + 1.0)
    assert shifted["test_realised_fpr@0.01"] > 0.05
    assert shifted["test_recall@fpr0.01"] > base["test_recall@fpr0.01"]
    assert shifted["test_roc_recall@fpr0.01"] == base["test_roc_recall@fpr0.01"]
    assert base["test_roc_recall@fpr0.01"] == m.recall_at_fpr(y[2500:], s[2500:], 0.01)
