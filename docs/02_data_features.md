# 02 · Data features: what to pull, per step

Four tables are enough for the whole project. Column names below are the contract used by the code (`src/coload/data.py::SCHEMA`). Map your TOS / warehouse fields onto them once, then every notebook works unchanged.

Legend for "Needed in": **S1** window gate, **S2** support gate, **S3** scoring, **K** knee calibration, **ML** machine learning, **RL** reinforcement learning, **Mon** monitoring.

## 1. `moves`: one row per container move (the core table)

| Column | Meaning | Typical TOS origin | Needed in | TC1 note |
|---|---|---|---|---|
| `move_id` | Unique move / work-instruction id | Move event or work instruction key | all (dedup) | Duplicates appear when events are re-sent; dedup on this |
| `unit_id` | Container number | Unit / equipment id | ML, dwell | Lets you link discharge leg and load leg of a TS box |
| `move_category` | LOAD, TS_LOAD, DSCH, TS_DSCH, SHIFT, RECV, DLVR | Move kind + transshipment flag | S1 | See mapping in §2 |
| `service_id` | Liner service / loop of the **outbound** call | Vessel visit to service mapping | S1-S3 | For TS boxes use the onward (load) service, not the arrival one |
| `pod` | Port of discharge of the outbound leg | Unit routing / booking | S1-S3 | Use the next discharge port after Tanger Med |
| `vessel_visit_id` | Outbound vessel call | Carrier visit | S2 (visit floor), S3 (same vs cross vessel) | |
| `block_id` | Yard block the box is picked from | From-position of the move | all | Parse from the yard position string |
| `bay_id` | Yard bay inside the block | From-position | optional (bay-level extension) | Useful later for intra-block distance |
| `block_equipment_type` | RTG / RMG / ASC / straddle | Block master data | S1 | TC1 yard: RTG |
| `che_id` | Yard crane that did the pick | CHE move event | S1 (active cranes $K_{b,t}$) | Counting distinct `che_id` per window gives $K$ |
| `qc_id` | Quay crane that loaded the box | Work queue / QC event | S3 (`f_multi_qc`) | |
| `qc_work_queue_id` | Work queue | Work queue | S3, RL-3 | |
| `yard_pick_ts` | RTG pick (lift) time | CHE event "lift" | S1 window key | Default window timestamp |
| `che_job_start_ts` | Time the job was dispatched to the RTG | CHE job/dispatch | K (wait) | `yard_pick_ts - che_job_start_ts` = RTG response |
| `qc_load_ts` | Time the box was put on board | QC event | S1 fallback, K | |
| `container_size_type` | ISO size-type | Unit | secondary SF | 20/40/45, reefer, open-top |
| `is_reefer`, `is_dg` | Flags | Unit | secondary SF, RL constraints | Reefer and DG blocks are scored as separate layers |
| `che_wait_time_s` | Truck wait under the RTG (or RTG response) | Derived from CHE events | K, ML-1 | Primary delay target |
| `itt_cycle_time_s` | Internal truck cycle quay-yard-quay | Truck (ITV) events | K, ML-1 | Secondary delay target |
| `qc_idle_or_delay_flag` | QC waited for a box | QC delay codes | K, Mon | The business KPI |
| `congestion_ratio` | `itt_cycle_time_s / nominal_itt(block)` | Derived | S3 (TrafficMult) | Nominal = median in low-load windows |

### Secondary SF attributes (optional layers, never coarser than (service, POD))
`container_size_type`, `is_reefer`, `is_dg`, weight class. Add them to the key only when a block mixes them **and** the planner separates by them.

## 2. Move-category mapping (do this once with TC1 ops)

| Project category | Meaning | Scored as pair? | Counted in block load? |
|---|---|---|---|
| `TS_LOAD` | Transshipment box loaded to onward vessel (flows a, d) | Yes | Yes |
| `LOAD` | Export box loaded (gate-in export) | Yes | Yes |
| `TS_DSCH`, `DSCH` | Discharge into yard (flow b) | No | Yes |
| `SHIFT` | Housekeeping, re-handle, re-marshalling (flow c) | No | Yes |
| `RECV`, `DLVR` | Gate receive / deliver | No | Yes |
| TC1 to TC4 transfer (if present) | Inter-terminal | Load leg: yes | Yes |

