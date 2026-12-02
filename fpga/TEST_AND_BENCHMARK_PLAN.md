# Unit tests and benchmarking: plan

Owner: Connor, with Micah/Lucas for the CPU contestant's tests and Laptop 2 runs.
Goal: every claim in the demo ("same model", "fair setup", "X wins by Y µs", "N cycles every time") is backed by a test
that passes or a benchmark that is repeatable.

Status key: ✅ exists and passes · ☐ to do

---

## Part 1: Unit tests

### 1.1 Unit tests (status 2026-11-28)

`make test` at the repo root runs all of these in ~30 s with no data; `make check` adds the bit-exact checks and the Python tests.

| # | suite | command | covers | status |
|---|---|---|---|---|
| | matching engine | `make -C matching-engine test` | price-time priority, resting remainders, post-only and IOC, cancel/reduce, best price, background vs contestant priority, flat-map vs reference book, random book invariants, reconciliation, histogram percentiles (10) | ✅ |
| U1 | wire protocol | `matching-engine/tests/test_proto.cpp` | every field offset the FPGA hard-codes, type codes, little-endian, **golden bytes** of one of each message in `tests/fixtures/messages.hex` (`make fixtures` regenerates after an intended change) | ✅ |
| U2/U3 | judging + timing join | `matching-engine/tests/test_judge.cpp` on `include/judge.hpp` (moved out of `exchange.cpp`) | earliest arrival wins; only the first message counts; races scored once; out-of-window seqs; flash first-arrival; no latency for updates never sent (**fixed an old bug**: a stale send time from an earlier lap of the ring could be used); Timing OK / INVALID / UNMATCHED, slot reuse, flash + second place (10) | ✅ |
| U4 | latency slider | `matching-engine/tests/test_hold.cpp` on `include/hold.hpp` (moved out of `exchange.cpp`) | immediate when no delay; release at arrival + delay; order kept when the slider is lowered; lanes released by time; Timing stays behind its orders (5) | ✅ |
| U5/U6 | order manager + snipes | `cpu-stoikov/tests/test_orders.cpp` on `OrderManager` in `include/stoikov.hpp` (moved out of the trader; now shared with the FPGA board contestant) | post both sides; keep unchanged; cancel+replace; gated side; 4 messages; partial/full fills; reject/cancel; late fill on a replaced order; snipe IOC both sides; unique coids past 4096; inventory rounding (11) | ✅ |
| U7 | cycle counter RTL | `make -C fpga/probe lint sim` (Verilator 5; `xsim` target for Vivado) | fixed latency at II=1 (min = max), output back-pressure, overflow bin, config packets ignored, disable, 64-bit counter read | ✅ |
| U9 | board contestant packets | `make -C fpga/board selftest` | the board program's packing + config load + engine, through the HLS C model: 100,000 vectors bit-exact, 0 packing differences | ✅ |
| | replay correctness | `make -C matching-engine verify` | full INTC day = LOBSTER's top of book, 100.0000% | ✅ |
| | CPU / FPGA parity | `make -C cpu-stoikov check`, `make -C fpga/hls csim` | both = Python golden model on 100,000 INTC updates | ✅ |
| | Python model | `pytest cpu-stoikov/model/tests` | calibration, P_up, A-S skew, fixed vs float, gate, backtest accounting (11 pass, 1 skipped: hftbacktest not installed) | ✅ |
| U8 | HLS cosim | `fpga/docker/run_vivado.sh cosim` | RTL = C model on 2k vectors, latency min = max | ☐ needs Vivado (fpga/KV260_BUILD.md) |
| U10 | board on hardware | `board_contestant --engine pl --selftest` | the real fabric bit-exact on 100k vectors; probe min = max | ☐ needs the board |

### 1.2 Integration tests (scripted races)

`tests/integration.sh` (or `make integration`), ~3 minutes, results in `output/integration/`:

| # | race | pass if | status |
|---|---|---|---|
| I1 | two identical contestants, 30 s | stale-quote share's 95% CI contains 50%; no invalid timing | ✅ (312 / 293) |
| I2 | B handicapped 20 µs | A wins > 95%; B's `out` p50 − A's = 20 ± 5 µs | ✅ (404 / 404; +19.2 µs) |
| I3 | B slowed 1 ms by the **scoreboard slider** | A wins > 95%; B's network +0.8–1.3 ms; `out` unchanged | ✅ (404 / 404; network +1.03 ms) |
| I4 | contestants send no Timing | race works, timing n = 0 | ✅ |
| I5 | SIGINT mid-run | summary.json, timing.csv, exchange.log written and parseable | ✅ |
| I6 | **FPGA board contestant** (`--engine model`) vs CPU contestant | both trade, valid timing, no cycle counts (the C model has no counter) | ✅ (221 / 183; CI contains 50%) |

