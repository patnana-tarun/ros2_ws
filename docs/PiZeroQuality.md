# Comm quality for the Pi Zero 2W relay (Q-ZERO4, Q-BEST4)

Written 2026-12-25. Code: `tools/rover_pi/comm_quality_zero.py`, `mesh_live_zero.py`, `merge_zero.py`,
`mesh_collect_zero.sh`. The Pi 4 files (`comm_quality.py`, `mesh_live.py`, `merge_distance.py`, `mesh_collect.sh`)
are unchanged.

## Why a separate score

With the Pi Zero 2W as relay the link does not get slow: it **loses maps**. TF and the maps that do arrive stay
fast, and TQ stays flat. So the Pi 4 weights (0.60 on TF latency, TF PDR and map latency) watch the wrong things,
and the map-age rule flaps: one lucky map resets the map age, the warning clears, and 7 s later it starts again.

## Data

`merged_20261225_164458` (Pi Zero relay, 255 s, rover to 29.6 m) and its black-box log.
- 0-150 s: a map every 3 s.
- 150-190 s: single maps missed (6 s gaps).
- 190-255 s: only 1 map in 5-7 arrives. The rover's map heartbeats show it kept sending one every 3 s, so this is
  a real link outage.

Outage second = the rover is sending but no map for more than 7 s (48 s in this run).

## Raw metric analysis (no score columns used)

AUC = how well the metric separates bad seconds from good (1 = perfect, 0.5 = coin toss).
"Next 10 s" = before the outage starts. Flips = crossings of the normal-range limit (lower = more stable).

| Metric | Normal | Worst | AUC now | AUC next 10 s | Flips | Kept? |
|---|---|---|---|---|---|---|
| Map delivery ratio, last 15 s (new) | 100 % | 0 % | 0.98 | 1.00 | 1 | yes |
| Map age | <= 3 s | 33 s | 1.00 | 0.83 | 11 | yes |
| On-time TF PDR | >= 99 % | 90 % | 0.94 | 0.95 | 7 | yes |
| Longest TF silence, 6 s (new) | <= 114 ms | 292 ms | 0.86 | 0.88 | 9 | yes |
| Maps missed in a row (new) | 0-1 | 10 | 1.00 | 0.77 | 5 | no: copy of map age (r 0.81); used inside MAP_LOSS |
| Map PDR, receiver 6 s window | 100 % | 0 % | 0.99 | 0.94 | 5 | no: only 2 maps per window (0/50/100) |
| Throughput (total / map) | | | 0.99 | 0.62 | 5 | no: copy of arrivals, no early warning |
| TF latency p95 / avg / max, jitter | 6-93 ms | 8-213 ms | 0.40-0.55 | ~0.69 | | no: no signal |
| Map latency | 30 ms | 170 ms | 0.94 | 0.97 | 1 | no: only updates when a map arrives, always far inside "good" |
| TQ | 194 | 191 | 0.56 | 0.42 | 0 | no: flat |
| Hop count | 2 | 2 | | | | no: constant |

## Weights

Methods: CRITIC, Entropy and MEREC from the data (min-max scaled raw values, 245 s), AHP from pairwise judgements.

### Q-BEST4 (AHP CR 0.018)

| Metric | Good -> bad | CRITIC | Entropy | MEREC | AHP | FINAL |
|---|---|---|---|---|---|---|
| Map delivery, last 15 s | 100 -> 40 % | 0.365 | 0.632 | 0.571 | 0.492 | **0.45** |
| Map age | 3.5 -> 12 s | 0.253 | 0.146 | 0.079 | 0.306 | **0.25** |
| On-time TF PDR | 99 -> 90 % | 0.134 | 0.064 | 0.196 | 0.125 | **0.15** |
| Longest TF silence, 6 s | 150 -> 500 ms | 0.249 | 0.158 | 0.154 | 0.078 | **0.15** |

- Map delivery is the Pi Zero's actual failure. All methods rank it first; it is early (60 % 9 s before the
  outage) and does not saw-tooth.
- Map age is what the user sees, but one lucky map resets it, so it gets less.
- The TF pair keeps navigation safety in the score. They overlap (r 0.86), so each gets a small weight.

### Q-ZERO4: the v2 metrics and scales, Pi Zero weights (AHP CR 0.038)

