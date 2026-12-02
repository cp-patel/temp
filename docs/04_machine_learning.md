# 04 · Machine learning layer

The spec is a transparent frequency model. ML is added only where it replaces a hand-set number with something learned and testable, or where it lets the system look **forward** (before vessels arrive). Each component lists: question, features, target, model, validation, plot, pitfalls.

Implemented: ML-1, ML-2, ML-3 (`src/coload/ml.py`, notebook 04). Proposed: ML-4, ML-5, ML-6.

## General rules for TC1

- **Always split by time**, never randomly. Weekly services repeat, so a random split leaks the same call into train and test.
- **History features are computed on an earlier period** than the labels (three-way split: history | train | test).
- **Wind-stop windows** are excluded from delay training (or modelled as a separate regime).
- Report every model against a **simple baseline** (volume-bin median, base rate, history-only probability). If ML does not beat it on TC1 data, keep the simple model.

## ML-1 · Block delay model (implemented)

**Question.** How does delay in a block-window depend on load, mix and equipment?

**Features.** `total_moves, load_moves, background_moves, active_cranes, n_rtg_assigned, n_sf_groups, n_qcs, n_vessels, hour, dow, wind_kn, post_stop_backlog` (+ `shift`, `ramadan` when available). `rho` is deliberately left out because it is a deterministic function of `total_moves` and `active_cranes`.

**Target.** `che_wait_mean_s` (alternatives: `itt_cycle_mean_s`, `qc_delay_rate`).

**Model.** Gradient-boosted trees (`HistGradientBoostingRegressor`), two heads:
- mean: squared error $\sum_i (y_i-\hat f(x_i))^2$
- P90: pinball loss $\sum_i \max\{q(y_i-\hat f),\ (q-1)(y_i-\hat f)\}$ with $q=0.9$

**Monotone constraints** encode physics: $\partial \hat f/\partial(\text{moves})\ge0$, $\partial\hat f/\partial(\text{cranes})\le0$. This keeps partial-dependence curves interpretable and stops the model from learning artefacts such as "more moves, less delay" caused by selection.

**Data-driven knee.** Partial dependence $\bar f(v)=\frac1n\sum_i\hat f(v,x_{i,-v})$ over `total_moves`, per active-RTG count. Compare with the hinge $\hat\tau$ from docs/03 §3.2.

**Validation.** Train on the first 9 weeks, test on the last 3. MAE vs a volume-bin median baseline (synthetic result: 49 s baseline vs about 30 s GBM). Permutation importance on test.

**Plots.** Permutation importance bar; PD curves (mean and P90) per RTG count.

**Pitfalls.** Partial dependence assumes you can vary volume independently of the other features. Check with ICE curves or accumulated local effects (ALE) if features are strongly correlated.

## ML-2 · Counterfactual pair impact and score v2 (implemented)

**Question.** How many seconds of delay does B's presence add when it co-loads with A?

**Method.** For each valid co-load window, build $x_t\setminus B$ by removing $v_{B,b,t}$ from the volume features and one group from `n_sf_groups`:
$$\Delta D_t=\hat f(x_t)-\hat f(x_t\setminus B),\qquad \mathbb E[\Delta D\mid A,B,b]\approx\frac1{N_{A\cap B}}\sum_{t\in W^{valid}}\Delta D_t$$
$$S_2=P_{smooth}(B\mid A,b)\cdot\mathbb E[\Delta D]\quad[\text{seconds per anchor window}]$$

**Plot.** Scatter of spec score vs $S_2$ (synthetic Spearman about 0.92: the hand score is a decent proxy, but $S_2$ reorders the top). Table of top pairs by $S_2$.

**Pitfall.** This is **attribution, not causation**. Confounding (busy days have both more co-loads and more delay for other reasons) inflates $\Delta D$. The shadow-mode backtest (docs/06) is the causal check.

## ML-3 · Pre-arrival co-load forecaster (implemented)

**Question.** 24 to 48 h before the calls, will groups A and B co-load in block b?

**Unit.** (block, A's call, B's call) where both have boxes stacked in $b$ and the berth windows overlap or are within 12 h.

