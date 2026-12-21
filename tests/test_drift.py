from dataclasses import asdict
from math import log

import numpy as np
import pytest

from spidr.monitoring.drift import DriftMonitor, fit_histogram, histogram, psi


def test_psi_matches_hand_calculation():
    expected = np.array([50, 50])
    actual = np.array([75, 25])
    assert psi(expected, expected) == 0
    assert psi(expected, actual) == pytest.approx(0.25 * log(3), rel=1e-5)
    assert psi(expected, np.array([100, 0])) > psi(expected, actual)


def test_constant_reference_keeps_both_tails_and_missing_values():
    ref = fit_histogram(np.ones(5))
    assert ref.counts == [0, 5, 0, 0]
    counts = histogram(np.array([0, 1, 1, 2, np.nan]), ref.cuts)
    assert counts.tolist() == [1, 2, 1, 1]


def test_monitor_uses_only_the_latest_full_window():
    baseline = np.array([0.1, 0.1, 0.9, 0.9], dtype=np.float32)
    constant = np.zeros(4)
    refs = {
        "score": asdict(fit_histogram(baseline)),
        "feature": asdict(fit_histogram(constant)),
    }
    monitor = DriftMonitor(refs, ["ignored", "feature"], 4, 0.1, 0.25, 0.5)
    monitor.observe(baseline[:2], np.zeros((2, 2)))
    assert monitor.report() is None
    monitor.observe(baseline[2:], np.zeros((2, 2)))
    report = monitor.report()
    assert report["window"] == 4
    assert report["alert_fraction"] == 0.5
    assert [f["status"] for f in report["features"]] == ["stable", "stable"]
    assert sum(b["window_share"] for b in report["score_bins"]) == 1

    monitor.observe(np.ones(6), np.ones((6, 2)))
    monitor.observe(np.array([0.0]), np.zeros((1, 2)))
    report = monitor.report()
    assert monitor.values.shape == (4, 2)
    assert report["window"] == 4
    assert report["score_mean"] == report["alert_fraction"] == 0.75
    assert [f["status"] for f in report["features"]] == ["drift", "drift"]