| | TF lat p95 | TF PDR | Map lat | Map gap |
|---|---|---|---|---|
| CRITIC | 0.145 | 0.162 | 0.389 | 0.303 |
| Entropy | 0.022 | 0.082 | 0.710 | 0.186 |
| MEREC | 0.279 | 0.358 | 0.104 | 0.259 |
| AHP | 0.097 | 0.224 | 0.062 | 0.617 |
| **FINAL** | **0.10** | **0.20** | **0.10** | **0.60** |
| Pi 4 FINAL (old) | 0.25 | 0.15 | 0.20 | 0.40 |

Entropy and CRITIC give map latency a high weight only because of its small wobble (14-170 ms), which stays far
inside "good" (its 0-1 score is always 1). Map gap carries the real signal.

## Levels (same structure as v2)

OK < WATCH < WARNING < DEPLOY; ROVER/OFF override. DEPLOY = WARNING for 10 s in a row.

| | Q-ZERO4 | Q-BEST4 |
|---|---|---|
| WATCH | Q < 0.85 or TQ < 150 (5 s) | Q < 0.80 or TQ < 150 (5 s), or map delivery < 80 % (3 s) |
| WARNING | Q < 0.50 (3 s), or no map > 10 s (at once), or 2+ of TF p95 > 500 ms, TF PDR < 80 %, map lat > 2000 ms (3 s) | Q < 0.50 (3 s), or no map > 10 s (at once), or MAP_LOSS (at once), or TF PDR < 80 % and TF silence > 1000 ms (3 s) |
| Clear | map age and Q_WARN: 11 s good; others 5 s | MAP_LOSS ends when delivery is back at >= 60 % for 5 s; map age and Q_WARN: 11 s good; others 5 s |

MAP_LOSS = delivery <= 40 % (3+ of the last ~5 maps lost) and the newest map missing. The 40 % start and 60 % end
limits (hysteresis) keep the level steady.

Why the level no longer flaps: in an outage, maps arrive every 15-21 s, so map age stays at 10 s or less for only
about 10 s at a time. An 11 s clear is longer than that, so one lucky map cannot end the WARNING.

## Test results (replays; old = unchanged v2 rules)

Real run `164458` (also checked in the live view on the replayed log, with the same result):

| | Level changes | DEPLOY episodes | Seconds OK / WATCH / WARNING / DEPLOY |
|---|---|---|---|
| Old v2 | 8 | 3 (15, 9, 22 s) | 193 / 4 / 12 / 46 |
| Q-ZERO4 | 3 | 1 (50 s) | 194 / 2 / 9 / 50 |
| Q-BEST4 | 3 | 1 (52 s) | 186 / 8 / 9 / 52 |

First WATCH: Q-BEST4 at 16:48:16, 7 s before the old WARNING. First DEPLOY: old 16:48:27, Q-BEST4 16:48:33,
Q-ZERO4 16:48:35.

Same run, maps removed from the clean part (heartbeats kept, so it looks like real loss):

| Case | Old v2 | Q-ZERO4 | Q-BEST4 |
|---|---|---|---|
| 1 map lost, x3 | OK | OK | OK |
| 2 lost in a row | DEPLOY 2 s (false) | WATCH | WATCH |
| 2 lost in a row, x3 | 3 false DEPLOYs, 12 changes | WATCH | WATCH |
| 3 lost (12 s gap) | DEPLOY 5 s | DEPLOY 3 s | DEPLOY 5 s |
| 5 lost (18 s) | DEPLOY 12 s | DEPLOY 10 s | DEPLOY 11 s |
| 10 lost (33 s) | DEPLOY 27 s | DEPLOY 25 s | DEPLOY 26 s |
| 4 of 5 lost for 60 s | 4 DEPLOYs, 12 changes | 1 DEPLOY 52 s | 1 DEPLOY 53 s |
| 4 of 5 lost to the end | 9 DEPLOYs, 27 changes | 1 DEPLOY | 1 DEPLOY |
| 1 of 2 lost for 60 s | OK | OK | DEPLOY 40 s |
| 1 of 3 lost for 60 s | OK | OK | WATCH |

## Limits

- Fitted on one run with one outage: limits and weights are a first fit. Recheck with more Pi Zero runs.
- DEPLOY comes ~6 s later than v2 (WARNING must last 10 s, not 5): the price of no flapping.
- 3 maps lost in a row (12 s) still gives a short DEPLOY (3-5 s).
- Q-BEST4 deploys on steady 50 % map loss; v2 and Q-ZERO4 cannot see it.
- Map delivery needs the rover's map heartbeats (`[STATUS_RX] stream=map`). Without them it is blank and
  Q-BEST4 falls back on map age.