**Label.** At least one valid co-load window between those two calls in that block.

**Features (all known before arrival).**

| Feature | Meaning |
|---|---|
| `same_vessel`, `same_service` | Same call / same loop |
| `berth_overlap_h`, `eta_gap_h` | Planned berth overlap and ETA gap |
| `log_vol_a`, `log_vol_b`, `vol_ratio` | Planned boxes in block (yard inventory at T-24 h) |
| `rotation_gap` | Distance in POD rotation (same vessel only); adjacent PODs are often loaded together |
| `n_qc_a`, `n_qc_b` | Planned crane split |
| `n_rtg_assigned` | Block equipment |
| `wind_kn_mean` | Forecast wind at berthing (use the forecast, not the observation) |
| `hist_cond_prob_eb`, `hist_lift`, `hist_n_anchor_windows` | From the scoring engine, computed on the history period only |

**Model.** `HistGradientBoostingClassifier`, log loss $-\sum_i[y_i\log\hat p_i+(1-y_i)\log(1-\hat p_i)]$.

**Validation (synthetic numbers).**

| Model | ROC-AUC | PR-AUC | Brier |
|---|---|---|---|
| base rate | 0.50 | 0.25 | 0.19 |
| history only ($P_{smooth}$) | about 0.80 | about 0.63 | 0.17 |
| GBM forecaster | about 0.96 | about 0.90 | 0.08 |

Synthetic data is cleaner than reality; expect lower numbers on TC1. The comparison against "history only" is what matters.

**Plots.** ROC, precision-recall, reliability diagram, permutation importance.

**Calibration.** If the reliability curve bends away from the diagonal, fit isotonic regression on a validation fold. Probabilities feed an optimiser, so calibration matters more than AUC. Brier score $\frac1n\sum(\hat p_i-y_i)^2$ is the headline metric.

**Why it matters.** The spec ranks pairs from the past. Yard allocation decides **where to stack before the load**. ML-3 gives the allocation engine call-specific probabilities, which also become the $W$ matrix for RL (docs/05).

## ML-4 · Learned score weights (proposed)

Turn the log-linear form of the spec score into a fitted model. For each eligible $(A,B,b)$ with realised delay contribution $y$ (e.g. ML-2 impact or observed excess wait in co-load windows vs A-alone windows):
$$\log\mathbb E[y]=\beta_0+\beta_P\log P+\beta_{Bal}\log\mathrm{Bal}+\beta_V\log\mathrm{Vol}+\beta_{qc}f_{multi\text{-}qc}+\beta_c\log\overline{Con}$$
fitted as a Poisson or Gamma GLM. $\hat\beta_{Bal}$ is the data's estimate of $\lambda$; $\hat\beta_{qc}$ replaces the hand-set $0.35$. Alternative: learning-to-rank (LambdaMART) with NDCG@5 per (block, anchor), using realised delay as relevance.

## ML-5 · Graph view: separation classes (partly in notebook 03)

Build a weighted graph with SF groups as nodes and $W_{gg'}$ as edge weights.
- **Community detection** (modularity) gives groups that collide with each other; spreading each community across different blocks is a cheap allocation heuristic.
- **Node embeddings** (spectral or node2vec) give each SF group a vector usable as a feature in ML-3 and as state in RL, which helps cold-start for new services (a new loop calling the same PODs inherits neighbours' embeddings).

## ML-6 · Drift and anomaly monitoring (proposed)

- Population stability index on the score distribution: $\mathrm{PSI}=\sum_k (a_k-e_k)\ln(a_k/e_k)$ over score bins; alert above 0.2.
- Rank stability (Kendall $\tau$ between consecutive 4-week rankings, notebook 03 §7); alert below 0.6.
- Isolation forest on block-window features to catch data breaks (a block that suddenly reports zero RTG ids, etc.).

## Cold start (new service or new block)

1. Back off from (service, POD) to (POD) or (service) priors in the EB step: $p_0$ taken from the parent level.
2. Use ML-3 with history features set to the parent-level values.
3. Use ML-5 embeddings of similar groups (same POD on other loops).
