# 06 · Analysis plan, plots, validation and serving

A step-by-step plan. Each step says which notebook, which features, which plots, and what decision the step produces. Do the steps in order: each one fixes parameters the next one uses.

## Step 1 · Data audit (notebook 01)

**Features:** minimum viable extract (docs/02 §7) + `vessel_visits`, `weather`.

| Plot | What to look for | Decision |
|---|---|---|
| Move-mix bar (scored vs background) | Share of TS_LOAD; size of background work | Confirms category mapping and R1 |
| Day-of-week x hour heatmap of loads | Shift-change dips, weekly peaks | Shift feature; whether $\Delta t$ should align to shifts |
| Berth concurrency step chart with wind-stop shading | How often 2 or 3 vessels are alongside on the 800 m quay; bursts after stops | Size of the cross-vessel problem; R8 |
| ECDF of block-window volume per RTG count | Share of windows that can even reach a gate of 6 / 8 / 10 | Starting $V_{floor}$ |
| SF groups per block + Pareto of group volume | How mixed blocks are; how concentrated volume is | Where contention can exist at all |
| Pick-to-load lag histogram | Typical lag and tails | Window timestamp and $\Delta t$ |

**Exit criteria:** quarantine < 1%, category mapping signed off, window timestamp chosen.

## Step 2 · Threshold calibration (notebook 02)

**Features:** block-window table: `total_moves, load_moves, background_moves, active_cranes, che_wait_time_s, itt_cycle_time_s, is_wind_stop`.

| Plot | What to look for | Decision |
|---|---|---|
| Delay vs total moves (median, IQR, P90), faceted by active RTGs | The bend | Visual knee |
| Hinge SSE profile + bootstrap histogram of $\tau$ | Sharp, single minimum; narrow CI | $\hat\tau$, $\hat\alpha_{e,K}$ with CI |
| Delay vs utilisation with Kingman curve and $\rho^*(\kappa)$ lines | Whether TC1 behaves like a queue; which $\kappa$ matches | Prior for $\alpha$; R9 fallback |
| Sample-size table | $N$ needed for a given precision | $N_{min,anchor}$ |
| Eligibility sensitivity ($\alpha$ x $N_{min,pair}$) | Flat region (robust) vs cliff (fragile) | Final thresholds |

**Extra TC1 analyses to add once real data is in:** facet the knee by season (winter wind vs summer), by shift, and before/after Ramadan; check whether reefer blocks have a different knee.

**Exit criteria:** knee identified (or prior used and flagged) per RTG profile; thresholds written to `config.py`.

## Step 3 · Probability and ranking (notebook 03)

**Features:** `sf_window_table` + block-window table.

| Plot | What to look for | Decision |
|---|---|---|
| Eligibility funnel | Which gate removes most pairs | Gate tuning |
| Funnel plot ($P$ vs $N_{A,b}$ with Wilson band) | Extreme $P$ only at small $N$ = noise | Use EB / Wilson in ranking |
| Raw vs EB-smoothed scatter | Shrinkage strength | $\kappa$ sanity |
| Ranked candidates for one anchor with Wilson error bars | What planners will see | Output format |
| Block contention matrix heatmap | Asymmetry; hot rows | Which anchors need protection |
| Lift vs $P$ quadrant, coloured by same vs cross vessel | Big-neighbour vs true association; which engine owns the pair | R6, R7 routing |
| Rank stability (Kendall $\tau$) over rolling 4-week windows | Stable rankings vs chasing noise | Recency half-life |
| Co-load graph with communities | Clusters of mutually colliding groups | Separation classes for yard allocation |

**Exit criteria:** top-10 pairs per busy block reviewed with a TC1 yard planner ("does this match your experience?").

## Step 4 · ML (notebook 04)

| Plot | Decision |
|---|---|
| Delay-model permutation importance | Which drivers matter at TC1 |
| PD curves (mean, P90) vs volume per RTG count | Data-driven knee; compare with step 2 |
| Score v1 vs score v2 scatter | Whether expected-delay ranking changes the top pairs |
| Forecaster ROC, PR, reliability | Whether pre-arrival forecasting beats history-only; calibration needed? |
| Forecaster importance | Which schedule signals carry the forecast |

## Step 5 · RL sandbox (notebook 05)

| Plot | Decision |
|---|---|
| Training curve vs greedy / nearest lines | Whether learning adds anything over greedy |
| Held-out cost box plots | Size of the gain from using $W$ |
| Block x group allocation heatmaps (nearest vs greedy) | What separation looks like in practice |

## Step 6 · Validation and backtesting (spec Subpart 6)

### 6.1 Unit and property tests (`tests/test_core.py`)
Probability bounds, Wilson behaviour at zero volume, gate consistency, deterministic ranking under row shuffling, contiguous ranks, hinge recovers a known knee.

### 6.2 Historical replay ("would separation have helped?")
1. Freeze scores computed on weeks $1..T$.
2. On weeks $T+1..T+4$, mark every block-window where an eligible top-$k$ pair co-loaded.
3. Compare those windows with matched windows of similar total volume and RTG count without a flagged pair (matching on `total_moves` bin, `active_cranes`, `shift`).

| Metric | Formula / meaning |
|---|---|
| Excess wait in flagged windows | mean $D$ (flagged) minus mean $D$ (matched) |
| Precision@k | share of top-$k$ pairs whose co-load windows show excess wait above a threshold |
| Multi-QC same-block overlap rate | windows with $\ge2$ QCs pulling flagged pairs from one block / all load windows |
| QC productivity | gross moves per QC-hour on calls with vs without flagged collisions |

### 6.3 Shadow mode
Run daily; send rankings to planners without changing plans. Log which flagged pairs actually co-loaded and the delay that followed. After 4 to 8 weeks you have an out-of-sample precision and a calibration check for ML-3.

### 6.4 Monitoring and recalibration triggers

| Signal | Alert |
|---|---|
| Pipeline freshness | last move older than 24 h |
| Quarantine rate | above 1% or doubling week over week |
| Eligibility pass rate | change above 30% week over week |
| Score PSI | above 0.2 |
| Rank stability (Kendall $\tau$) | below 0.6 for 2 consecutive weeks |
| Service network change (new loop, rotation change) | recalibrate and shorten recency half-life temporarily |
| RTG fleet or block layout change | rerun notebook 02 |

## Serving contract (spec Subpart 5)

Daily batch table keyed by `(terminal_id, block_id, anchor_service_id, anchor_pod)`:

| Column | Meaning |
|---|---|
| `cand_service_id`, `cand_pod` | Candidate group |
| `contention_rank` | 1 = most contended |
| `is_eligible` + `fail_*` flags | Why a pair is or is not eligible |
| `cond_prob`, `cond_prob_eb`, `wilson_lo` | Probability with uncertainty |
| `lift` | Association strength vs block baseline |
| `contention_score` (and `score_v2_s` when ML-1 is live) | Ranking scores |
| `share_same_vessel` | Routes the pair: QC sequencing (same vessel) vs yard allocation (cross vessel) |
| `n_anchor_windows`, `n_co_load_windows`, `n_co_load_visits`, `total_co_load_moves` | Support metadata |
| `asof_ts`, `config_version` | Reproducibility |

Planner controls: per-pair pin / exclude (special calls, weather recovery plans), threshold overrides per block, and the `explain_pair` breakdown for any row.