## Re-fit after the map fix (2026-12-26)

Maps are now sent in 1400-byte pieces and compressed (z2). Data: 3 runs, hop 2 through the Pi Zero, 2653 s.
- Case 2 run 1 (13:04): RViz start 13:19:19-13:19:50 left out.
- Case 2 run 2 (13:41): only up to 13:50.
- Case 1 run 1 (14:07).

Truth per second: bad = TF delivered < 50 % over 3 s, or no map for > 7 s. Bad episodes (gaps of 3 s or less joined):
- **outage:** 20 s or longer. There were 3: 97 s, 80 s and 33 s.
- **blip:** under 15 s. There were 16: hand blocks, the 26 m dead spot and dips.

### Raw metrics (AUC: 1 = perfect, 0.5 = chance)

| Metric | Detects bad | 10 s ahead | Outage vs blip (first 10 s) | Lead before the 3 outages | Flips/min (good link) |
|---|---|---|---|---|---|
| TF on-time PDR | 1.00 | 0.92 | 0.67 | 30/9/8 s | 1.0 |
| TF silence (tf_gap) | 0.99 | 0.92 | 0.62 | 30/12/8 s | 0.8 |
| TF latency p95 | 0.99 | 0.90 | 0.78 | 26/12/1 s | 1.5 |
| map latency | 0.96 | 0.86 | 0.74 | 0/9/0 s | 0.9 |
| map age | 0.84 | 0.54 | 0.47 | 2/0/1 s | 6.3 |
| map delivery | 0.75 | 0.52 | 0.51 | - | - |
| **TQ, laptop `batctl o`** | 0.91 | **0.93** | **0.93** | **82/0/89 s** | **0.25** |
| TQ, `batctl tr` (CSV `tq`) | 0.77 | 0.94 | - | missing 16 % (the probe fails when the link is bad) | |
| Pi Zero TQ, hop 1 / hop 2 | 0.90 / 0.78 | 0.80 / 0.73 | 0.73 / 0.44 | | |

- With compressed maps, the map metrics no longer warn early: a map is 1-3 frames, so it is either there or not.
- The TF metrics and the laptop's own TQ table carry the signal.
- Frames were lost mostly on hop 2 in case 2 (Pi Zero -> laptop, 9.5 % of TF) and on hop 1 in case 1 (rover -> Pi Zero, 5.3 %).

### Best 4 and weights

Anchors: S = 1 at the median of clean seconds, S = 0 at the median of bad seconds. A missing value counts as 0.

| | TF on-time PDR | TF silence | TF latency p95 | TQ (`batctl o`) |
|---|---|---|---|---|
| anchors good / bad | 100 / 7.5 % | 108 / 1677 ms | 11 / 2529 ms | 186 / 83 |
| CRITIC | 0.17 | 0.18 | 0.19 | 0.45 |
| Entropy | 0.23 | 0.21 | 0.19 | 0.37 |
| MEREC | 0.16 | 0.18 | 0.14 | 0.52 |
| AHP (CR 0.00) | 0.17 | 0.17 | 0.17 | 0.50 |
| **FINAL (mean)** | **0.18** | **0.18** | **0.17** | **0.46** |

| Score | Detects bad | 10 s ahead | Outage vs blip |
|---|---|---|---|
| Q-ZERO4 (25 Dec weights) | 1.00 | 0.89 | 0.58 |
| Q-BEST4 (25 Dec weights) | 0.98 | 0.90 | 0.52 |
| v2 | 1.00 | 0.89 | 0.64 |
| **New 4** | **0.99** | **0.93** | **0.92** |

Leave-one-run-out check (fit on 2 runs, test on the 3rd):
- test case 2 run 1: 0.99 / 0.93 / 0.94
- test case 1 run 1: 0.98 / 0.93 / 0.93

### Levels (grid search on the new score)

Rule:
- WATCH when Q < 0.75. WARNING when Q < 0.40, or when the map age is 15 s or more.
- DEPLOY when WARNING held for 60 % or more of the last 20 s.
- Leave DEPLOY after 5 s with Q >= 0.70 and the map age under 15 s.

