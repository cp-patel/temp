"""Property and regression tests (spec Subtask 6.1). Run: PYTHONPATH=src pytest -q"""
import numpy as np
import pandas as pd
import pytest

from coload.config import ContentionConfig
from coload.data import generate_synthetic_tc1
from coload.scoring import pair_window_table, score_pairs
from coload.thresholds import fit_hinge, n_required, rho_star, v_min_win, wilson_interval
from coload.windows import block_window_table, clean_moves, sf_window_table


@pytest.fixture(scope="module")
def scored():
    d = generate_synthetic_tc1(n_weeks=4, seed=11)
    cfg = ContentionConfig()
    clean, _ = clean_moves(d["moves"])
    bw = block_window_table(clean, d["blocks"], d["weather"], cfg)
    sw = sf_window_table(clean, cfg)
    pw = pair_window_table(sw, bw, cfg)
    return cfg, sw, pw, score_pairs(pw, sw, cfg)


def test_probabilities_bounded(scored):
    _, _, _, s = scored
    for c in ["cond_prob", "cond_prob_w", "cond_prob_eb", "wilson_lo", "wilson_hi", "balance", "vol_factor", "contention_score"]:
        assert s[c].between(0, 1 + 1e-9).all(), c
    assert (s["wilson_lo"] <= s["cond_prob"] + 1e-9).all()


def test_valid_windows_respect_gates(scored):
    cfg, _, pw, _ = scored
    v = pw[pw["valid"]]
    assert (np.minimum(v["v_a"], v["v_b"]) >= cfg.min_side_moves).all()
    assert ((v["v_a"] > 0) & (v["v_b"] > 0)).all()


def test_ranking_is_deterministic(scored):
    cfg, sw, pw, s = scored
    s2 = score_pairs(pw.sample(frac=1, random_state=1), sw.sample(frac=1, random_state=2), cfg)
    key = ["block_id", "a_service_id", "a_pod", "b_service_id", "b_pod", "contention_rank"]
    pd.testing.assert_frame_equal(s[key].reset_index(drop=True), s2[key].reset_index(drop=True))


def test_ranks_contiguous(scored):
    _, _, _, s = scored
    for _, g in s.groupby(["block_id", "a_service_id", "a_pod"]):
        assert list(g["contention_rank"]) == list(range(1, len(g) + 1))


def test_wilson_zero_volume():
    lo, hi = wilson_interval(np.array([0, 0, 5]), np.array([0, 10, 5]))
    assert lo[0] == 0 and hi[0] == 1          # no data -> no information
    assert lo[1] == 0 and 0 < hi[1] < 0.4
    assert hi[2] == 1 and lo[2] > 0.5


def test_hinge_recovers_known_knee():
    rng = np.random.default_rng(0)
    x = rng.uniform(0, 30, 4000)
    y = 60 + 2 * x + 40 * np.clip(x - 12, 0, None) + rng.normal(0, 5, x.size)
    assert abs(fit_hinge(x, y, np.arange(3, 25, 0.5))["tau"] - 12) <= 0.5


def test_threshold_helpers():
    assert rho_star(4.0) == pytest.approx(0.5)
    assert rho_star(6.25) == pytest.approx(0.6)
    assert float(v_min_win(4.0, 0.5, 6.0)) == 6.0      # floor wins
    assert float(v_min_win(20.0, 0.5, 6.0)) == 10.0
    assert n_required(0.2) == 25
