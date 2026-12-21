"""Validation histograms and rolling population stability index for served scores."""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Histogram:
    cuts: list[float]
    counts: list[int]


def histogram(values: np.ndarray, cuts: list[float]) -> np.ndarray:
    """Count values in fixed bins with open tails and a separate non-finite bin."""
    bins = np.searchsorted(cuts, values, side="right")
    bins[~np.isfinite(values)] = len(cuts) + 1
    return np.bincount(bins, minlength=len(cuts) + 2)


def fit_histogram(values: np.ndarray) -> Histogram:
    finite = values[np.isfinite(values)].astype(np.float64)
    cuts = []
    if finite.size:
        lo, hi = float(finite.min()), float(finite.max())
        if lo == hi:
            cuts = [lo, float(np.nextafter(hi, np.inf))]
        else:
            quantiles = np.unique(np.quantile(finite, np.arange(1, 10) / 10))
            cuts = quantiles[quantiles > lo].tolist() or [hi]
    return Histogram(cuts, histogram(values, cuts).tolist())


def psi(reference: np.ndarray, observed: np.ndarray, epsilon: float = 1e-6) -> float:
    """PSI between two count vectors, with smoothing in probability space."""
    expected = reference / reference.sum() + epsilon
    actual = observed / observed.sum() + epsilon
    expected /= expected.sum()
    actual /= actual.sum()
    return float(np.sum((actual - expected) * np.log(actual / expected)))


class DriftMonitor:
    def __init__(
        self,
        references: dict,
        feature_names: list[str],
        window: int,
        warn_at: float,
        drift_at: float,
        alert_threshold: float,
    ):
        if window < 1 or not 0 <= warn_at < drift_at:
            raise ValueError("drift window and PSI thresholds must be positive and ordered")
        self.names = ["score", *(name for name in references if name != "score")]
        self.references = [Histogram(**references[name]) for name in self.names]
        self.indices = [feature_names.index(name) for name in self.names[1:]]
        self.values = np.empty((window, len(self.names)), dtype=np.float32)
        self.offset = self.used = 0
        self.warn_at = warn_at
        self.drift_at = drift_at
        self.alert_threshold = alert_threshold

    def observe(self, score: np.ndarray, features: np.ndarray) -> None:
        values = np.column_stack((score, features[:, self.indices]))[-len(self.values) :]
        n = len(values)
        self.values[(np.arange(n) + self.offset) % len(self.values)] = values
        self.offset = (self.offset + n) % len(self.values)
        self.used = min(self.used + n, len(self.values))

    def report(self) -> dict | None:
        if self.used < len(self.values):
            return None
        features = []
        score_bins = []
        for name, ref, values in zip(self.names, self.references, self.values.T, strict=True):
            counts = histogram(values.astype(np.float64), ref.cuts)
            baseline = np.asarray(ref.counts)
            value = psi(baseline, counts)
            status = "stable"
            if value >= self.drift_at:
                status = "drift"
            elif value >= self.warn_at:
                status = "warning"
            features.append({"name": name, "psi": value, "status": status})
            if name == "score":
                score_bins = [
                    {
                        "upper": upper,
                        "reference_share": reference_share,
                        "window_share": window_share,
                    }
                    for upper, reference_share, window_share in zip(
                        [*ref.cuts, None],
                        (baseline / baseline.sum()).tolist()[:-1],
                        (counts / self.used).tolist()[:-1],
                        strict=True,
                    )
                ]
        score = self.values[:, 0]
        return {
            "available": True,
            "window": self.used,
            "features": features,
            "updated": time.time(),
            "score_mean": float(score.mean()),
            "alert_fraction": float(np.mean(score > self.alert_threshold)),
            "score_bins": score_bins,
            "warn_at": self.warn_at,
            "drift_at": self.drift_at,
        }
