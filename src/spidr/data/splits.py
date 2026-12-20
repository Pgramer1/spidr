"""Out-of-time splits. Random splits leak future information in temporal graphs."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Split:
    train: np.ndarray  # boolean masks, same length as the input
    val: np.ndarray
    test: np.ndarray

    def __post_init__(self) -> None:
        overlap = (self.train & self.val) | (self.train & self.test) | (self.val & self.test)
        if overlap.any():
            raise ValueError("split masks overlap")

    def sizes(self) -> dict[str, int]:
        return {k: int(getattr(self, k).sum()) for k in ("train", "val", "test")}


def elliptic_split(
    time_step: np.ndarray, val_start: int = 30, test_start: int = 35
) -> Split:
    """Standard Weber et al. split: steps 1-34 train, 35-49 test.

    Validation (for thresholds / early stopping) is carved from the end of the
    training range: steps ``val_start``..``test_start-1``.
    """
    ts = np.asarray(time_step)
    return Split(train=ts < val_start, val=(ts >= val_start) & (ts < test_start),
                 test=ts >= test_start)


def chronological_split(
    timestamps: np.ndarray, fractions: tuple[float, float, float] = (0.6, 0.2, 0.2)
) -> Split:
    """Split by time so every train event precedes every val event, etc.

    Cut points fall on timestamp boundaries: events sharing a timestamp always
    land in the same split (ties go to the later split).
    """
    if not np.isclose(sum(fractions), 1.0):
        raise ValueError("fractions must sum to 1")
    ts = np.asarray(timestamps)
    if ts.size == 0:
        raise ValueError("empty timestamps")
    sorted_ts = np.sort(ts, kind="mergesort")
    n = ts.size
    t1 = sorted_ts[min(int(np.floor(fractions[0] * n)), n - 1)]
    t2 = sorted_ts[min(int(np.floor((fractions[0] + fractions[1]) * n)), n - 1)]
    return Split(train=ts < t1, val=(ts >= t1) & (ts < t2), test=ts >= t2)
