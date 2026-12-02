"""Cleaning and window aggregation (spec Subparts 1 and 2)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import BACKGROUND_CATEGORIES, LOAD_CATEGORIES, ContentionConfig
from .thresholds import m_cap, v_min_win


def clean_moves(moves: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (clean, quarantine). Quarantine keeps the reason so it can be monitored."""
    df = moves.copy()
    reason = pd.Series("", index=df.index, dtype=object)
    reason[df["move_id"].duplicated(keep="first")] += "duplicate_move_id;"
    reason[df["block_id"].isna()] += "null_block;"
    reason[df["yard_pick_ts"].isna()] += "null_pick_ts;"
    is_load = df["move_category"].isin(LOAD_CATEGORIES)
    reason[is_load & (df["service_id"].isna() | df["pod"].isna())] += "load_without_sf_key;"
    lag = (df["qc_load_ts"] - df["yard_pick_ts"]).dt.total_seconds()
    reason[is_load & (lag < 0)] += "load_before_pick;"
    reason[~df["move_category"].isin(LOAD_CATEGORIES + BACKGROUND_CATEGORIES)] += "unknown_category;"
    bad = reason != ""
    quarantine = df[bad].assign(quarantine_reason=reason[bad])
    return df[~bad].reset_index(drop=True), quarantine.reset_index(drop=True)


def add_window(df: pd.DataFrame, minutes: int, ts_col: str = "yard_pick_ts") -> pd.DataFrame:
    out = df.copy()
    out["win_start"] = out[ts_col].dt.floor(f"{minutes}min")
    return out


def shift_of(ts: pd.Series) -> pd.Series:
    """Assumed 3 x 8h shifts (07-15, 15-23, 23-07). Replace with TC1's real roster."""
    h = ts.dt.hour
    return np.select([(h >= 7) & (h < 15), (h >= 15) & (h < 23)], ["S1_day", "S2_evening"], "S3_night")


def block_window_table(moves: pd.DataFrame, blocks: pd.DataFrame, weather: pd.DataFrame | None,
                       cfg: ContentionConfig) -> pd.DataFrame:
    """One row per (block, window) with ALL moves (load + background).

    This is the denominator of congestion: RTG time is consumed by discharge,
    housekeeping and gate moves too (refinement R1).
    """
    df = add_window(moves, cfg.window_minutes)
    df["is_load"] = df["move_category"].isin(LOAD_CATEGORIES)
    df["sf_key"] = np.where(df["is_load"], df["service_id"].astype(str) + "|" + df["pod"].astype(str), None)
    g = df.groupby(["block_id", "win_start"])
    bw = pd.DataFrame({
        "total_moves": g.size(),
        "load_moves": g["is_load"].sum(),
        "active_cranes": g["che_id"].nunique(),
        "n_sf_groups": g["sf_key"].nunique(),
        "n_qcs": g["qc_id"].nunique(),
        "n_vessels": g["vessel_visit_id"].nunique(),
        "che_wait_mean_s": g["che_wait_time_s"].mean(),
        "che_wait_p90_s": g["che_wait_time_s"].quantile(0.9),
        "itt_cycle_mean_s": g["itt_cycle_time_s"].mean(),
        "qc_delay_rate": g["qc_idle_or_delay_flag"].mean(),
        "congestion_mean": g["congestion_ratio"].mean(),
    }).reset_index()
    bw["background_moves"] = bw["total_moves"] - bw["load_moves"]
    bw = bw.merge(blocks[["block_id", "block_equipment_type", "n_rtg_assigned"]], on="block_id", how="left")

    e = cfg.equipment
    bw["active_cranes"] = bw["active_cranes"].clip(lower=1)
    bw["m_cap"] = m_cap(e.c_move_per_hr, bw["active_cranes"], e.gamma_theta, cfg.window_minutes / 60)
    bw["v_min_win"] = v_min_win(bw["m_cap"], e.alpha, e.v_floor)
    bw["rho"] = bw["total_moves"] / bw["m_cap"]           # utilisation of the block in the window

    bw["hour"] = bw["win_start"].dt.hour
    bw["dow"] = bw["win_start"].dt.day_of_week
    bw["shift"] = shift_of(bw["win_start"])
    if weather is not None:
        w = weather.set_index("ts")
        hr = bw["win_start"].dt.floor("h")
        bw["wind_kn"] = w["wind_kn"].reindex(hr).to_numpy()
        bw["is_wind_stop"] = w["is_wind_stop"].reindex(hr).fillna(False).to_numpy().astype(bool)
        # first 6 hours after any wind stop = backlog regime
        stop_hours = w.index[w["is_wind_stop"]]
        last_stop = pd.Series(stop_hours, index=stop_hours).reindex(w.index, method="ffill")
        since = (w.index.to_series() - last_stop).dt.total_seconds() / 3600
        bw["hours_since_wind_stop"] = since.reindex(hr).to_numpy()
        bw["post_stop_backlog"] = bw["hours_since_wind_stop"].between(0.01, 6)
    return bw


def sf_window_table(moves: pd.DataFrame, cfg: ContentionConfig) -> pd.DataFrame:
    """One row per (block, window, service, pod) for LOAD / TS_LOAD only: v_{A,b,t}."""
    df = add_window(moves[moves["move_category"].isin(LOAD_CATEGORIES)], cfg.window_minutes)
    g = df.groupby(["block_id", "win_start", "service_id", "pod"])
    out = pd.DataFrame({
        "v": g.size(),
        "qcs": g["qc_id"].agg(lambda s: frozenset(s.dropna())),
        "vessel_visit_id": g["vessel_visit_id"].agg(lambda s: s.mode().iat[0]),
        "congestion": g["congestion_ratio"].mean(),
    }).reset_index()
    return out
