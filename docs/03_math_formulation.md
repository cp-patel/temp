# 03 · Mathematical formulation (refined)

Every formula here is implemented in `src/coload/` (file named in each section) and exercised in a notebook. Refinements to the original spec are tagged **R1 to R10**.

## 0. Notation

| Symbol | Meaning |
|---|---|
| $g=(s,p)$ | Stacking-factor group: (service, POD). $A$ = anchor, $B$ = candidate, $A\neq B$ |
| $b\in\mathcal B$ | Yard block; $e(b)$ its equipment class (TC1: RTG) |
| $t$ | Window index, length $\Delta t$ hours (default 0.5) |
| $v_{g,b,t}$ | Load moves (LOAD, TS_LOAD) of group $g$ from block $b$ in window $t$ |
| $u_{b,t}$ | Background moves in $(b,t)$: discharge, housekeeping, gate (R1) |
| $V_{b,t}=\sum_g v_{g,b,t}+u_{b,t}$ | Total block moves in the window |
| $K_{b,t}$ | Active yard cranes (distinct `che_id`) |
| $Q_{g,b,t}$ | Set of QCs served by group $g$ from $b$ in $t$ |
| $c(m)$ | Vessel call of move $m$ |
| $D_{b,t}$ | Observed delay (mean RTG wait, ITT cycle, or QC idle rate) |

## 1. Co-load event definition (`windows.py`)

**Timestamp.** Each move $m$ gets $\tau_m$ = `yard_pick_ts`; if missing, `che_job_start_ts`; if missing, `qc_load_ts` minus the median pick-to-load lag of its block. Window: $t(m)=\lfloor \tau_m/\Delta t\rfloor$.

**Counts.**
$$v_{g,b,t}=\sum_m \mathbb 1[g(m)=g,\ b(m)=b,\ t(m)=t,\ \text{cat}(m)\in\{\text{LOAD},\text{TS\_LOAD}\}]$$

**R2, window boundaries (recommended, not yet in code).** Two bursts one minute apart can fall into different windows. Use hopping windows of length $\Delta t$ with stride $\Delta t/2$ and count a co-load if it is valid in either offset. This roughly halves boundary misses at the cost of mild double counting, which you can remove by de-duplicating on the earliest valid window per call pair.

## 2. Block capacity per window (`thresholds.py::m_cap`)

$$M_{cap}(b,t)=C_{move}(e)\cdot\gamma(K_{b,t})\cdot\Delta t,\qquad \gamma(K)=K^{\theta},\ \ \theta=\frac{\ln\gamma(2)}{\ln 2}$$

With the spec's $\gamma(2)=1.65$, $\theta=0.72$ and $\gamma(3)=2.21$. $\theta<1$ encodes RTG interference in the same block. Calibrate $\theta$ from saturated windows: $\hat\theta=\ln(\bar x_2/\bar x_1)/\ln 2$ where $\bar x_K$ is the 90th percentile of moves per window with $K$ active RTGs.

**R1, utilisation includes background work.**
$$\rho_{b,t}=\frac{V_{b,t}}{M_{cap}(b,t)}=\frac{\sum_g v_{g,b,t}+u_{b,t}}{M_{cap}(b,t)}$$
At TC1 discharge of the arriving mother vessel often runs in parallel with loading of a connecting feeder from the same blocks; excluding $u_{b,t}$ would call those windows "quiet".

**Wind derating (optional).** $M^{w}_{cap}=M_{cap}\cdot(1-\delta\,(w_t-w_0)_+)$, with $w_t$ the wind speed and $w_0$ the speed where RTG productivity starts dropping. Fit $\delta$ from windows before a stop.

## 3. Per-window volume gate (Requirement 2, `thresholds.py::v_min_win`)

$$V_{min,win}(b,t)=\max\big(V_{floor},\ \alpha_e\cdot M_{cap}(b,t)\big),\quad \alpha_e\in(0,1]$$

### 3.1 Why $\alpha_e$ sits around 0.4 to 0.6: a queueing argument
Treat the block as a single server with arrival rate $\lambda$ (requested moves) and service rate $\mu$ (= $M_{cap}/\Delta t$). Kingman's G/G/1 approximation of mean queueing delay is
$$W_q\approx\frac{\rho}{1-\rho}\cdot\frac{c_a^2+c_s^2}{2}\cdot\frac1\mu,\qquad \rho=\lambda/\mu$$
where $c_a,c_s$ are the coefficients of variation of inter-arrival and service times. Its slope is
$$\frac{dW_q}{d\rho}=\frac{c_a^2+c_s^2}{2\mu}\cdot\frac{1}{(1-\rho)^2}$$
Define the knee as the utilisation where the marginal delay is $\kappa$ times its low-load value. The constant cancels:
$$\frac{1}{(1-\rho^*)^2}=\kappa\ \Rightarrow\ \rho^*=1-\frac{1}{\sqrt\kappa}$$
$\kappa=2.8\to0.40$, $\kappa=4\to0.50$, $\kappa=6.25\to0.60$. So the spec range corresponds to "delay is growing 3 to 6 times faster than at low load". This gives $\alpha_e$ a physical meaning and a prior when data cannot identify the knee. (`rho_star`, `kingman_wait`)

