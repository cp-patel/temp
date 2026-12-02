"""Co-load probability and contention ranking (spec Subpart 4 / Requirement 1).

Notation follows docs/03_math_formulation.md:
  A = anchor (service, pod), B = candidate, b = block, t = window.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import ContentionConfig
from .thresholds import wilson_interval

KEY = ["block_id", "a_service_id", "a_pod", "b_service_id", "b_pod"]


def pair_window_table(sf_win: pd.DataFrame, block_win: pd.DataFrame, cfg: ContentionConfig) -> pd.DataFrame:
    """All ordered pairs (A, B), A != B, present in the same (block, window), with Step-1 gates."""
    a = sf_win.rename(columns={"service_id": "a_service_id", "pod": "a_pod", "v": "v_a", "qcs": "qcs_a",
                               "vessel_visit_id": "a_visit", "congestion": "con_a"})
    b = sf_win.rename(columns={"service_id": "b_service_id", "pod": "b_pod", "v": "v_b", "qcs": "qcs_b",
                               "vessel_visit_id": "b_visit", "congestion": "con_b"})
    p = a.merge(b, on=["block_id", "win_start"])
    p = p[(p["a_service_id"] != p["b_service_id"]) | (p["a_pod"] != p["b_pod"])]
    p = p.merge(block_win[["block_id", "win_start", "v_min_win", "total_moves", "background_moves",
                           "congestion_mean", "che_wait_mean_s"]],
                on=["block_id", "win_start"], how="left")
    p["n_qcs_union"] = [len(x | y) for x, y in zip(p["qcs_a"], p["qcs_b"])]
    p["multi_qc"] = p["n_qcs_union"] >= 2
    p["same_vessel"] = p["a_visit"] == p["b_visit"]
    # Step 1 gates
    p["gate_presence"] = (p["v_a"] > 0) & (p["v_b"] > 0)
    pair_vol = p["v_a"] + p["v_b"]
    if cfg.include_background_load:
        # R1: the pair must be a material share of a block that is itself busy
        p["gate_volume"] = (pair_vol >= p["v_min_win"]) | (
            (p["total_moves"] >= p["v_min_win"]) & (pair_vol >= 0.5 * p["v_min_win"]))
    else:
        p["gate_volume"] = pair_vol >= p["v_min_win"]
    p["gate_minor_side"] = np.minimum(p["v_a"], p["v_b"]) >= cfg.min_side_moves
    p["valid"] = p["gate_presence"] & p["gate_volume"] & p["gate_minor_side"]
    return p.reset_index(drop=True)


def _recency_weight(ts: pd.Series, asof: pd.Timestamp, half_life_days: float) -> pd.Series:
    age_days = (asof - ts).dt.total_seconds() / 86400
    return 0.5 ** (age_days.clip(lower=0) / half_life_days)


def _eb_prior(p_hat: pd.Series, n: pd.Series, min_n: int = 5) -> tuple[float, float]:
    """Method-of-moments Beta prior (p0, kappa) for one block. See docs/03 section 4.3."""
    m = n >= min_n
    if m.sum() < 3:
        return float(p_hat.mean() if len(p_hat) else 0.1), 10.0
    ph, nn = p_hat[m], n[m]
    mean = float(ph.mean())
    var_between = float(ph.var(ddof=1) - (ph * (1 - ph) / nn).mean())
    if var_between <= 1e-6:
        return mean, 200.0
    kappa = mean * (1 - mean) / var_between - 1
    return mean, float(np.clip(kappa, 1.0, 200.0))


def score_pairs(pairs: pd.DataFrame, sf_win: pd.DataFrame, cfg: ContentionConfig,
                asof: pd.Timestamp | None = None) -> pd.DataFrame:
    """Aggregate pair windows into ranked contention statistics per (block, A, B)."""
    asof = asof or sf_win["win_start"].max()
    hl = cfg.recency_half_life_days

    # anchor support N_{A,b} (raw and recency-weighted) and per-block baseline presence
    sw = sf_win.copy()
    sw["w"] = _recency_weight(sw["win_start"], asof, hl)
    anchor = sw.groupby(["block_id", "service_id", "pod"]).agg(
        n_anchor_windows=("v", "size"), n_anchor_w=("w", "sum"),
        n_anchor_visits=("vessel_visit_id", "nunique")).reset_index()
    anchor.columns = ["block_id", "a_service_id", "a_pod", "n_anchor_windows", "n_anchor_w", "n_anchor_visits"]
    active = sw.groupby("block_id")["win_start"].nunique().rename("n_block_load_windows")
    pres = (sw[sw["v"] >= cfg.min_side_moves].groupby(["block_id", "service_id", "pod"]).size()
            .rename("n_b_present").reset_index()
            .rename(columns={"service_id": "b_service_id", "pod": "b_pod"}))

    p = pairs.copy()
    p["w"] = _recency_weight(p["win_start"], asof, hl)
    p["vol"] = p["v_a"] + p["v_b"]
    p["minv"] = np.minimum(p["v_a"], p["v_b"])
    v = p[p["valid"]]
    agg_valid = v.groupby(KEY).agg(
        n_co_load_windows=("valid", "size"), n_co_load_w=("w", "sum"),
        total_co_load_moves=("vol", "sum"), sum_min=("minv", "sum"),
        f_multi_qc=("multi_qc", "mean"), con_bar=("congestion_mean", "mean"),
        share_same_vessel=("same_vessel", "mean"), v_min_win_bar=("v_min_win", "mean"),
        n_co_load_visits=("a_visit", "nunique"), last_co_load=("win_start", "max"),
    ).reset_index()
    agg_any = p.groupby(KEY).agg(n_copresent_windows=("valid", "size")).reset_index()
    s = agg_any.merge(agg_valid, on=KEY, how="left").merge(anchor, on=KEY[:3], how="left")
    s = s.merge(pres, on=["block_id", "b_service_id", "b_pod"], how="left").merge(active, on="block_id", how="left")
    fill0 = ["n_co_load_windows", "n_co_load_w", "total_co_load_moves", "sum_min", "n_co_load_visits", "n_b_present"]
    s[fill0] = s[fill0].fillna(0)

    # --- probabilities -------------------------------------------------------
    s["cond_prob"] = s["n_co_load_windows"] / s["n_anchor_windows"]            # spec P(B|A,b)
    s["cond_prob_w"] = s["n_co_load_w"] / s["n_anchor_w"]                       # recency weighted
    s["wilson_lo"], s["wilson_hi"] = wilson_interval(s["n_co_load_windows"], s["n_anchor_windows"], cfg.wilson_z)
    priors = {blk: _eb_prior(g["cond_prob"], g["n_anchor_windows"]) for blk, g in s.groupby("block_id")}
    s["eb_p0"] = s["block_id"].map(lambda k: priors[k][0])
    s["eb_kappa"] = s["block_id"].map(lambda k: priors[k][1])
    s["cond_prob_eb"] = (s["n_co_load_w"] + s["eb_kappa"] * s["eb_p0"]) / (s["n_anchor_w"] + s["eb_kappa"])
    s["p_b_baseline"] = s["n_b_present"] / s["n_block_load_windows"]
    s["lift"] = s["cond_prob"] / s["p_b_baseline"].replace(0, np.nan)

    # --- score components -------------------------------------------------------
    tot = s["total_co_load_moves"].replace(0, np.nan)
    s["balance"] = (2 * s["sum_min"] / tot).fillna(0)
    s["v_bar"] = s["total_co_load_moves"] / s["n_co_load_windows"].clip(lower=1)
    s["v_ref"] = cfg.v_ref_multiplier * s["v_min_win_bar"]
    s["vol_factor"] = np.minimum(1.0, s["v_bar"] / s["v_ref"]).fillna(0)
    s["f_multi_qc"] = s["f_multi_qc"].fillna(0)
    s["con_bar"] = s["con_bar"].fillna(1.0)
    s["traffic_mult_spec"] = (1 + cfg.multi_qc_beta * s["f_multi_qc"]) * s["con_bar"]
    con_tilde = np.clip(s["con_bar"], 0, cfg.congestion_cap) / cfg.congestion_cap   # R5: bounded
    s["traffic_mult"] = (1 + cfg.multi_qc_beta * s["f_multi_qc"]) * (0.5 + 0.5 * con_tilde)
    lam = cfg.balance_lambda
    s["contention_score_spec"] = s["cond_prob"] * s["balance"] ** lam * s["vol_factor"] * s["traffic_mult_spec"]
    s["contention_score"] = (s["cond_prob_eb"] * s["balance"] ** lam * s["vol_factor"] * s["traffic_mult"]
                             / (1 + cfg.multi_qc_beta))                          # in [0, 1]

    # --- eligibility (spec Step 2 + R3 vessel-visit floor) ---------------------
    s["fail_anchor"] = s["n_anchor_windows"] < cfg.min_anchor_windows
    s["fail_pair"] = s["n_co_load_windows"] < cfg.min_pair_windows
    s["fail_visits"] = s["n_co_load_visits"] < cfg.min_pair_vessel_visits
    s["fail_volume"] = s["total_co_load_moves"] < cfg.min_total_co_load_moves
    s["is_eligible"] = ~(s["fail_anchor"] | s["fail_pair"] | s["fail_visits"] | s["fail_volume"])

    # --- deterministic ranking -----------------------------------------------
    s = s.sort_values(
        ["block_id", "a_service_id", "a_pod", "is_eligible", "contention_score", "cond_prob",
         "total_co_load_moves", "b_service_id", "b_pod"],
        ascending=[True, True, True, False, False, False, False, True, True], kind="mergesort")
    s["contention_rank"] = s.groupby(KEY[:3]).cumcount() + 1
    return s.reset_index(drop=True)


def explain_pair(scores: pd.DataFrame, block_id: str, anchor: tuple[str, str], cand: tuple[str, str]) -> pd.Series:
    """Planner-facing breakdown of one (block, A, B) row (spec Subtask 5.3)."""
    m = ((scores["block_id"] == block_id) & (scores["a_service_id"] == anchor[0]) & (scores["a_pod"] == anchor[1])
         & (scores["b_service_id"] == cand[0]) & (scores["b_pod"] == cand[1]))
    cols = ["contention_rank", "is_eligible", "fail_anchor", "fail_pair", "fail_visits", "fail_volume",
            "n_anchor_windows", "n_co_load_windows", "n_co_load_visits", "total_co_load_moves",
            "cond_prob", "cond_prob_eb", "wilson_lo", "lift", "balance", "vol_factor", "f_multi_qc",
            "con_bar", "share_same_vessel", "contention_score"]
    return scores.loc[m, cols].iloc[0]
