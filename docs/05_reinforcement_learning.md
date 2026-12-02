# 05 · Reinforcement learning layer

RL fits where decisions are **sequential**, their effects are **delayed**, and the environment is **uncertain**. In this project that is: (RL-1) tuning thresholds online, (RL-2) choosing a block for each arriving stack, (RL-3) ordering QC work queues. The contention scores and ML forecasts become the reward signal and part of the state.

Implemented: a small RL-2 sandbox (`src/coload/rl.py`, notebook 05). Proposed: RL-1, RL-3, the TC1 digital twin.

## Honest starting point

In the sandbox (synthetic TC1-like data, 12 blocks, 36 SF groups):

| Policy | Mean episode cost | vs contention-blind |
|---|---|---|
| random | about 20.2 | about 0% |
| nearest block (contention-blind planner) | about 20.7 | baseline |
| greedy using $W$ | about 9.8 | about 52% lower |
| REINFORCE (linear softmax) | about 9.9 | about 52% lower |

**Reading:** most of the value comes from **using the contention matrix at all**, which needs no RL. RL matches greedy here because the toy reward is immediate and fully known. RL earns its place only once the simulator has delayed, uncertain effects. Start production with greedy plus scores; build RL in parallel against a proper simulator.

## RL-2 · Contention-aware yard block allocation (main formulation)

**Decision epoch.** Each time a group of boxes (a "lot") needs a yard slot: a discharge of TS boxes with a known onward (service, POD), or an export receival.

**State $s_k$.**
- Yard: $x_{bg}$ lots per block and SF group, free capacity per block, reefer/DG slots.
- Arriving lot: group $g$, size, onward call, planned ETB/ETD of the onward call.
- Forecast: ML-3 co-load probabilities for the upcoming calls, giving a time-dependent $W_{gg'}(k)$.
- Operations: RTGs per block, berth plan on the 800 m quay, wind forecast.

**Action $a_k$.** A block (or block and bay range), masked to feasible ones (capacity, reefer, DG segregation, weight stacking rules).

**Reward.** The immediate part is the exact increment of the quadratic objective in docs/03 §6:
$$r_k=-\Big(w_c\sum_{g'}W_{gg'}x_{a_k g'}+w_d\,d(a_k,\mathrm{berth}_{g})\Big)$$
In the full simulator add the delayed terms realised at load time: $-w_D\cdot$(RTG wait seconds during the onward load) $-\,w_r\cdot$(reshuffles) $-\,w_q\cdot$(QC idle minutes).

**Objective.** $\max_\pi\ \mathbb E_\pi\big[\sum_k\gamma^k r_k\big]$ with $\gamma$ close to 1 over a planning horizon of a few days.

**Constraints as a constrained MDP.** Hard rules go into the action mask. Soft operational limits (e.g. block utilisation below 85%) use a Lagrangian: maximise $\mathbb E[\sum r_k]-\nu\,(\mathbb E[\sum c_k]-C)$ and update $\nu\leftarrow\max(0,\nu+\eta(\hat C-C))$.

**Algorithms (in order of effort).**
1. Greedy on the incremental cost (baseline, production-ready now).
2. Policy gradient with a linear softmax over hand-built action features (what the sandbox does): $\pi_\theta(a\mid s)\propto\exp(\theta^\top\phi(s,a))$, update $\theta\leftarrow\theta+\eta\sum_k\nabla_\theta\log\pi_\theta(a_k\mid s_k)(G_k-\bar G)$.
3. PPO with action masking and a small neural network over per-block features (permutation-equivariant, so it works for any number of blocks).
4. Offline RL from TC1's historical allocation decisions (IQL or CQL), only with a solid off-policy evaluation.

**Action features used in the sandbox.** Incremental contention, distance to berth, block fill, fill times remaining horizon, same-group share, expected future contention $\big(x_b^\top W p\big)\cdot(1-k/K)$.

## RL-1 · Contextual bandit for threshold tuning (proposed, lowest risk)

The thresholds $(\alpha_e, m_{min,side}, N_{min,pair}, \lambda, \beta_{qc})$ change which pairs are flagged. Planners act on flags; the result is measurable.

- **Context:** block profile (RTG count, block type), season (wind regime), service mix.
- **Arms:** a small grid of parameter sets around the calibrated values.
- **Reward:** negative RTG wait per load move (or QC idle minutes) in the following week for the blocks under that arm.
- **Policy:** Thompson sampling with a Gaussian posterior per (context, arm): sample $\tilde\mu_a\sim\mathcal N(\hat\mu_a,\hat\sigma^2_a/n_a)$, play $\arg\max_a\tilde\mu_a$.
- **Safety:** arms restricted to the bootstrap CI of the knee (notebook 02), so exploration never leaves the operationally plausible range.

## RL-3 · QC work-queue staggering (proposed, harder)

**Decision.** Which work instruction each QC pulls next.
**State.** Remaining load list per QC and bay, current block queues, RTG positions, truck positions.
**Action.** Next container (or next bay) for a QC; multi-agent across QCs of one vessel and across vessels.
**Reward.** $-$(QC idle time) $-\ w\cdot$(simultaneous pulls from the same block by different QCs, weighted by $S$).
**Method.** Centralised training with decentralised execution (one policy per QC sharing parameters), or start with a rule: "if two QCs request groups with $S\ge s_{hard}$ from the same block within $\Delta t$, delay the lower-priority one by one move cycle."

## The TC1 simulator (prerequisite for RL-2 and RL-3 beyond the toy)

A discrete-event simulation (e.g. SimPy) with:
- Berth plan on an 800 m quay with ETA noise fitted from `eta` vs `atb`.
- QC cycles, truck cycles (ITT), RTG cycles with interference $\gamma(K)$ and RTG travel between blocks.
- Wind stops drawn from TC1 history (frequency and duration by month), with post-stop backlog.
- Load sequences from stowage plans (or sampled from historical sequences per service).

Validate the simulator by replaying 4 historical weeks and comparing simulated vs actual RTG wait and QC productivity distributions before training anything on it.

## Off-policy evaluation before any live use

With historical logs (state, action taken by the planner, outcome):
- Importance sampling: $\hat V^{IS}=\frac1n\sum_i\prod_k\frac{\pi(a_{ik}\mid s_{ik})}{\mu(a_{ik}\mid s_{ik})}G_i$ (high variance; use per-decision or weighted IS).
- Doubly robust and fitted Q evaluation (FQE) for lower variance.
- The planner's behaviour policy $\mu$ must be estimated (a classifier on historical decisions), which is itself a useful artefact: it shows how TC1 planners currently allocate.

## Rollout ladder

1. **Shadow:** policy recommends, nothing changes; log disagreement with planners.
2. **Advisory:** recommendations shown in the planning UI with the explanation from `explain_pair`.
3. **Partial automation:** policy decides for low-risk lots (non-reefer, non-DG, low-contention groups); planners keep the rest.