| | Outages reaching DEPLOY | Time to DEPLOY | Blips reaching DEPLOY | Level changes |
|---|---|---|---|---|
| Q-ZERO4 levels (25 Dec) | 3/3 | 10-11 s | 7 | 51 |
| Q-BEST4 levels (25 Dec) | 3/3 | 10-20 s | 5 | 57 |
| v2 levels | 3/3 | 5-6 s | 11 | 52 |
| **New rule** | **3/3** | **12-14 s** | **2** | **40** |

- The 2 blips that still deploy both come right after an outage, on the edge (13:14:55 and 14:19:58).
- No hand block and no dead-spot dip deploys.
- WATCH came 87 s, 52 s and 120 s before the 3 outages (the TQ effect).

Limits:
- Only 3 outages.
- The level rule was tuned on the same data; only the weights had the leave-one-run-out check.
- No case 3 run.
- Hand blocks were made only at WATCH stops.

## When to drop the Pi Zero: the direct link is no guide (2026-12-26)

Before the drop, the rover talks to the laptop directly. That link reaches further than a Pi Zero on the ground, so
a score measured on it says DEPLOY too late. All distances below are SLAM distances on the same corridor, out leg
only, hand blocks left out. SLAM reads about 15 % more than the tape.

| Link | Clean up to | Fails |
|---|---|---|
| Direct, rover -> laptop (15:39 run, hop 1) | 54 m, TQ still ~250 | 54-60 m (outage ~58 m) |
| Pi Zero on the ground -> laptop (case 2, hop 2) | 48-51 m | 51-60 m (Pi Zero TQ 250 -> 214 -> 176, TF loss 0.3 -> 5 %) |
| Rover -> Pi Zero on the ground (case 1, hop 1) | 45 m | outage 45-48 m |

At the Pi Zero's limit (~48 m), the direct link still shows 0 % loss and TQ ~250. Every loss-based score, old or
new, would say DEPLOY at ~56-58 m, about 6-10 m past the Pi Zero's clean range.

First SLAM distance where the TQ stays under 230 for 5 s:

| Signal | Run | Distance |
|---|---|---|
| Carried Pi Zero's TQ to the laptop | case 2 run 1 | 47 m |
| Carried Pi Zero's TQ to the laptop | case 2 run 2 | 52 m |
| Laptop's TQ to the rover (direct) | direct run | 56 m |

The carried Pi Zero's own TQ crosses 230 right where its link starts to weaken. At 240 it crossed far too early
(0-37 m: noise).

Suggested split:
1. **Before the drop:** DEPLOY when the carried Pi Zero's TQ to the laptop stays under 230 for 5 s. The Pi Zero must
   be powered, in the mesh, and carried low (as after the drop). Backup for sudden loss, such as a corner: the
   Q-NEW4 DEPLOY rule.
2. **After the drop:** Q-NEW4 and its levels watch the 2-hop link. They were fitted on 2-hop data.

Limits:
- Two case 2 runs, one corridor.
- The laptop's own `batctl o` TQ to the Pi Zero (what the live view can read) was not logged. The Pi Zero's own view
  was used; check it live.

## Built (2026-12-26): Q-NEW4 + DROP, old scores kept as backup

The changes are only in the `*_zero` files and one new logger. The Pi 4 files (`comm_quality.py`, `mesh_live.py`,
`merge_distance.py`, `mesh_collect.sh`) are unchanged.

| File | Change |
|---|---|
| `comm_quality_zero.py` | Adds Q-NEW4: scales `s_n4`, `WEIGHTS_N4` (final/critic/entropy/merec/ahp), `N4State` level. Adds DROP: `DropState`, TQ to the Pi Zero < 230 for 5 s, backup Q-NEW4 DEPLOY. Adds `parse_batctl_o`, `read_tq`, `QualityZero.add_tq`, `CSV_COLS_N4`, `run_summary_n4`. Q-ZERO4 and Q-BEST4 are unchanged. |
| `tq_logger_zero.py` (new) | The laptop's `batctl o` once a second, written to `logs/tq_STAMP.csv` (time, tq_rover, tq_zero). |
| `mesh_collect_zero.sh` | Starts the TQ logger with the recording, stops it by PID, and passes `--tq` to the merge. |
| `merge_zero.py` | Adds `--tq FILE_OR_CAPTURE_FOLDER`. Adds CSV columns n4_tq_rover, n4_tq_zero, n4_s_*, n4_q_* (all 5 weight sets), n4_level, drop. Adds the Q-NEW4 + DROP block in `_score.txt`: first DROP time, reason and SLAM distance. |
| `mesh_live_zero.py` | Short terminal line: hop, TQ, TQz, TF%, TFgap, TFp95, map age, Q-NEW4 + level, DROP, and the old Z4/B4 levels as backup. The backup scores print only their DEPLOY start and end. The weight variants, v2 and the comm_score table are in the CSV only. |

