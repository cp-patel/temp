# TC1 Block Co-Load Contention (Tanger Med, Morocco)

A small, runnable project that refines the *Block-Level Co-Load Contention & Volume Threshold Specification* for **TC1 at Tanger Med** (APM Terminals, 800 m quay, RTG yard, transshipment hub).

It answers two questions for every yard block:

1. **Requirement 1:** for an anchor stacking-factor group $A=(\text{service},\text{POD})$, which other groups $B$ are most likely to be loaded from the same block at the same time, and how harmful is that?
2. **Requirement 2:** how much simultaneous volume is "enough" to count as contention for TC1's RTG blocks, and how much history is needed before trusting a pair?

It then adds **machine learning** (delay model, expected-delay score, pre-arrival co-load forecaster) and **reinforcement learning** (contention-aware yard block allocation, threshold bandit, QC staggering).

## Reading order

| # | File | What you get |
|---|---|---|
| 1 | [docs/01_tc1_context_and_scope.md](docs/01_tc1_context_and_scope.md) | TC1 facts (with sources), what they imply, assumptions to confirm, refined flow scope |
| 2 | [docs/02_data_features.md](docs/02_data_features.md) | Exactly which fields to pull, per step; category mapping; data-quality checks |
| 3 | [docs/03_math_formulation.md](docs/03_math_formulation.md) | Full maths: capacity, queueing-based threshold, knee regression, Wilson / empirical-Bayes support, scoring, optimisation link |
| 4 | [docs/04_machine_learning.md](docs/04_machine_learning.md) | ML-1 to ML-6 with features, targets, validation, pitfalls |
| 5 | [docs/05_reinforcement_learning.md](docs/05_reinforcement_learning.md) | RL-1 bandit, RL-2 yard allocation MDP, RL-3 QC staggering, simulator, off-policy evaluation |
| 6 | [docs/06_analysis_plan_validation_serving.md](docs/06_analysis_plan_validation_serving.md) | Step-by-step analysis plan, every plot and the decision it drives, backtesting, monitoring, serving schema |

## Notebooks (run in order)

| Notebook | Step | Key plots |
|---|---|---|
| `notebooks/01_data_audit_and_eda.ipynb` | Data audit | move mix, load heatmap, berth concurrency with wind stops, block-volume ECDF, pick-to-load lag |
| `notebooks/02_volume_threshold_calibration.ipynb` | Requirement 2 | delay vs volume, hinge knee + bootstrap, Kingman cross-check, eligibility sensitivity |
| `notebooks/03_coload_probability_and_ranking.ipynb` | Requirement 1 | funnel plot, EB shrinkage, ranked candidates with CIs, contention matrix, lift quadrant, rank stability, co-load graph |
| `notebooks/04_ml_delay_model_and_coload_forecast.ipynb` | ML | importance, partial-dependence knee, score v1 vs v2, ROC / PR / calibration |
| `notebooks/05_rl_yard_allocation_sandbox.ipynb` | RL | training curve vs baselines, held-out cost, allocation heatmaps |

All notebooks run end to end on a **synthetic TC1-like dataset** (`src/coload/data.py`) so you can see every output before you have data access. To switch to real data, change one line in the setup cell:

```python
data = load_tc1_data("files", path="data/tc1_extract")   # moves / blocks / vessel_visits / weather as parquet or csv
```

## Quickstart

```bash
pip install -r requirements.txt
```

```bash
PYTHONPATH=src pytest -q tests
```

```bash
jupyter lab notebooks/
```

## Project layout

```
src/coload/
  config.py      parameters (all starting values, calibrate in notebooks 02-03)
  data.py        schema contract, validation, file loader, synthetic TC1 generator
  windows.py     cleaning, quarantine, block-window and SF-window tables
  thresholds.py  capacity, volume gate, queueing knee, hinge regression, Wilson, sample size
  scoring.py     pair windows, gates, support, EB smoothing, lift, scores, ranking, explain_pair
  ml.py          delay model, counterfactual impact, co-load forecaster
  rl.py          yard allocation environment, baselines, REINFORCE policy
  viz.py         shared plot style
tests/test_core.py   property and regression tests
```

## What changed versus the original spec

| Tag | Refinement | Why it matters at TC1 |
|---|---|---|
| R1 | Background work (discharge, housekeeping, gate) counts in block utilisation | Same RTGs serve the arriving mother vessel and the departing feeder |
| R2 | Hopping windows to avoid boundary misses (documented, not yet coded) | Bursts split across two 30-min windows |
| R3 | Minimum number of distinct vessel calls per pair | Windows inside one call are correlated; window counts overstate evidence |
| R4 | Wilson lower bound / EB posterior for ranking | Spec default of 10 anchor windows gives about ±0.31 uncertainty |
| R5 | Bounded traffic multiplier | Congestion ratio explodes after wind stops; spec score was not actually bounded |
| R6 | Lift vs block baseline | Separates "always there" groups from true co-scheduling |
| R7 | Same-vessel vs cross-vessel decomposition | Routes a pair to QC sequencing or to yard allocation |
| R8 | Wind-stop regime handling | Strait of Gibraltar wind stops; backlog after a stop is the riskiest period |
| R9 | Knee identification guard | Second RTG is deployed only when busy, which biases the 2-RTG knee |
| R10 | Expected-delay score $S_2=P\cdot\mathbb E[\Delta D]$ | Score in seconds, usable by optimisers |

## Status and limits

- Results shown in the notebooks come from **synthetic data**. They demonstrate the method and the plots, not TC1 performance.
- TC1 equipment counts, shift roster and wind-stop thresholds are not public; they are parameters (see docs/01 §4).
- ML-2 impacts are attributions, not causal effects; the historical replay and shadow mode (docs/06) are the causal checks.
- The RL environment is a toy; production RL needs the TC1 simulator described in docs/05.
