# 01 · TC1 context and scope

This file tailors the generic spec to **TC1 at Tanger Med (Morocco)**. It separates what is publicly documented from what is an assumption you must confirm with TC1 operations or from the data.

## 1. What is publicly documented

| Fact | Value | Source |
|---|---|---|
| Location | Tanger Med 1, Strait of Gibraltar, Morocco | Tanger Med port brochure |
| Operator | APM Terminals | Tanger Med port brochure |
| Quay length | 800 m | Tanger Med port brochure |
| Traffic / capacity class | about 1.5 M TEU per year (brochure figure) | Tanger Med port brochure |
| Operational since | July 2007 | Tanger Med port brochure |
| Sister terminal | APM Terminals also runs MedPort Tangier (TC4) at Tanger Med 2, an automated terminal with ARMG yard cranes | APM Terminals MedPort page |
| Weather exposure | Full port closure of about 41 h on 4 to 5 Feb 2026 (gusts above 120 km/h, swell up to 5 m); Levante episodes disrupt Strait traffic | Hapag-Lloyd notice, Morocco World News |

Sources:
- [Tanger Med port brochure (PDF)](https://www.tangermed.ma/wp-content/uploads/2024/02/BROCHURE-TANGER-MED-PORT-VANG.pdf)
- [APM Terminals MedPort Tangier, our terminal](https://www.apmterminals.com/en/medport-tangier/about/our-terminal)
- [Hapag-Lloyd: South Europe weather disruption, temporary closure of Tanger Med (Feb 2026)](https://www.hapag-lloyd.com/en/services-information/offices-localinfo/local-news/2026/02/south-europe-weather-disruption--temporary-closure-of-tanger-med.html)
- [Morocco World News: storm shuts down Tarifa to Tangier ferry services (Mar 2026)](https://www.moroccoworldnews.com/2026/03/283642/storm-shuts-down-tarifa-tangier-ferry-services-on-friday/)

I could not find a public source for TC1's current STS or RTG counts, block layout or shift roster. Treat every equipment number in this project as a parameter to be read from your data.

## 2. What that means for the model

| TC1 characteristic | Consequence for co-load contention | Where it is handled |
|---|---|---|
| **Transshipment-dominated hub** | Most outbound boxes are TS_LOAD: they arrive on one vessel, dwell in the yard and leave on another. Flows (a) and (d) carry almost all the scored volume. | `config.LOAD_CATEGORIES`, docs/02 §2 |
| **800 m quay** | Only a few vessels fit alongside at once (for example two 366 to 400 m mainliners, or one mainliner plus feeders). Cross-vessel co-load is therefore bounded by berth concurrency, which makes berth overlap a strong predictive feature. | notebook 01 §4, ML-3 feature `berth_overlap_h` |
| **RTG yard** (per your spec, flow (c) "via RTG") | Capacity scales sub-linearly with RTGs in a block ($\gamma(K)=K^\theta$, interference). RTGs move between blocks, so "active cranes" must be measured per window, not assumed. | docs/03 §2 |
| **Discharge and housekeeping share the same RTGs** | Flows (b) and (c) are not scored as pairs, but they consume RTG time in the same windows. Ignoring them underestimates congestion. | Refinement R1 |
| **Strait wind (Levante from the east, Poniente from the west)** | Wind stops freeze STS and RTG work. After a stop, work resumes in a burst, so the highest contention risk sits in the hours **after** a stop. Delays during a stop are weather, not volume. | Refinement R8, notebook 02 excludes stop windows, `post_stop_backlog` feature |
| **Weekly liner rotations with schedule drift** | Co-load structure repeats weekly but shifts when a network changes (new loop, rotation change, alliance reshuffle). | Recency decay (docs/03 §4.4), rank-stability monitor (notebook 03 §7) |
| **Same operator as TC4** | If inter-terminal transfers TC1 to TC4 exist in your data, treat the onward load leg like flow (d), with extra lead time. | docs/02 §2 |
| **Reefer and DG segregation** | Reefer stacks need plugs, DG needs segregation. These blocks have their own contention structure and should be scored as separate secondary-attribute layers. | docs/02 §1 (secondary SF attributes) |
| **Moroccan calendar** | Ramadan and Eid can change shift patterns and productivity. Add calendar flags and check whether the knee moves. | docs/02 §3 |

## 3. Flow scope, refined

| Flow | Spec relevance | Pair scoring | Capacity consumption (new) |
|---|---|---|---|
| (a) Yard to transshipment ship via QC | Primary | **Yes** | Yes |
| (b) Ship to yard via QC (discharge) | Out of scope | No | **Yes**: same RTGs, same windows |
| (c) Yard relocation via RTG (housekeeping, re-handles) | Background | No | **Yes** |
| (d) Relocated / staged box to new ship via QC | Secondary | **Yes** | Yes |
| Gate receive / deliver (import-export, hinterland trucks) | Not in spec | No | **Yes** if the block serves the gate |

The "capacity consumption" column is the main scope change: contention is a property of the **block**, so the denominator must include everything the RTGs do.

## 4. Assumptions to confirm (and how)

| # | Assumption used in this project | How to confirm |
|---|---|---|
| A1 | RTG baseline productivity about 20 to 24 moves/h (spec value) | Median moves per RTG-hour in busy windows, notebook 01 |
| A2 | $\gamma(2)\approx1.65$ | Compare 2-RTG vs 1-RTG throughput in saturated windows |
| A3 | Shifts at 07:00, 15:00, 23:00 | TC1 labour roster; dips in notebook 01 §3 heatmap |
| A4 | Wind stop threshold around 40 kn (used only by the synthetic generator) | TC1 stoppage log or the TOS "operation suspended" events |
| A5 | `yard_pick_ts` is the right window timestamp | Pick-to-load lag distribution, notebook 01 §7 |
| A6 | Outbound stacks for a (service, POD) live in 1 to 3 blocks | Distinct blocks per SF group per call |
| A7 | Transshipment flag is reliable in the TOS | Cross-check inbound and outbound carrier visit on each unit |

## 5. What "done" looks like for TC1

1. A daily table of ranked contention pairs per (block, anchor) with eligibility flags and uncertainty.
2. A calibrated threshold config per RTG count (and per season if the knee moves).
3. A forecaster that, 24 to 48 h before a call, says which SF groups are likely to collide in which block.
4. Evidence from a historical replay that separating the top pairs reduces same-block multi-QC overlap and RTG wait per load move.