Replay of the 26 Dec runs through the code (`merge_zero.py --add ... --tq data/relay/<run>`):

| Run | Q-NEW4 DEPLOY episodes | First DROP |
|---|---|---|
| case 2 run 1 | 1 (147 s, the corner outage) | 13:10:08, Pi Zero TQ 222, 47.1 m |
| case 2 run 2 | 2, both after 13:50 (the rover problem) | 13:47:33, TQ 221, 51.8 m |
| case 1 run 1 | 1 (141 s) | 14:17:36, TQ 227, 44.1 m (the Pi Zero was not carried in case 1, so this DROP means nothing) |
| direct run | 1 (82 s) | 15:47:43, backup Q-NEW4 DEPLOY, 58.3 m (no Pi Zero) |

The replay used the Pi Zero's own TQ to the laptop. Live, it is the laptop's TQ to the Pi Zero; the TQ log records
it from now on, so compare the two on the next run.

## NODE relay cycle (2026-12-27): replaces the DROP rule

How the relay node is used: it is not carried in the mesh. Only the rover and the laptop are in the mesh until
the link fails. Then you come back, drop the node, wait until it joins and settles, and move on. The 26 Dec DROP
rule (TQ to a carried Pi Zero < 230) never applied to this, so it is removed. Run case4_2 also showed that it gave
false DEPLOYs: one while the node was joining (its TQ climbs from ~10), and more after the drop (relay load).

| NODE | Rule (laptop `batctl o` + Q-NEW4 level) | What to do |
|---|---|---|
| DIRECT | the route to the rover is direct | drive |
| COME-BACK | Q-NEW4 WARNING or DEPLOY (not in the first 15 s); ends after 15 s with Q-NEW4 OK | come back 2-3 m, drop a node |
| JOINING | a new node (any originator but the rover) appears in the table | wait |
| READY | TQ to the new node >= 240 and Q-NEW4 OK, both for 10 s in a row | move on |
| RELAY | the route to the rover goes through a node (held 5 s) | drive |

`tq_logger_zero.py` now also logs the next hop to the rover and every node (`rover_via`, `nodes`). CSV: `n4_rover_via`,
`n4_nodes`, `node_state` (in place of `zero_level`). `_score.txt`: every NODE change with SLAM distance and the
settle time.

Replay of case4_2 (26 Dec, 17:37-18:06):

| Time | NODE | SLAM | Note |
|---|---|---|---|
| 17:46:17 | COME-BACK | 57.6 m | 1st corner; the user came back at ~17:46:40 |
| 17:46:51 | JOINING | 57.7 m | the Pi Zero appears, TQ 12 |
| 17:48:01 | READY | 57.7 m | settled in 70 s; the user moved at ~17:48:15 |
| 17:48:06 | RELAY | 57.7 m | |
| 17:52:57 | COME-BACK | 71.0 m | 2nd turn (outage 17:52:59-17:54:23) |
| 17:59:42 / 18:00:42 / 18:01:10 | DIRECT / RELAY / DIRECT | 55 / 45 / 38 m | way back; flapping held off by the 5 s route hold |

## NODE state to the rover (integration steps 2 + 3, 2026-12-27)
Information only: the rover does not act on it yet.
- `mesh_live_zero.py --state-out=F` writes the NODE state, Q-NEW4 level and score, TQ to the rover and hops to F
  every second (one JSON line, written and renamed).
- `node_state_pub.py F` (laptop) publishes it on `/mesh/node_state` (std_msgs/String JSON, 1 Hz, BEST_EFFORT depth 1)
  with a sequence number and the laptop's send time. NODE `NONE` = the live view has not written for 3 s.
- `node_state_listener.py CSV` (rover) logs every message (delay, messages lost from the sequence gaps) and every
  NODE / level change, and has its own link check: no message for 5 s = `LINK-LOST`, then `LINK-BACK`.
- `mesh_collect_zero.sh start` starts both (`NODE_PUB=0` to leave them out) and `stop` stops them. Rover files:
  `logs/node_state_STAMP.csv`, `logs/node_state_listener_STAMP.log`.
