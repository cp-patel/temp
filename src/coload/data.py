"""Data access for TC1: schema contract, validation and a synthetic TC1-like generator.

Swap `load_tc1_data(source="synthetic")` for `source="files"` once you have
exports from the TOS / data warehouse (parquet or csv). The notebooks only
depend on the column contract in SCHEMA, never on how the data was fetched.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .config import BACKGROUND_CATEGORIES, LOAD_CATEGORIES

# --------------------------------------------------------------------------
# Column contract (see docs/02_data_features.md for meaning and source)
# --------------------------------------------------------------------------
SCHEMA = {
    "moves": {
        "required": [
            "move_id", "unit_id", "move_category", "service_id", "pod", "vessel_visit_id",
            "block_id", "che_id", "qc_id", "yard_pick_ts", "qc_load_ts",
        ],
        "recommended": [
            "bay_id", "block_equipment_type", "qc_work_queue_id", "che_job_start_ts",
            "container_size_type", "is_reefer", "is_dg", "che_wait_time_s",
            "itt_cycle_time_s", "qc_idle_or_delay_flag", "congestion_ratio",
        ],
    },
    "blocks": {
        "required": ["block_id", "block_equipment_type", "n_rtg_assigned"],
        "recommended": ["ground_slots_teu", "max_tiers", "distance_to_quay_m", "x_m"],
    },
    "vessel_visits": {
        "required": ["vessel_visit_id", "service_id", "atb", "atd"],
        "recommended": ["eta", "berth_from_m", "berth_to_m", "n_qc", "pod_rotation"],
    },
    "weather": {
        "required": ["ts", "wind_kn"],
        "recommended": ["gust_kn", "wind_dir", "is_wind_stop"],
    },
}


def validate_schema(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Return one row per (table, column) with presence and null rate."""
    rows = []
    for name, spec in SCHEMA.items():
        df = tables.get(name)
        for level in ("required", "recommended"):
            for col in spec[level]:
                present = df is not None and col in df.columns
                null_rate = float(df[col].isna().mean()) if present and len(df) else np.nan
                rows.append({"table": name, "column": col, "level": level,
                             "present": present, "null_rate": null_rate})
    return pd.DataFrame(rows)


def load_tc1_data(source: str = "synthetic", path: str | Path | None = None, **kwargs) -> dict[str, pd.DataFrame]:
    """Load the four tables. source='files' expects <path>/{moves,blocks,vessel_visits,weather}.parquet|csv."""
    if source == "synthetic":
        return generate_synthetic_tc1(**kwargs)
    if source == "files":
        base = Path(path)
        out = {}
        for name in SCHEMA:
            pq, csv = base / f"{name}.parquet", base / f"{name}.csv"
            if pq.exists():
                out[name] = pd.read_parquet(pq)
            elif csv.exists():
                out[name] = pd.read_csv(csv)
        for name, ts_cols in {"moves": ["yard_pick_ts", "qc_load_ts", "che_job_start_ts"],
                              "vessel_visits": ["eta", "atb", "atd"], "weather": ["ts"]}.items():
            if name in out:
                for c in ts_cols:
                    if c in out[name].columns:
                        out[name][c] = pd.to_datetime(out[name][c])
        return out
    raise ValueError(f"unknown source {source!r}")


def data_quality_report(moves: pd.DataFrame) -> dict[str, float]:
    """Spec Subtask 2.3 checks, expressed as rates so they can be tracked over time."""
    load = moves[moves["move_category"].isin(LOAD_CATEGORIES)]
    lag = (load["qc_load_ts"] - load["yard_pick_ts"]).dt.total_seconds()
    return {
        "n_moves": len(moves),
        "n_load_moves": len(load),
        "null_block_rate": float(load["block_id"].isna().mean()),
        "null_service_rate": float(load["service_id"].isna().mean()),
        "null_pod_rate": float(load["pod"].isna().mean()),
        "duplicate_move_id_rate": float(moves["move_id"].duplicated().mean()),
        "negative_pick_to_load_rate": float((lag < 0).mean()),
        "pick_to_load_over_2h_rate": float((lag > 7200).mean()),
        "unknown_category_rate": float((~moves["move_category"].isin(LOAD_CATEGORIES + BACKGROUND_CATEGORIES)).mean()),
    }


