# Data collection plan: comm-quality metrics after the map-transport fix

Written 2026-12-26. Goal: enough labelled data to pick the best metrics and weights (CRITIC, Entropy, MEREC, AHP)
and to tune the deployment levels for the Pi Zero 2W relay. Run this **after** the map-transport fix (step 0/1,
compression if needed), because the fix changes what "map lost" looks like.

## What the data must contain

| Need | Why | How we get it |
|---|---|---|
| Good link | Normal range of every metric | Still periods near the laptop |
| Slow decline | Lead time: which metric moves first | Drive out slowly, stop every 5 m |
| Real outages | DEPLOY must fire | Drive until the level stays at WARNING/DEPLOY for 30 s |
| Short blips | DEPLOY must NOT fire | Short blocks of 5 / 10 / 20 s at a good distance |
| Recovery | Clear times, no flapping on the way back | Drive back the same way |
| Non-distance loss | Metrics must not be just "distance" | Corner / wall (no line of sight) at a fixed distance |
| Repeats | Stability, real limits, not one-run luck | 3 runs per setup |
| Known truth | To score each metric | Marks file + rover map heartbeats |

## Equipment placement (the same every run)

- **Laptop:** fixed base spot, on a table ~1 m high, lid open, same direction every time, away from metal.
  Mark the spot on the floor.
- **Pi Zero 2W: exactly as it is deployed in the demo** (on the ground in all three cases; dragged by the rover in case 2),
  so the limits fit the real case. Every run the same: same box/case, same side up, same direction to the laptop,
  same charged power bank (low voltage makes its Wi-Fi unstable), nothing metal right next to it, no cable over it.
  Mark its spot. Expect a shorter range on the ground than at height: that is the real case.
- **Rover:** the same mount for its Wi-Fi each run. Same start spot and heading (mark it).
- **Floor marks every 5 m** along the route (tape), numbered.
- Same Wi-Fi channel; note other networks nearby once per day (`nmcli dev wifi` on the laptop).
- People: nobody between the nodes except for the planned blocks. Note anything unplanned in the marks file.

## Setups (the user's three cases, 26 Dec; hop = 2 in all of them)

| Case | Placement | Weak hop | What it shows | Runs |
|---|---|---|---|---|
| **1. Zero beside the laptop** | Pi Zero on the ground next to the laptop; the rover drives away | rover -> Pi Zero | The rover's own link getting weak | 2 |
| **2. Zero dragged by the rover** | Pi Zero on the ground, tied to the rover, dragged along | Pi Zero -> laptop (the 18 % loss hop) | The Pi Zero's weak sending (as run 164458) | 2 |
| **3. Zero at the farthest good spot** (main) | Pi Zero on the ground at the farthest spot with no loss to the laptop; the rover starts beside it and drives on until maps drop | both hops long | The real demo case | 3 |

Optional: if the demo route has a corner or a wall, drive round it in one case 3 run.
No direct-link setup: the direct link reaches much further than the Pi Zero route, so it adds nothing to the Pi Zero levels.
During every run glance at the hop column of the live view: seconds with hop 1 do not count.

**Case 2, dragging:** tie the node at the back centre of the rover with a short tight cord (it must not swing under
a wheel or the rocker-bogie); put it in a small box with a smooth flat bottom so it slides and does not flip; tape
the power bank and its cable inside (a pulled cable looks like an outage). Do a short test pull first (extra motor
load; the rover has had stalls). Wheel slip makes the odometry distance read high: use the SLAM distance for case 2.

## One run (~10-12 min), the user's timing (26 Dec)

1. Rover still at the start: **20 s**.
2. Drive out slowly (~0.15 m/s) with `rover_teleop.py`. At every 5 m mark stop for **15 s**, always the same way:
   stop, wait **2 s**, hand over the rover's Pi (its Wi-Fi antenna) for **10 s**, hand off, wait **3 s**, drive on.
3. When maps first start dropping, stop there for **30 s** (no hand).
4. Keep going until the level is WARNING/DEPLOY for 30 s in a row (outage). Stay there **60 s**.
5. Drive back the same way (stops with the same hand step).
6. Rover still at the start: **20 s**.

No marks terminal: the run name comes from `mesh_capture.sh start <name>`, the stops are found in the distance log
(rover speed 0), and the hand block is at the fixed time inside each stop (2 s to 12 s after the stop).
So keep the 2 s / 10 s / 3 s timing the same at every stop.

The rover moves only when you drive it. The scripts only record.

## Case 4: the relay cycle (one full run; NODE column, 27 Dec)

Only the rover and the laptop are in the mesh at first. The relay node is OFF (not in the mesh) while carried.

1. Rover still at the start: **20 s**. `NODE DIRECT`, `hop 1`.
2. Drive out slowly. Same stops as before (about 6 m, 15 s, hand step only at WATCH stops).
3. `NODE COME-BACK` (Q-NEW4 WARNING/DEPLOY): stop, come back **2-3 m**, put the node down and switch it on.
4. `NODE JOINING`: wait, do not move (about 60-70 s on 26 Dec; a short loss while the route switches is normal).
5. `NODE READY` (TQ to the node >= 240 and Q-NEW4 OK for 10 s): drive on. `RELAY` follows when the route goes
   through the node.
