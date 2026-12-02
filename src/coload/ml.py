"""Machine-learning layer (docs/04_machine_learning.md).

ML-1  Block delay model      : window features -> delay, gives a data-driven knee and pair impacts.
ML-2  Counterfactual impact  : E[delay increase caused by B's moves | A and B co-load] per pair.
ML-3  Co-load forecaster     : pre-arrival probability that A and B co-load in block b on the next calls.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.inspection import partial_dependence

from .config import ContentionConfig

WINDOW_FEATURES = [
    "total_moves", "load_moves", "background_moves", "active_cranes", "n_rtg_assigned",
    "n_sf_groups", "n_qcs", "n_vessels", "hour", "dow", "wind_kn", "post_stop_backlog",
]


def window_training_frame(block_win: pd.DataFrame, target: str = "che_wait_mean_s",
                          exclude_wind_stop: bool = True) -> tuple[pd.DataFrame, pd.Series]:
    df = block_win.dropna(subset=[target]).copy()
    if exclude_wind_stop and "is_wind_stop" in df:
        df = df[~df["is_wind_stop"]]          # delays during a stop are weather, not volume
    df["post_stop_backlog"] = df["post_stop_backlog"].astype(int)
    # rho = total_moves / M_cap is left out on purpose: it is a deterministic function of
    # total_moves and active_cranes, and keeping both breaks partial-dependence readings.
    return df[WINDOW_FEATURES].astype(float), df[target]


def fit_delay_models(X: pd.DataFrame, y: pd.Series, seed: int = 0) -> dict[str, HistGradientBoostingRegressor]:
    """Mean model + P90 quantile model. Monotone in volume features (physics prior)."""
    mono = [1 if c in ("total_moves", "load_moves", "background_moves", "n_sf_groups", "n_qcs") else
            (-1 if c in ("active_cranes", "n_rtg_assigned") else 0) for c in X.columns]
    common = dict(max_iter=300, learning_rate=0.06, max_leaf_nodes=31, min_samples_leaf=40,
                  monotonic_cst=mono, random_state=seed)
    return {
        "mean": HistGradientBoostingRegressor(loss="squared_error", **common).fit(X, y),
        "p90": HistGradientBoostingRegressor(loss="quantile", quantile=0.9, **common).fit(X, y),
    }


def pd_curve(model, X: pd.DataFrame, feature: str, grid: np.ndarray) -> np.ndarray:
    res = partial_dependence(model, X, [feature], custom_values={feature: grid}, kind="average")
    return res["average"][0]


def counterfactual_pair_impact(model, block_win: pd.DataFrame, pairs: pd.DataFrame,
                               cfg: ContentionConfig) -> pd.DataFrame:
    """For each valid pair-window, predicted delay with and without B's moves.

    impact = f(x_t) - f(x_t without B). Averaged per (block, A, B). Observational,
    not causal: read it as 'how much delay the model attributes to B being there'.
    """
    v = pairs[pairs["valid"]].merge(block_win, on=["block_id", "win_start"], how="left", suffixes=("", "_bw"))
    v["post_stop_backlog"] = v["post_stop_backlog"].fillna(False).astype(int)
    x_full = v[WINDOW_FEATURES].astype(float)
    x_wo = x_full.copy()
    x_wo["total_moves"] = (x_full["total_moves"] - v["v_b"]).clip(lower=0)
    x_wo["load_moves"] = (x_full["load_moves"] - v["v_b"]).clip(lower=0)
    x_wo["n_sf_groups"] = (x_full["n_sf_groups"] - 1).clip(lower=1)
    v["delay_full"] = model.predict(x_full)
    v["delay_without_b"] = model.predict(x_wo)
    v["impact_s"] = v["delay_full"] - v["delay_without_b"]
    key = ["block_id", "a_service_id", "a_pod", "b_service_id", "b_pod"]
    return v.groupby(key).agg(impact_s_mean=("impact_s", "mean"), impact_s_p90=("impact_s", lambda s: s.quantile(.9)),
                              n_impact_windows=("impact_s", "size")).reset_index()


# --------------------------------------------------------------------------
# ML-3 co-load forecaster
# --------------------------------------------------------------------------
FORECAST_FEATURES = [
    "same_vessel", "same_service", "berth_overlap_h", "eta_gap_h", "log_vol_a", "log_vol_b", "vol_ratio",
    "rotation_gap", "n_qc_a", "n_qc_b", "n_rtg_assigned", "wind_kn_mean",
    "hist_cond_prob_eb", "hist_lift", "hist_n_anchor_windows",
]


def planned_volumes(moves: pd.DataFrame, vessel_visits: pd.DataFrame, noise_sd: float = 0.15,
                    seed: int = 0) -> pd.DataFrame:
    """Per (block, service, pod, visit) planned load volume.

    In production this comes from the yard inventory + load list ~24h before the call
    (what is actually stacked for that visit in each block). Here: actual counts + noise.
    """
    rng = np.random.default_rng(seed)
    load = moves[moves["move_category"].isin(["LOAD", "TS_LOAD"])]
    g = load.groupby(["block_id", "service_id", "pod", "vessel_visit_id"]).size().rename("vol_actual").reset_index()
    g["vol_planned"] = np.maximum(1, np.round(g["vol_actual"] * rng.lognormal(0, noise_sd, len(g))))
    return g.merge(vessel_visits[["vessel_visit_id", "atb", "atd", "n_qc", "pod_rotation"]], on="vessel_visit_id")


def build_forecast_dataset(plan: pd.DataFrame, pairs: pd.DataFrame, blocks: pd.DataFrame,
                           weather: pd.DataFrame, max_gap_h: float = 12.0) -> pd.DataFrame:
    """Candidate rows = (block, A-visit, B-visit) whose berth windows overlap or are within max_gap_h."""
    a = plan.add_prefix("a_").rename(columns={"a_block_id": "block_id"})
    b = plan.add_prefix("b_").rename(columns={"b_block_id": "block_id"})
    c = a.merge(b, on="block_id")
    c = c[(c["a_service_id"] != c["b_service_id"]) | (c["a_pod"] != c["b_pod"])]
    start = np.maximum(c["a_atb"], c["b_atb"])
    end = np.minimum(c["a_atd"], c["b_atd"])
    c["berth_overlap_h"] = ((end - start).dt.total_seconds() / 3600).clip(lower=0)
    c["eta_gap_h"] = (c["b_atb"] - c["a_atb"]).dt.total_seconds().abs() / 3600
    gap = ((start - end).dt.total_seconds() / 3600).clip(lower=0)
    c = c[gap <= max_gap_h].copy()
    c["same_vessel"] = (c["a_vessel_visit_id"] == c["b_vessel_visit_id"]).astype(int)
    c["same_service"] = (c["a_service_id"] == c["b_service_id"]).astype(int)
    c["log_vol_a"] = np.log1p(c["a_vol_planned"])
    c["log_vol_b"] = np.log1p(c["b_vol_planned"])
    c["vol_ratio"] = np.minimum(c["a_vol_planned"], c["b_vol_planned"]) / np.maximum(c["a_vol_planned"], c["b_vol_planned"])

    def rot_gap(r):
        if not r["same_vessel"]:
            return -1
        rot = r["a_pod_rotation"].split(",")
        return abs(rot.index(r["a_pod"]) - rot.index(r["b_pod"]))
    c["rotation_gap"] = c.apply(rot_gap, axis=1)
    c["n_qc_a"], c["n_qc_b"] = c["a_n_qc"], c["b_n_qc"]
    c = c.merge(blocks[["block_id", "n_rtg_assigned"]], on="block_id", how="left")
    w = weather.set_index("ts")["wind_kn"]
    c["wind_kn_mean"] = w.reindex(c["a_atb"].dt.floor("h")).to_numpy()     # use the forecast in production

    # label: at least one VALID co-load window between exactly these two visits in this block
    lab = (pairs[pairs["valid"]].groupby(["block_id", "a_service_id", "a_pod", "b_service_id", "b_pod",
                                          "a_visit", "b_visit"]).size().rename("n_valid").reset_index()
           .rename(columns={"a_visit": "a_vessel_visit_id", "b_visit": "b_vessel_visit_id"}))
    c = c.merge(lab, on=["block_id", "a_service_id", "a_pod", "b_service_id", "b_pod",
                         "a_vessel_visit_id", "b_vessel_visit_id"], how="left")
    c["label"] = (c["n_valid"].fillna(0) > 0).astype(int)
    c["t_ref"] = np.minimum(c["a_atb"], c["b_atb"])
    return c.reset_index(drop=True)


def attach_history(cands: pd.DataFrame, hist_scores: pd.DataFrame) -> pd.DataFrame:
    """Join statistics computed ONLY on an earlier period (no leakage)."""
    h = hist_scores[["block_id", "a_service_id", "a_pod", "b_service_id", "b_pod",
                     "cond_prob_eb", "lift", "n_anchor_windows"]].rename(columns={
        "cond_prob_eb": "hist_cond_prob_eb", "lift": "hist_lift", "n_anchor_windows": "hist_n_anchor_windows"})
    out = cands.merge(h, on=["block_id", "a_service_id", "a_pod", "b_service_id", "b_pod"], how="left")
    return out.fillna({"hist_cond_prob_eb": 0.0, "hist_lift": 0.0, "hist_n_anchor_windows": 0})


def fit_forecaster(X: pd.DataFrame, y: pd.Series, seed: int = 0) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_leaf_nodes=15,
                                          min_samples_leaf=20, l2_regularization=1.0,
                                          random_state=seed).fit(X, y)