### 3.2 Empirical knee: segmented regression (`fit_hinge`, `bootstrap_hinge`)
For each equipment profile $(e,K)$:
$$D_{b,t}=\beta_0+\beta_1V_{b,t}+\beta_2\,(V_{b,t}-\tau)_+ +\varepsilon_{b,t}$$
$\hat\tau=\arg\min_\tau \mathrm{SSE}(\tau)$ over a grid (profile least squares). Uncertainty: bootstrap the windows, refit, take the 5th and 95th percentiles of $\hat\tau$. Then
$$\hat\alpha_{e,K}=\hat\tau_{e,K}/M_{cap}(e,K)$$
Alternatives worth running side by side: quantile hinge on $P_{90}(D)$ (pinball loss) and the partial-dependence knee from ML-1 (docs/04). Agreement across methods is the evidence you show to operations.

**R9, identification guard.** If $\hat\alpha>1$ or the bootstrap CI touches the grid edge, the knee is not identified. A typical TC1 cause is selection: a second RTG is dispatched only when a block is already busy, so 2-RTG windows never show the low-volume regime. Fall back to $\rho^*(\kappa=4)=0.5$ and flag the profile.

**R8, weather regime.** Exclude wind-stop windows from calibration (delays there are not volume-driven) and flag the first hours after a stop as `post_stop_backlog`.

### 3.3 Valid co-load window
Window $t$ in block $b$ is valid for $(A,B)$ iff

1. Presence: $v_{A,b,t}>0$ and $v_{B,b,t}>0$
2. Volume gate (spec): $v_{A,b,t}+v_{B,b,t}\ge V_{min,win}(b,t)$
   **R1 variant (default in code):** $\big[v_A+v_B\ge V_{min,win}\big]\ \lor\ \big[V_{b,t}\ge V_{min,win}\ \land\ v_A+v_B\ge \tfrac12V_{min,win}\big]$. The pair must be a material share of a block that is itself busy.
3. Minor side: $\min(v_{A,b,t},v_{B,b,t})\ge m_{min,side}$

$W_{A,b}=\{t: v_{A,b,t}>0\}$, $W^{valid}_{A\cap B,b}\subseteq W_{A,b}$ = windows passing all three.

## 4. Historical support (`scoring.py::score_pairs`)

### 4.1 Counts
$$N_{A,b}=|W_{A,b}|,\qquad N_{A\cap B,b}=|W^{valid}_{A\cap B,b}|,\qquad V^{sum}_{A\cap B,b}=\sum_{t\in W^{valid}}(v_{A,b,t}+v_{B,b,t})$$
Eligible iff $N_{A,b}\ge N_{min,anchor}$, $N_{A\cap B,b}\ge N_{min,pair}$, $V^{sum}\ge V_{min,total}$, and (R3) $|\{c: \text{valid windows in call } c\}|\ge N_{min,visits}$.

### 4.2 How big should the floors be?
Treat each anchor window as a Bernoulli trial with success "B co-loads validly", $p=P(B\mid A,b)$. The standard error is $\sqrt{p(1-p)/N_{A,b}}$, so for a confidence half-width $h$:
$$N_{A,b}\ge\frac{z^2\,p(1-p)}{h^2}$$
| $h$ | $N$ at $p=0.5$ | $N$ at $p=0.2$ |
|---|---|---|
| 0.30 | 11 | 7 |
| 0.20 | 25 | 16 |
| 0.15 | 43 | 28 |
| 0.10 | 97 | 62 |

The spec default $N_{min,anchor}=10$ gives a worst-case 95% half-width of about $\pm0.31$. Rather than raising hard floors, rank with an uncertainty-aware estimate (§4.3) and keep floors as sanity checks.

**R3, windows are not independent.** Windows inside one vessel call are strongly correlated (same stowage plan, same QCs). With $\bar m$ windows per call and intra-call correlation $\rho_{icc}$, the design effect is $D_{eff}=1+(\bar m-1)\rho_{icc}$ and the effective sample size is $N/D_{eff}$. Practical rule: also require a minimum number of **distinct calls** with a valid co-load (default 2; 3 to 4 once history is long enough).