6. Next `COME-BACK`: the next node (or, with one node, stay **60 s**, then drive back). 20 s still at the start.

The Pi on the rover has its antenna at the back: driving back with the rover turned round costs ~100 TQ at the
same spot (26 Dec). Note which way it faced; do not mix the two directions when fitting scores.

## Commands (laptop)

Terminal 1, recording + live view (both Pi Zero scores):
```
cd ~/ros2_ws/tools/rover_pi && ./mesh_collect_zero.sh start --laptop-at X,Y
```
Terminal 2, per-node counters (signal, TQ, drops on rover, Pi Zero and laptop):
```
cd ~/ros2_ws/tools/relay && ./mesh_capture.sh start <setup>_<run>      # e.g. case3_1
```
Terminal 3, driving: `python3 ~/ros2_ws/tools/rover_pi/rover_teleop.py` (no marks terminal, see "One run").
Stop: Ctrl+C in terminal 1, then `./mesh_capture.sh stop` in terminal 2.

**Check before using:** `mesh_capture.sh start` turns the map-first queue on at each relay. If step 0 shows that
this queue's priority tag causes the loss, change that first, or the recording will put the tag back.

## Runs recorded

Black-box files are cut per run from the one receiver log (`blackbox_20261226_full_1303-1427.log` = all three);
node-capture folders in `data/relay/` are renamed to the real case.

| Real case | Recording stamp | Black box | Node capture folder | Notes |
|---|---|---|---|---|
| case 2, run 1 (Pi Zero dragged) | 20261226_130359 | blackbox_case2_1.log | case2_1_demo_20261226_130416 | RViz opened 13:19:19: leave out 13:19:19-13:19:50. Outage after the 90 deg corner (13:12:44-13:14:16). |
| case 2, run 2 (Pi Zero dragged) | 20261226_134104 | blackbox_case2_2.log | case2_2_demo_20261226_134120 | Use only up to 13:50 (rover problem after). No outage, no way back. |
| case 1, run 1 (Pi Zero beside the laptop) | 20261226_140735 | blackbox_case1_1.log | case1_1_demo_20261226_140751 | ESP32 hung 14:09:57-14:13:41 (rover still at ~17 m, link data fine). Dead spot ~26 m. Outage on the straight from ~47 m (SLAM), before the corner; back to the start. |
| "case 3", run 1: really a DIRECT link (hop 1 all run) | 20261226_153946 | blackbox_case3_1.log | case3_1_demo_20261226_153959 (no Pi Zero capture) | The Pi Zero was not in the mesh (no route, no ping). Outage at ~59 m (SLAM), 15:47:40-15:49:15. Not a Pi Zero run: use only as a direct-link check. |

Stops are about 6 m apart by the user's marks; the logger's distance reads 10-28 % more in every run (case 1 too, so
not only wheel slip from dragging). Measure one mark with a tape to settle which is right.
## What gets recorded and where

| Data | Source | File |
|---|---|---|
| Per-second metrics, distances, v2 + Q-ZERO4 + Q-BEST4 levels | mesh_collect_zero.sh | `merged_<stamp>.csv/.xlsx`, `_score.txt` |
| Every map / TF arrival, rover heartbeats | receiver | `tf_blackbox_hops.log` (**copy it after each run**: on 25 Dec it held only the runs from 15:55 on, the older ones were gone) |
| Per-node signal, TQ, queue and Wi-Fi drops, per-hop loss | mesh_capture.sh | `data/relay/<name>/{rover,zero,laptop}/` |
| What happened when | marks file | `marks_<date>.txt` |

## Amount

| Case | Runs | Outages | Blips |
|---|---|---|---|
| 3 | 3 | >= 3 | 9 (3 x 3) |
| 1 | 2 | >= 2 | 3+ |
| 2 | 2 | >= 2 | 3+ |

About 7 runs x 12-15 min, 1.5-2 h in total.

## How the data is used

1. Truth per second: outage = the rover sent maps (heartbeats) but none arrived for > 7 s; blip = a marked block.
2. Every raw metric (CSV, black box, node counters such as signal level) is scored on: early warning (lead time
   before an outage), separation of good and bad seconds, stability (flips), overlap with other metrics, and
   whether it is available live.
3. Best 4 metrics, their good/bad limits and weights (CRITIC, Entropy, MEREC, AHP, FINAL), fitted on some runs and
   **checked on the other runs** (not used for fitting).
4. Levels tuned so that every outage reaches DEPLOY, no blip does, and the level does not flap on the way back.

## Common mistakes to avoid

- Moving the laptop or the Pi Zero between runs (the runs can then not be compared).
- Placing the Pi Zero differently from the demo (on the ground, side up, case), or on a weak power supply.
- Not copying `tf_blackbox_hops.log` after the day (older runs cannot be replayed).
- Stopping with `mesh_collect.sh stop` (no Pi Zero columns; fix: `merge_zero.py --add`).
- Clock not synced (the script refuses; do not use `--force` for these runs: latency would be wrong).
