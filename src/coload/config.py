"""Central parameter set for the TC1 co-load contention project.

Every number here is a STARTING VALUE. Notebooks 02 and 03 are where you
calibrate them on TC1 history; write the calibrated values back here.
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class EquipmentProfile:
    """Productivity model for one yard equipment class (TC1 yard: RTG)."""
    name: str = "RTG"
    c_move_per_hr: float = 22.0      # C_move(e): single crane baseline, moves/hr (spec range 20-24)
    gamma_theta: float = 0.72        # gamma(K) = K**theta ; theta=0.72 gives gamma(2)=1.65 (spec)
    alpha: float = 0.50              # utilisation trigger alpha_e, calibrated at the delay knee
    v_floor: float = 6.0             # V_floor: static minimum per-window volume


@dataclass(frozen=True)
class ContentionConfig:
    # Step 1: window and gates
    window_minutes: int = 30         # Delta t
    min_side_moves: int = 2          # m_min,side
    include_background_load: bool = True   # discharge/housekeeping consume RTG capacity (refinement R1)

    # Step 2: historical support
    min_anchor_windows: int = 10     # N_min,anchor (see docs/03 section 4.2 for the sample-size argument)
    min_pair_windows: int = 3        # N_min,pair
    min_pair_vessel_visits: int = 2  # refinement R3: windows inside one call are correlated
    min_total_co_load_moves: int = 15  # V_min,total
    recency_half_life_days: float = 28.0   # recency decay half-life (about 4 weekly rotations)
    wilson_z: float = 1.64           # one-sided 95% lower bound

    # Step 3: scoring
    balance_lambda: float = 0.5      # lambda
    multi_qc_beta: float = 0.35      # beta_qc
    v_ref_multiplier: float = 1.5    # V_ref,b = 1.5 * V_min,win
    congestion_cap: float = 2.0      # refinement R5: bounds the congestion multiplier

    equipment: EquipmentProfile = field(default_factory=EquipmentProfile)


LOAD_CATEGORIES = ("LOAD", "TS_LOAD")              # flows (a) and (d)
BACKGROUND_CATEGORIES = ("DSCH", "TS_DSCH", "SHIFT", "RECV", "DLVR")  # consume RTG time, not scored