**Wilson lower bound (R4).** For ranking under uncertainty use
$$\tilde p=\frac{\hat p+\frac{z^2}{2n}}{1+\frac{z^2}{n}},\qquad LB=\tilde p-\frac{z}{1+\frac{z^2}{n}}\sqrt{\frac{\hat p(1-\hat p)}{n}+\frac{z^2}{4n^2}}$$
with $n=N_{A,b}$, $\hat p=N_{A\cap B,b}/n$. (`wilson_interval`)

### 4.3 Empirical-Bayes smoothing (beta-binomial)
Prior per block: $p\sim\mathrm{Beta}(\kappa p_0,\ \kappa(1-p_0))$. Posterior mean:
$$P_{smooth}(B\mid A,b)=\frac{N_{A\cap B,b}+\kappa p_0}{N_{A,b}+\kappa}$$
Method of moments across the pairs of block $b$ (those with $N_{A,b}\ge5$): $p_0=\overline{\hat p}$, between-pair variance $s^2_{bet}=\mathrm{Var}(\hat p)-\overline{\hat p(1-\hat p)/N}$, and
$$\kappa=\frac{p_0(1-p_0)}{s^2_{bet}}-1\quad(\text{clipped to }[1,200])$$
A small $\kappa$ means pairs genuinely differ, so little shrinkage; a large $\kappa$ means most variation is noise. For a conservative rank, use the posterior 10th percentile instead of the mean. (`_eb_prior`)

### 4.4 Recency decay
$$w_t=2^{-(T-t)/h_{1/2}},\qquad \tilde N_{A,b}=\sum_{t\in W_{A,b}}w_t,\qquad \tilde N_{A\cap B,b}=\sum_{t\in W^{valid}}w_t$$
Plug $\tilde N$ into §4.3. Kish effective sample size $n_{eff}=(\sum w)^2/\sum w^2$ tells you how much history is really used. TC1 default $h_{1/2}=28$ days (about four weekly rotations); shorten it right after a network change.

## 5. Contention scoring (Requirement 1)

### 5.1 Conditional co-load probability
$$P(B\mid A,b)=\frac{N_{A\cap B,b}}{N_{A,b}}\in[0,1]$$
It is **asymmetric**: a small feeder POD can be almost always accompanied by a big mainline POD, not the reverse. For yard separation (a symmetric decision) use $\max\{P(B\mid A),P(A\mid B)\}$ or the Jaccard index $J=N_{A\cap B}/(N_A+N_B-N_{A\cap B})$.

### 5.2 Lift (R6): association vs a big neighbour
$$P(B\mid b)=\frac{|\{t: v_{B,b,t}\ge m_{min,side}\}|}{|\{t: \sum_g v_{g,b,t}>0\}|},\qquad \mathrm{Lift}=\frac{P(B\mid A,b)}{P(B\mid b)}$$
Lift near 1 means B is simply always active in the block; lift well above 1 means A's calls pull B along (same vessel or overlapping berth windows). For a formal test, under independence $N_{A\cap B}$ is hypergeometric given the margins, so a one-sided Fisher exact test gives a p-value per pair (use it as a diagnostic, not a gate, because of the multiple testing across pairs).

### 5.3 Volume balance
$$\mathrm{Bal}=\frac{2\sum_{t}\min(v_{A,t},v_{B,t})}{\sum_t(v_{A,t}+v_{B,t})}=\sum_t\omega_t\,\beta_t,\quad \beta_t=1-\frac{|v_{A,t}-v_{B,t}|}{v_{A,t}+v_{B,t}},\ \ \omega_t=\frac{v_{A,t}+v_{B,t}}{\sum_s(v_{A,s}+v_{B,s})}$$
So Bal is the **volume-weighted mean per-window balance** ($\beta_t=1$ when equal, $\to0$ when one side dominates). The exponent $\lambda\in[0,1]$ softens its effect: $\lambda=0$ ignores balance, $\lambda=1$ applies it fully.

### 5.4 Volume scale
$$\bar V=\frac{V^{sum}}{\max(1,N_{A\cap B})},\qquad \mathrm{Vol}=\min\Big(1,\frac{\bar V}{V_{ref,b}}\Big),\ \ V_{ref,b}=1.5\,\overline{V_{min,win}}$$
A smooth alternative that avoids a hard kink is $1-e^{-\bar V/V_{ref}}$.

