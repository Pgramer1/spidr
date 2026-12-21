"""Evaluation metrics for imbalanced, temporal fraud detection.

Thresholds are always chosen on validation data (``threshold_at_fpr`` /
``best_f1_threshold``) and then applied to test data. Never tune on test.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Hashable, Sequence

import numpy as np
from sklearn.metrics import average_precision_score, f1_score


def _as_arrays(y_true, scores) -> tuple[np.ndarray, np.ndarray]:
    y = np.asarray(y_true).astype(int).ravel()
    s = np.asarray(scores, dtype=float).ravel()
    if y.shape != s.shape:
        raise ValueError(f"shape mismatch: y {y.shape} vs scores {s.shape}")
    if not np.isin(y, (0, 1)).all():
        raise ValueError("y_true must be binary 0/1 (drop unknown labels first)")
    return y, s


def pr_auc(y_true, scores) -> float:
    """Area under the precision-recall curve (average precision)."""
    y, s = _as_arrays(y_true, scores)
    return float(average_precision_score(y, s))


def threshold_at_fpr(y_true, scores, max_fpr: float) -> float:
    """Smallest threshold t such that flagging ``score > t`` keeps FPR <= max_fpr.

    Conservative under ties: tied negatives are never split, so the realised
    FPR can be below ``max_fpr`` but never above it.
    """
    y, s = _as_arrays(y_true, scores)
    neg = np.sort(s[y == 0])[::-1]
    if neg.size == 0:
        raise ValueError("need at least one negative to set an FPR threshold")
    allowed_fp = int(np.floor(max_fpr * neg.size))
    if allowed_fp >= neg.size:
        return -np.inf
    return float(neg[allowed_fp])


def recall_at_threshold(y_true, scores, threshold: float) -> float:
    y, s = _as_arrays(y_true, scores)
    pos = y == 1
    if not pos.any():
        return float("nan")
    return float((s[pos] > threshold).mean())


def fpr_at_threshold(y_true, scores, threshold: float) -> float:
    y, s = _as_arrays(y_true, scores)
    neg = y == 0
    return float((s[neg] > threshold).mean())


def recall_at_fpr(y_true, scores, max_fpr: float) -> float:
    """Recall when the threshold is set (on the same data) to hit ``max_fpr``.

    Use this for reporting curves. For a deployable number, compute the
    threshold on validation with ``threshold_at_fpr`` and apply it to test.
    """
    t = threshold_at_fpr(y_true, scores, max_fpr)
    return recall_at_threshold(y_true, scores, t)


def best_f1_threshold(y_true, scores) -> float:
    """Threshold maximising minority-class F1 (flag ``score > t``). Fit on validation."""
    y, s = _as_arrays(y_true, scores)
    order = np.argsort(-s, kind="mergesort")
    s_sorted, y_sorted = s[order], y[order]
    tp = np.cumsum(y_sorted)
    fp = np.cumsum(1 - y_sorted)
    n_pos = y.sum()
    # Only evaluate cut points between distinct scores.
    last_of_run = np.r_[s_sorted[1:] != s_sorted[:-1], True]
    tp, fp, cut_scores = tp[last_of_run], fp[last_of_run], s_sorted[last_of_run]
    f1 = 2 * tp / np.maximum(tp + fp + n_pos, 1)
    i = int(np.argmax(f1))
    # Flag exactly scores >= cut_scores[i]: the threshold sits just below the cut.
    return float(np.nextafter(cut_scores[i], -np.inf))


def minority_f1(y_true, scores, threshold: float) -> float:
    y, s = _as_arrays(y_true, scores)
    return float(f1_score(y, (s > threshold).astype(int), zero_division=0))


def ring_recall(
    attempt_ids: Sequence[Hashable | None],
    flagged: Sequence[bool],
    pattern_of: dict[Hashable, str] | None = None,
    min_flagged: int = 1,
) -> dict[str, float]:
    """Fraction of laundering attempts (rings) with >= ``min_flagged`` flagged transactions.

    ``attempt_ids[i]`` is the ring that transaction ``i`` belongs to (None if it
    belongs to none). Returns ``{"all": r, "<pattern>": r, ...}``.
    """
    if len(attempt_ids) != len(flagged):
        raise ValueError("attempt_ids and flagged must have the same length")
    hits: dict[Hashable, int] = defaultdict(int)
    for a, f in zip(attempt_ids, flagged, strict=True):
        if a is None:
            continue
        hits[a] += int(bool(f))
    if not hits:
        return {"all": float("nan")}
    caught = {a: n >= min_flagged for a, n in hits.items()}
    out = {"all": float(np.mean(list(caught.values())))}
    if pattern_of:
        by_pattern: dict[str, list[bool]] = defaultdict(list)
        for a, c in caught.items():
            by_pattern[pattern_of.get(a, "UNKNOWN")].append(c)
        out.update({p: float(np.mean(v)) for p, v in sorted(by_pattern.items())})
    return out


def time_to_detection(
    attempt_ids: Sequence[Hashable | None],
    timestamps: Sequence[float],
    flagged: Sequence[bool],
) -> dict[Hashable, float]:
    """Per ring: time from its first transaction to its first flagged one.

    Rings never flagged map to ``inf``. Units follow ``timestamps``.
    """
    first_seen: dict[Hashable, float] = {}
    first_flag: dict[Hashable, float] = {}
    for a, t, f in zip(attempt_ids, timestamps, flagged, strict=True):
        if a is None:
            continue
        first_seen[a] = min(first_seen.get(a, np.inf), t)
        if f:
            first_flag[a] = min(first_flag.get(a, np.inf), t)
    return {a: first_flag.get(a, np.inf) - t0 for a, t0 in first_seen.items()}


def latency_summary(latencies_ms: Sequence[float]) -> dict[str, float]:
    lat = np.asarray(latencies_ms, dtype=float)
    if lat.size == 0:
        return {"n": 0}
    p50, p95, p99 = np.percentile(lat, [50, 95, 99])
    return {
        "n": int(lat.size),
        "p50": float(p50),
        "p95": float(p95),
        "p99": float(p99),
        "max": float(lat.max()),
    }


def summarize(y_val, s_val, y_test, s_test, fprs: Sequence[float] = (0.01, 0.001)) -> dict:
    """Standard report: thresholds fit on validation, everything measured on test.

    ``test_recall@fpr{f}`` is the deployable number: the threshold comes from validation,
    so its realised test FPR (``test_realised_fpr@{f}``) can drift well away from ``f``,
    differently per model. To compare *rankings* across models at the same FPR, use
    ``test_roc_recall@fpr{f}``: the test ROC curve read at FPR ``f``. It is a summary of
    the test scores like PR-AUC; nothing is selected or deployed with it.
    """
    out: dict[str, float] = {"test_pr_auc": pr_auc(y_test, s_test)}
    for f in fprs:
        t = threshold_at_fpr(y_val, s_val, f)
        out[f"test_recall@fpr{f:g}"] = recall_at_threshold(y_test, s_test, t)
        out[f"test_realised_fpr@{f:g}"] = fpr_at_threshold(y_test, s_test, t)
        out[f"test_roc_recall@fpr{f:g}"] = recall_at_fpr(y_test, s_test, f)
    t_f1 = best_f1_threshold(y_val, s_val)
    out["test_f1"] = minority_f1(y_test, s_test, t_f1)
    out["val_pr_auc"] = pr_auc(y_val, s_val)
    return out
