import numpy as np
import pytest

from spidr.data.splits import Split, chronological_split, elliptic_split


def test_elliptic_split_ranges():
    ts = np.arange(1, 50)
    sp = elliptic_split(ts)
    assert ts[sp.train].max() == 29 and ts[sp.val].min() == 30 and ts[sp.val].max() == 34
    assert ts[sp.test].min() == 35 and (sp.train | sp.val | sp.test).all()


def test_chronological_split_is_out_of_time():
    rng = np.random.default_rng(1)
    ts = rng.integers(0, 500, size=10_000)  # many ties
    sp = chronological_split(ts)
    assert ts[sp.train].max() < ts[sp.val].min()
    assert ts[sp.val].max() < ts[sp.test].min()
    assert (sp.train | sp.val | sp.test).all()
    sizes = sp.sizes()
    assert abs(sizes["train"] / ts.size - 0.6) < 0.01


def test_ties_never_straddle_a_cut():
    ts = np.array([1, 1, 1, 1, 1, 2, 2, 2, 2, 2])
    sp = chronological_split(ts, (0.5, 0.3, 0.2))
    for t in (1, 2):
        groups = {name for name in ("train", "val", "test") if getattr(sp, name)[ts == t].any()}
        assert len(groups) == 1


def test_overlapping_masks_rejected():
    a = np.array([True, False])
    with pytest.raises(ValueError):
        Split(train=a, val=a, test=~a)