### 5.5 Traffic multiplier (R5: bounded)
$$f_{multi\text{-}qc}=\frac{1}{N_{A\cap B}}\sum_{t\in W^{valid}}\mathbb 1\big[|Q_{A,t}\cup Q_{B,t}|\ge2\big]$$
The spec's $(1+\beta_{qc}f)\cdot\overline{Con}$ is unbounded because $\overline{Con}$ (ITT cycle over nominal) can reach 5 to 10 in post-stop backlogs. Bounded version used in code:
$$\tilde c=\frac{\min(\overline{Con},c_{max})}{c_{max}},\qquad \mathrm{TM}=(1+\beta_{qc}f)\Big(\tfrac12+\tfrac12\tilde c\Big)\in\big[\tfrac12,\ 1+\beta_{qc}\big]$$

### 5.6 Final score and its log-linear reading
$$S(A,B,b)=\frac{P_{smooth}(B\mid A,b)\cdot\mathrm{Bal}^{\lambda}\cdot\mathrm{Vol}\cdot\mathrm{TM}}{1+\beta_{qc}}\in[0,1]$$
Taking logs, $\log S=\log P+\lambda\log\mathrm{Bal}+\log\mathrm{Vol}+\log\mathrm{TM}+\text{const}$: the spec score is a **log-linear model with hand-set weights** $(1,\lambda,1,1)$. Those weights can be learned against realised delay (docs/04, ML-4). Code keeps both `contention_score_spec` (original) and `contention_score` (refined).

### 5.7 Score v2: expected delay (R10)
$$S_2(A,B,b)=P_{smooth}(B\mid A,b)\cdot\mathbb E[\Delta D\mid A,B\text{ co-load in }b]$$
$\Delta D$ comes from the ML-1 delay model as $\hat f(x_t)-\hat f(x_t\setminus B)$ (docs/04). Units are seconds of RTG wait per anchor window, which an optimiser can trade directly against travel distance or reshuffles.

### 5.8 Ranking
Within each $(b,A)$ sort by `is_eligible` desc, score desc, $P$ desc, $V^{sum}$ desc, then $(s_B,p_B)$ ascending (deterministic, stable sort). Tested in `tests/test_core.py`.

### 5.9 Same-vessel vs cross-vessel decomposition (R7)
$$N_{A\cap B}=N^{same}_{A\cap B}+N^{cross}_{A\cap B}$$
counting windows where $c(A)=c(B)$ versus different calls. Same-vessel contention is a **stowage / QC sequencing** problem (re-order bays so the two PODs are not pulled together). Cross-vessel contention is a **yard allocation** problem (do not stack them in the same block). Report `share_same_vessel` so each pair goes to the right engine.

## 6. From scores to decisions (link to RL, docs/05)

Let $x_{bg}$ be lots of group $g$ stacked in block $b$ and $W_{gg'}$ a symmetric contention weight (e.g. $\max(S(g,g'),S(g',g))$ or $S_2$). Yard allocation as weighted graph partitioning:
$$\min_{x\ge0}\ \sum_b\sum_{g<g'}W_{gg'}\,x_{bg}\,x_{bg'}\;+\;w_d\sum_{b,g}d(b,\mathrm{berth}_g)\,x_{bg}\quad\text{s.t.}\ \sum_g x_{bg}\le \mathrm{cap}_b,\ \ \sum_b x_{bg}=n_g$$
This is a quadratic assignment-type problem (NP-hard in general). Its exact marginal cost for adding one lot of $g$ to $b$ is $\sum_{g'}W_{gg'}x_{bg'}+w_d\,d(b,\mathrm{berth}_g)$, which is precisely the per-step reward of the RL environment in `rl.py`. QC staggering becomes a constraint: for pairs with $S\ge s_{hard}$ in a shared block, forbid simultaneous pulls; for $s_{soft}\le S<s_{hard}$, add a penalty $\propto S$ to the work-queue sequencer.

## 7. TC1 starting values (all to be calibrated)

| Parameter | Start | Calibrated in |
|---|---|---|
| $\Delta t$ | 30 min | notebook 01 (pick-to-load lag) |
| $C_{move}$ (RTG) | 22 moves/h | notebook 01/02 |
| $\theta$ | 0.72 | notebook 02 |
| $\alpha_{RTG,K}$ | 0.5 (prior $\rho^*(\kappa{=}4)$) | notebook 02 |
| $V_{floor}$ | 6 | notebook 02 |
| $m_{min,side}$ | 2 | notebook 03 sensitivity |
| $N_{min,anchor}$ / $N_{min,pair}$ / $N_{min,visits}$ | 10 / 3 / 2 | notebook 02 §4-5 |
| $V_{min,total}$ | 15 | notebook 03 |
| $h_{1/2}$ | 28 days | notebook 03 §7 (rank stability) |
| $\lambda$, $\beta_{qc}$, $c_{max}$ | 0.5, 0.35, 2.0 | ML-4 (learned) |
