# Communication quality v2: calibration (48 recordings / runs, 8898 seconds, 8732 with the sender running)

Post-swap (Pi sends): 27 recordings 18-22 Dec; pre-swap (laptop sends): 21 runs of 25 Oct.

## 1. Which TF PDR and which TF latency

Seconds with no map for > 6 s: 1309. Prediction set (backstop not yet firing): 7492 seconds, 537 of them followed by the backstop within 10 s.

| Metric | perfect score while no map > 6 s | AUC: backstop within 10 s |
|---|---|---|
| TF PDR (receiver) | 34 % (445 of 1309) | 0.580 |
| TF PDR on-time | 25 % (327 of 1309) | 0.613 |
| TF latency (receiver avg) | 15 % (191 of 1309) | 0.874 |
| TF latency p95 | 3 % (34 of 1309) | 0.870 |

## 2. Weights (60 s segments, 135 of them: S_gap by the project gap rule, the others the mean per-second S)

| Method | map_gap | map_lat | tf_pdr | tf_lat |
|---|---|---|---|---|
| subjective | 0.450 | 0.250 | 0.100 | 0.200 |
| AHP | 0.467 | 0.277 | 0.095 | 0.160 |
| CRITIC | 0.309 | 0.216 | 0.202 | 0.273 |
| Entropy | 0.254 | 0.195 | 0.168 | 0.382 |
| MEREC | 0.268 | 0.209 | 0.229 | 0.295 |

AHP consistency ratio CR = 0.011 (OK, < 0.10).

Kendall tau of the segment ranking vs subjective: AHP 0.99, CRITIC 0.96, Entropy 0.95, MEREC 0.95
Sensitivity, subjective weights each +/-20 % at random (2000 trials): worst Kendall tau 0.973.

## 3. Early-warning rules, replayed second by second (persistence 3 s, clear after 5 s)

76 backstop events (map age > 7 s) in 2.43 h with the sender running.

| Rule | events warned >= 2 s ahead | median lead s | false alarms | false / hour | time in warning |
|---|---|---|---|---|---|
| Q < 0.95 | 59 / 76 | 26 | 74 | 30.5 | 41.5 % |
| Q < 0.90 | 57 / 76 | 22 | 49 | 20.2 | 35.6 % |
| Q < 0.85 | 52 / 76 | 18 | 37 | 15.3 | 32.6 % |
| Q < 0.80 | 44 / 76 | 17 | 30 | 12.4 | 30.1 % |
| Q < 0.75 | 41 / 76 | 13 | 27 | 11.1 | 27.1 % |
| Q < 0.70 | 37 / 76 | 14 | 21 | 8.7 | 25.3 % |
| Q < 0.60 | 28 / 76 | 10 | 22 | 9.1 | 22.4 % |
| TF lat p95 > 300 ms | 54 / 76 | 22 | 52 | 21.4 | 30.1 % |
| TF lat p95 > 500 ms | 47 / 76 | 20 | 38 | 15.7 | 25.1 % |
| TF lat p95 > 1000 ms | 39 / 76 | 13 | 27 | 11.1 | 20.4 % |
| TF PDR on-time < 95 % | 21 / 76 | 11 | 58 | 23.9 | 18.8 % |
| TF PDR on-time < 90 % | 20 / 76 | 12 | 55 | 22.7 | 18.1 % |
| TF PDR on-time < 80 % | 19 / 76 | 10 | 38 | 15.7 | 16.5 % |
| map lat > 500 ms | 50 / 76 | 20 | 58 | 23.9 | 32.3 % |
| map lat > 1000 ms | 42 / 76 | 14 | 29 | 12.0 | 20.0 % |
| map lat > 2000 ms | 27 / 76 | 5 | 14 | 5.8 | 11.5 % |
| map age > 4.0 s | 17 / 76 | 12 | 6 | 2.5 | 18.3 % |
| map age > 4.5 s | 8 / 76 | 11 | 6 | 2.5 | 17.4 % |
| map age > 5.5 s | 3 / 76 | 5 | 16 | 6.6 | 16.0 % |
| TQ < 200 | 59 / 76 | 42 | 19 | 7.8 | 47.5 % |
| TQ < 180 | 56 / 76 | 42 | 27 | 11.1 | 42.4 % |
| TQ < 150 | 54 / 76 | 33 | 34 | 14.0 | 38.7 % |
| COMBINED: Q < 0.80 or any hard limit | 55 / 76 | 23 | 48 | 19.8 | 34.8 % |
| COMBINED: Q < 0.70 or any hard limit | 55 / 76 | 23 | 48 | 19.8 | 34.8 % |
| WARNING: Q < 0.60 or 2+ hard limits | 43 / 76 | 16 | 27 | 11.1 | 27.8 % |

### The live rules (comm_quality.WarningState, the code the monitor runs)

| Level reached | events warned >= 2 s ahead | median lead s | no backstop within 30 s | per hour | time at this level or above | raised on a healthy link |
|---|---|---|---|---|---|---|
| WATCH | 61 / 76 | 13 | 51 | 21.0 | 40.5 % | 5 |
| WARNING | 50 / 76 | 8 | 49 | 20.2 | 19.5 % | 1 |

Persistence (COMBINED: Q < 0.80 or any hard limit):

| persist s | warned | median lead s | false alarms | false / hour |
|---|---|---|---|---|
| 1 | 62 / 76 | 20 | 72 | 29.7 |
| 2 | 60 / 76 | 20 | 69 | 28.4 |
| 3 | 55 / 76 | 23 | 48 | 19.8 |
| 5 | 51 / 76 | 23 | 35 | 14.4 |
| 8 | 47 / 76 | 21 | 29 | 12.0 |