### 1.3 Still to do (unit/integration)

* I7 on the race network: the same I1–I3 with contestants on two machines (`serve.sh` + `contestant.sh`), checked by hand with
  `compare.py` until the bench tooling (T1/T2) exists.
* A C++ unit test that drives a full `Exchange` without sockets is not planned: the integration races cover it.

---

## Part 2: Benchmarking

### 2.1 What gets measured, at which level

| level | what | tool | status |
|---|---|---|---|
| B1 matching engine | messages/s, ns/message, p99, p99.9 | `make -C matching-engine bench` (26–28 M msg/s on an M1 in `hft-model`) | ✅ exists; rerun on this Mac and the exchange machine |
| B2 model compute, CPU | ns per `quote_core`, bulk-timed | `make -C cpu-stoikov check` (1.9–2.0 ns on this Mac) | ✅; run on Laptop 2 |
| B3 model compute, FPGA | cycles per update | csynth report, cosim report, probe registers on the board | ☐ `fpga/PLAN.md` sections 2–4 |
| B4 network floor | UDP round trip per link | `matching-engine/build/udp_pingpong --server` / `--client` | ✅ tool exists; ☐ run per link |
| B5 end to end | races won, reaction p50/p99/p99.9, where the time goes | `matching-engine/scripts/bench.sh` + `analysis/aggregate.py` | ✅ tooling (tested local, sweep, remote); ☐ the real runs |
| B6 per message, **no networking** | FPGA engine cycles per message (cycle counter + its per-message log), ARM↔fabric round trip, the same for the ARM and Laptop 2 in software | `board_contestant --latency-bench` + `fpga/board/latency_summary.py` | ✅ tooling (model/sw tested); ☐ `--engine pl` on the board |

### 2.2 Race benchmark matrix

Fixed for every run so results compare: INTC 2012-06-21, `SPEED=10`, `DUR=120`, `SNIPE_MS=50` (~2,400 stale quotes per run,
enough for a ±2% CI), parameters `cpu-stoikov/params/INTC_2012-06-21.hex`. Two replay windows to show the result isn't
window-specific: `START=10:00:00` and `START=13:00:00`. **3 runs per configuration per window**, plus one warm-up run that is discarded.

| config | contestants | where | purpose |
|---|---|---|---|
| C0 | cpu vs cpu | one machine, loopback | baseline: the judging is fair (≈ 50/50) |
| C1 | cpu vs cpu | Laptop 2 + a third machine, both remote from the exchange | network setup is fair (≈ 50/50) |
| C1s | same as C1, **cables / switch ports swapped** | | rules out a port or cable bias |
| C2 | handicap sweep: B_DELAY_NS = 0, 1k, 2k, 5k, 10k, 20k, 50k, 100k | one machine | calibration curve: win share vs latency gap. Reading the CPU-vs-FPGA win share off it converts a win share into a µs difference |
| C3 | cpu (Laptop 2) vs fpga (KV260) | demo network | **the headline result** |
| C4 | cpu (Laptop 2) vs arm-only (KV260 running the CPU contestant in software) | demo network | shows what the fabric changes compared with the ARM alone |
| C5 | tuned vs untuned Laptop 2 (`FLAGS="--core 2 --busy-poll 50 --kernel-ts --mlock"`, Linux) | demo network | how much OS tuning buys, compared with the hardware difference |

### 2.3 Tools (✅ all written and tested on one machine)

| # | tool | does |
|---|---|---|
| T1 ✅ | `matching-engine/scripts/bench.sh` | takes a config name + env (names, START, runs), runs warm-up + N runs. Each run goes to `output/bench/<config>/<window>/run<k>/` with `meta.json`: git hash, OS, CPU model, compiler, all flags, start time, the machines' `udp_pingpong` floor. Then runs `compare.py` on each run |
| T2 ✅ | remote mode for T1 | `REMOTE=1`: start only the exchange and print the contestant commands (as `serve.sh` does); waits for them, then continues the loop. Contestants run with `DURATION` long enough for all runs |
| T3 ✅ | `matching-engine/analysis/aggregate.py` | reads every run of a config: mean ± sd across runs of win share, reaction p50/p99/p99.9 and each stage's p50, into `output/bench/summary.csv` and `summary.md` |
| T4 ✅ | sweep plot (in T3) | C2: stale-quote win share vs handicap, with the CI band. The FPGA result (C3) is drawn on it as a horizontal line, and where they cross gives the equivalent µs difference |