## 3. Derived features (built by `windows.py` / `ml.py`)

| Derived feature | Formula / rule | Used in |
|---|---|---|
| `win_start` | `floor(yard_pick_ts, Δt)` | everything |
| $v_{g,b,t}$ (`v`) | count of load moves of group $g$ in $(b,t)$ | S1-S3 |
| `total_moves`, `load_moves`, `background_moves` | counts per $(b,t)$ | S1 (R1), K, ML-1 |
| `active_cranes` $K_{b,t}$ | distinct `che_id` in $(b,t)$, at least 1 | S1 |
| `m_cap`, `v_min_win`, `rho` | docs/03 §2-3 | S1, K |
| `n_sf_groups`, `n_qcs`, `n_vessels` | distinct counts per $(b,t)$ | ML-1, S3 |
| `qcs` per group-window | set of QC ids | `f_multi_qc` |
| `same_vessel` | `a_visit == b_visit` | R7 decomposition |
| `hour`, `dow`, `shift` | calendar | ML-1, K facets |
| `wind_kn`, `is_wind_stop`, `post_stop_backlog`, `hours_since_wind_stop` | from weather table | R8, ML-1 |
| `ramadan`, `public_holiday` (add) | Moroccan calendar | ML-1, K facets |
| `berth_overlap_h`, `eta_gap_h`, `rotation_gap` | from vessel visits | ML-3 |
| `vol_planned` | boxes stacked for (group, visit) in block at T-24 h | ML-3, RL |

## 4. `blocks`: block master data

| Column | Needed in | Note |
|---|---|---|
| `block_id`, `block_equipment_type` | all | |
| `n_rtg_assigned` | S1, ML-1 | Nominal; actual per window comes from `che_id` |
| `ground_slots_teu`, `max_tiers` | RL (capacity), utilisation | |
| `x_m` (position along quay), `distance_to_quay_m` | RL (travel cost), ML-1 | Lets you compute block-to-berth distance on the 800 m quay |

## 5. `vessel_visits`: one row per call

| Column | Needed in | Note |
|---|---|---|
| `vessel_visit_id`, `service_id` | S2, S3 | |
| `eta`, `atb`, `atd` | ML-3, EDA, RL | Use **planned** ETB/ETD for forecasting, actual for labels |
| `berth_from_m`, `berth_to_m` | EDA, RL (distance) | Position on the 800 m quay |
| `n_qc` | ML-3 | Planned crane split |
| `pod_rotation` | ML-3 (`rotation_gap`) | Ordered next ports for the outbound leg |

## 6. `weather`: hourly

| Column | Needed in | Note |
|---|---|---|
| `ts`, `wind_kn`, `gust_kn`, `wind_dir` | R8, ML | Port met station or a forecast feed (use forecasts for ML-3 features) |
| `is_wind_stop` | R8 | Prefer the TOS stoppage log over a wind threshold |

## 7. Minimum viable extract (start here)

If you can only get a few fields first, these unlock notebooks 01 to 03:

`move_id, move_category, service_id, pod, vessel_visit_id, block_id, che_id, qc_id, yard_pick_ts, qc_load_ts` and `blocks(block_id, block_equipment_type)`.

Add `che_wait_time_s` / `itt_cycle_time_s` to unlock notebook 02 (knee), vessel-visit times to unlock ML-3, and block positions to unlock RL.

**History length:** at least 12 weeks (about 12 calls per weekly service) for support floors; 6 to 12 months to see seasonality and wind regimes.

## 8. Data-quality assertions (run on every extract)

| Check | Rule | Action |
|---|---|---|
| Null keys | `block_id`, `service_id`, `pod` non-null on LOAD/TS_LOAD | quarantine |
| Duplicates | `move_id` unique | keep first, quarantine rest |
| Time order | `qc_load_ts >= yard_pick_ts` | quarantine |
| Long lag | pick-to-load > 2 h | flag (pre-staging or missing event) |
| Category | in the mapping table | quarantine unknown |
| Equipment | every `block_id` has an equipment type | alert |
| Freshness | max `yard_pick_ts` within 24 h of run time | alert |

Implemented in `data.py::data_quality_report` and `windows.py::clean_moves`.