# --------------------------------------------------------------------------
# Synthetic TC1-like generator (for running the notebooks before data access)
# --------------------------------------------------------------------------
def generate_synthetic_tc1(n_weeks: int = 12, n_blocks: int = 18, seed: int = 7,
                           start: str = "2026-01-05") -> dict[str, pd.DataFrame]:
    """Build a small, *plausible* TC1-like world.

    Encoded assumptions (all illustrative, replace with TC1 facts):
    - 800 m quay, at most 3 vessels alongside at once.
    - RTG yard, 1 or 2 RTGs per block, ~22 moves/hr per RTG.
    - Weekly services with 2-5 PODs, each (service, pod) stacked in 1-3 home blocks.
    - A few Strait-of-Gibraltar wind stops that freeze operations and create a backlog.
    """
    rng = np.random.default_rng(seed)
    t0 = pd.Timestamp(start)
    horizon_h = n_weeks * 7 * 24

    # ---- blocks ---------------------------------------------------------
    block_ids = [f"B{i:02d}" for i in range(1, n_blocks + 1)]
    blocks = pd.DataFrame({
        "block_id": block_ids,
        "block_equipment_type": "RTG",
        "n_rtg_assigned": rng.choice([1, 2], size=n_blocks, p=[0.35, 0.65]),
        "ground_slots_teu": rng.integers(180, 260, size=n_blocks),
        "max_tiers": 5,
        "x_m": np.linspace(30, 770, n_blocks).round(0),          # position along the 800 m quay
        "distance_to_quay_m": rng.choice([120, 220, 320], size=n_blocks),
    })

    # ---- weather: hourly wind, Levante (E) / Poniente (W) -----------------
    hours = pd.date_range(t0, periods=horizon_h, freq="h")
    base = 14 + 6 * np.sin(np.arange(horizon_h) / 24 / 3.0) + rng.normal(0, 3, horizon_h)
    wind = np.clip(base, 2, None)
    stops = []
    for _ in range(max(2, n_weeks // 3)):
        s = int(rng.integers(48, horizon_h - 48))
        d = int(rng.integers(6, 30))
        wind[max(0, s - 6):s] += np.linspace(5, 20, min(6, s))
        wind[s:s + d] = rng.uniform(42, 55, size=len(wind[s:s + d]))
        stops.append((hours[s], hours[min(s + d, horizon_h - 1)]))
    weather = pd.DataFrame({
        "ts": hours, "wind_kn": wind.round(1), "gust_kn": (wind * rng.uniform(1.2, 1.4, horizon_h)).round(1),
        "wind_dir": rng.choice(["E", "W"], size=horizon_h, p=[0.55, 0.45]),
    })
    weather["is_wind_stop"] = weather["wind_kn"] >= 40

    def push_out_of_stops(ts: np.ndarray) -> np.ndarray:
        ts = pd.to_datetime(ts)
        out = ts.to_numpy().copy()
        for a, b in stops:
            mask = (ts >= a) & (ts < b)
            if mask.any():  # backlog: work resumes in a burst after the stop
                out[mask] = (b + pd.to_timedelta(rng.exponential(6.0, mask.sum()), unit="h")).to_numpy()
        return out

    # ---- services, PODs and home blocks -----------------------------------
    services = []
    pod_counter = 1
    for k in range(12):
        n_pod = int(rng.integers(2, 6))
        pods = [f"P{pod_counter + j:02d}" for j in range(n_pod)]
        pod_counter += n_pod
        size = rng.choice(["feeder", "mid", "mainline"], p=[0.4, 0.35, 0.25])
        services.append({
            "service_id": f"SVC_{chr(65 + k)}", "pods": pods, "size": size,
            "dow_offset_h": float(rng.uniform(0, 7 * 24)),
            "berth_h": {"feeder": 14, "mid": 22, "mainline": 32}[size],
            "loa_m": {"feeder": 180, "mid": 300, "mainline": 380}[size],
            "n_qc": {"feeder": 2, "mid": 3, "mainline": 5}[size],
            "load_per_pod": {"feeder": 90, "mid": 170, "mainline": 260}[size],
        })
    home = {}
    for s in services:
        for p in s["pods"]:
            nb = int(rng.choice([1, 2, 3], p=[0.3, 0.5, 0.2]))
            n_load_zone = max(4, int(n_blocks * 2 / 3))      # outbound stacks live in a load zone
            centre = rng.integers(0, n_load_zone)
            cand = np.clip(centre + rng.integers(-2, 3, size=nb), 0, n_load_zone - 1)
            bl = sorted({block_ids[c] for c in cand})
            w = rng.dirichlet(np.ones(len(bl)) * 2)
            home[(s["service_id"], p)] = (bl, w)

    # ---- vessel visits with an 800 m quay (max 3 alongside) ---------------
    visits = []
    for wk in range(n_weeks):
        for s in services:
            eta = t0 + pd.Timedelta(hours=wk * 168 + s["dow_offset_h"] + rng.normal(0, 6))
            visits.append({"service_id": s["service_id"], "eta": eta, "svc": s})
    visits.sort(key=lambda v: v["eta"])
    booked: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    vv_rows = []
    for i, v in enumerate(visits):
        s = v["svc"]
        atb = v["eta"]
        dur = pd.Timedelta(hours=s["berth_h"] * rng.uniform(0.85, 1.25))
        while True:   # a new call may overlap at most 2 booked calls -> never more than 3 alongside
            over = [e for (b0, e) in booked if b0 < atb + dur and e > atb]
            if len(over) <= 2:
                break
            atb = min(over) + pd.Timedelta(minutes=30)   # wait for the first departure
        atd = atb + dur
        booked.append((atb, atd))
        berth_from = float(rng.uniform(0, 800 - s["loa_m"]))
        vv_rows.append({
            "vessel_visit_id": f"VV{i:04d}", "service_id": s["service_id"], "eta": v["eta"], "atb": atb,
            "atd": atd, "berth_from_m": round(berth_from), "berth_to_m": round(berth_from + s["loa_m"]),
            "n_qc": s["n_qc"], "pod_rotation": ",".join(s["pods"]), "_svc": s,
        })
    vessel_visits = pd.DataFrame(vv_rows)

    # ---- moves ------------------------------------------------------------
    recs = []
    for vv in vv_rows:
        s = vv["_svc"]
        atb, atd = vv["atb"], vv["atd"]
        dur = (atd - atb).total_seconds() / 3600
        qcs = [f"QC{q:02d}" for q in rng.choice(range(1, 13), size=s["n_qc"], replace=False)]
        # loads: each POD loaded during its own sub-interval of the load phase (stowage order)
        n_pod = len(s["pods"])
        for j, p in enumerate(s["pods"]):
            n = int(rng.poisson(s["load_per_pod"] * rng.uniform(0.6, 1.4)))
            if n == 0:
                continue
            centre = 0.35 + 0.6 * (j + 0.5) / n_pod
            width = rng.uniform(0.35, 0.6)
            frac = np.clip(rng.uniform(centre - width / 2, centre + width / 2, n), 0.3, 1.0)
            ts = atb + pd.to_timedelta(frac * dur, unit="h")
            bl, w = home[(s["service_id"], p)]
            recs.append(pd.DataFrame({
                "move_category": rng.choice(["TS_LOAD", "LOAD"], size=n, p=[0.85, 0.15]),
                "service_id": s["service_id"], "pod": p, "vessel_visit_id": vv["vessel_visit_id"],
                "block_id": rng.choice(bl, size=n, p=w), "qc_id": rng.choice(qcs, size=n),
                "yard_pick_ts": push_out_of_stops(ts.values),
            }))
        # discharge (flow b): consumes RTG capacity in receiving blocks
        n_d = int(rng.poisson(s["load_per_pod"] * n_pod * 0.9))
        frac = rng.uniform(0.0, 0.6, n_d)
        ts = atb + pd.to_timedelta(frac * dur, unit="h")
        recs.append(pd.DataFrame({
            "move_category": "TS_DSCH", "service_id": s["service_id"], "pod": None,
            "vessel_visit_id": vv["vessel_visit_id"],
            "block_id": rng.choice(block_ids, size=n_d), "qc_id": rng.choice(qcs, size=n_d),
            "yard_pick_ts": push_out_of_stops(ts.values),
        }))
    # housekeeping / gate (flow c and hinterland): Poisson background per block
    n_bg = int(horizon_h * n_blocks * 1.2)
    ts = t0 + pd.to_timedelta(rng.uniform(0, horizon_h, n_bg), unit="h")
    recs.append(pd.DataFrame({
        "move_category": rng.choice(["SHIFT", "RECV", "DLVR"], size=n_bg, p=[0.6, 0.2, 0.2]),
        "service_id": None, "pod": None, "vessel_visit_id": None,
        "block_id": rng.choice(block_ids, size=n_bg), "qc_id": None,
        "yard_pick_ts": push_out_of_stops(ts.values),
    }))
    moves = pd.concat(recs, ignore_index=True)
    moves["yard_pick_ts"] = pd.to_datetime(moves["yard_pick_ts"]).dt.floor("s")
    moves = moves.sort_values("yard_pick_ts", kind="stable").reset_index(drop=True)

    # ---- congestion physics per block x 30-min window ---------------------
    moves["_win"] = moves["yard_pick_ts"].dt.floor("30min")
    lam = moves.groupby(["block_id", "_win"]).size().rename("lam").reset_index()
    groups = (moves[moves["pod"].notna()].groupby(["block_id", "_win"])
              .apply(lambda g: g[["service_id", "pod"]].drop_duplicates().shape[0], include_groups=False)
              .rename("n_groups").reset_index())
    lam = lam.merge(groups, on=["block_id", "_win"], how="left").fillna({"n_groups": 0})
    lam = lam.merge(blocks[["block_id", "n_rtg_assigned", "distance_to_quay_m"]], on="block_id")
    lam["K"] = np.where((lam["lam"] > 8) & (lam["n_rtg_assigned"] == 2), 2, 1)
    wind_h = weather.set_index("ts")["wind_kn"]
    lam["wind_kn"] = wind_h.reindex(lam["_win"].dt.floor("h")).to_numpy()
    wind_derate = 1 - 0.015 * np.clip(lam["wind_kn"] - 25, 0, None)
    mu = 22.0 * lam["K"] ** 0.72 * 0.5 * wind_derate
    rho_raw = lam["lam"] / mu
    rho = np.clip(rho_raw, 0, 0.92)
    lam["rho"] = rho_raw
    # Kingman-like delay, linear backlog growth beyond saturation, interference between groups
    base_wait = (75 * (1 + 1.3 * rho / (1 - rho)) + 1800 * np.clip(rho_raw - 0.92, 0, None)
                 + 25 * np.clip(lam["n_groups"] - 1, 0, None) * rho)
    lam["win_wait_s"] = base_wait
    moves = moves.merge(lam[["block_id", "_win", "win_wait_s", "rho", "K", "distance_to_quay_m"]],
                        on=["block_id", "_win"], how="left")
    n = len(moves)
    moves["che_wait_time_s"] = (moves["win_wait_s"] * rng.lognormal(0, 0.35, n)).round(0)
    nominal_itt = 240 + moves["distance_to_quay_m"] / 4.0
    moves["itt_cycle_time_s"] = (nominal_itt + 0.8 * moves["che_wait_time_s"] + rng.normal(0, 40, n)).clip(120).round(0)
    moves["congestion_ratio"] = (moves["itt_cycle_time_s"] / nominal_itt).round(3)
    p_idle = 1 / (1 + np.exp(-(moves["rho"] - 0.85) * 6))
    moves["qc_idle_or_delay_flag"] = (rng.uniform(size=n) < p_idle) & moves["qc_id"].notna()
    moves["che_job_start_ts"] = moves["yard_pick_ts"] - pd.to_timedelta(moves["che_wait_time_s"], unit="s")
    moves["qc_load_ts"] = moves["yard_pick_ts"] + pd.to_timedelta(moves["itt_cycle_time_s"], unit="s")
    moves.loc[~moves["move_category"].isin(LOAD_CATEGORIES), "qc_load_ts"] = pd.NaT
    moves["che_id"] = moves["block_id"] + "_RTG" + np.where(
        (moves["K"] == 2) & (rng.uniform(size=n) < 0.5), "2", "1")
    moves["move_id"] = [f"M{i:07d}" for i in range(n)]
    moves["unit_id"] = [f"UNIT{i:07d}" for i in rng.permutation(n)]
    moves["bay_id"] = moves["block_id"] + "-" + rng.integers(1, 30, n).astype(str).astype(object)
    moves["block_equipment_type"] = "RTG"
    moves["qc_work_queue_id"] = np.where(moves["qc_id"].notna(),
                                         moves["vessel_visit_id"].fillna("") + "_" + moves["qc_id"].fillna(""), None)
    moves["container_size_type"] = rng.choice(["22G1", "45G1", "45R1"], size=n, p=[0.35, 0.55, 0.10])
    moves["is_reefer"] = moves["container_size_type"].eq("45R1")
    moves["is_dg"] = rng.uniform(size=n) < 0.03
    # inject a few realistic data-quality defects so notebook 01 has something to find
    bad = rng.choice(n, size=int(0.002 * n), replace=False)
    moves.loc[bad[: len(bad) // 2], "block_id"] = None
    moves = pd.concat([moves, moves.sample(int(0.001 * n), random_state=seed)], ignore_index=True)

    keep = SCHEMA["moves"]["required"] + SCHEMA["moves"]["recommended"]
    moves = moves[keep]
    vessel_visits = vessel_visits.drop(columns=["_svc"])
    return {"moves": moves, "blocks": blocks, "vessel_visits": vessel_visits,
            "weather": weather, "_truth": {"home_blocks": home, "wind_stops": stops}}