### 2.3b Commands for each configuration

```bash
# C0 local fairness, C2 handicap sweep (one machine)
CONFIG=C0-local matching-engine/scripts/bench.sh
CONFIG=C2-sweep SWEEP="-20000 -5000 -2000 0 1000 2000 5000 10000 20000 50000 100000" RUNS=2 matching-engine/scripts/bench.sh

# C1 / C1s fairness on the network: CPU contestants on two machines, neither on the exchange machine
#   on each contestant machine:  LOOP=1 EXCHANGE=<exchange-ip>:9000 NAME=<name> cpu-stoikov/scripts/contestant.sh
CONFIG=C1-net MODE=remote NOTES="laptop2 port 1, laptop3 port 2" matching-engine/scripts/bench.sh
CONFIG=C1s-net-swapped MODE=remote NOTES="cables swapped" matching-engine/scripts/bench.sh

# C3 CPU vs FPGA, C4 CPU vs ARM software (KV260: LOOP=1 BIN=./board_contestant FLAGS="--engine pl" ... or "--engine sw")
CONFIG=C3-cpu-vs-fpga MODE=remote matching-engine/scripts/bench.sh
CONFIG=C4-cpu-vs-arm MODE=remote matching-engine/scripts/bench.sh

# all configurations in one table; C3's FPGA share on the C2 calibration curve
cpu-stoikov/model/.venv/bin/python matching-engine/analysis/aggregate.py output/bench
cpu-stoikov/model/.venv/bin/python matching-engine/analysis/aggregate.py output/bench/C2-sweep --mark "FPGA=output/bench/C3-cpu-vs-fpga:fpga"

# B6 per-message latency without networking (fpga/KV260_BUILD.md section 5)
make -C fpga/board latency                                   # this machine's CPU (run on Laptop 2 too)
sudo ./board_contestant --engine pl --latency-bench fpga_vectors --csv kv260-pl.csv     # on the KV260
```

Each run is in `output/bench/<config>/w<HHMMSS>/run<k>/` (summary.json, timing.csv, logs, meta.json, results.md); warm-up runs
go under `warmup/` and are excluded. `aggregate.py` writes `runs.csv`, `summary.csv/.md`, and for sweeps `sweep.md/.png`.
Note: on one machine, identical contestants repeat the same split run after run (the stale-quote schedule is seeded and the send
order rotates fairly), so local runs show ~0 spread; across machines the spread is real.

### 2.4 Procedure for every benchmark session

1. All machines on wall power, Wi-Fi off (if using Ethernet), other apps closed, notifications off.
2. `git pull && make check` on every machine; the same git hash everywhere (recorded in `meta.json`).
3. `udp_pingpong` on each link; write the floor into the session notes.
4. C0 then C1 + C1s first. **If C1 isn't ≈ 50/50 (CI contains 50%), stop and fix the setup before running C3.**
5. Then the configs for the session, 3 runs each per window.
6. Run `aggregate.py` and commit `output/bench/summary.md` (and only that; raw runs stay local) with the session date in the message.

### 2.5 Acceptance criteria

| claim in the demo | backed by | pass |
|---|---|---|
| same model on both | U-parity: `cpu-stoikov check` + `fpga/hls csim` + board PYNQ check | 0 mismatches each |
| the setup is fair | C0, C1, C1s | CI contains 50% in all three |
| who wins | C3, 3 runs × 2 windows | CI excludes 50% in all 6 runs, same winner each time |
| by how much | C2 sweep + C3 | stated as "equivalent to N µs of extra latency" with the run-to-run spread |
| where the time goes | `timing.csv` from C3 | `invalid == 0`; stage medians stable to ±20% across runs |
| FPGA compute is fixed | B3 | cosim min = max, probe histogram a single bin |

---

## Order of work

| # | step | owner |
|---|---|---|
| 1 | ✅ U1 (proto offsets + fixtures) | Connor |
| 2 | ✅ U5/U6 refactor + tests (`OrderManager`) | Connor |
| 3 | ✅ `tests/integration.sh` I1–I6 + root `make test` / `make check` | Connor |
| 4 | ✅ T1–T4 bench tooling; ☐ run C0, C2 on one machine | Connor |
| 5 | ✅ U2–U4 refactor + tests | Connor |
| 6 | network session: B4, C1, C1s, C5 | Connor + Lucas |
| 7 | FPGA session: B3, C3, C4 | Connor |
| 8 | final aggregate tables + sweep plot for the slides | everyone |
