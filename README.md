# hft-model

A classic market-making model, backtested on LOBSTER order book data, with a
bit-exact fixed-point kernel built into FPGA fabric and raced on an AMD Kria KV260.

This project asks whether speed is what makes a high-frequency market maker profitable, and how much of
that speed comes from the code versus the network. It calibrates and backtests market-making models on
free LOBSTER NASDAQ data, then implements the quoting logic several ways (pure Python, numba, C++, and a
fixed-point engine in FPGA fabric on an AMD Kria KV260). Each version is checked bit for bit against the
Python model. A small C++ exchange replays the historical order book over UDP and judges live races
between implementations. The write-ups of the strategy results and the speed comparison are linked under
[Results](#results).

## Key findings

* **The FPGA decides in 44 ns, every time:** 0 cycles of jitter on 100,000 of 100,000 INTC updates, all bit-exact.
  ([latency.md](fpga/output/latency/latency.md))
* **The network dominates.** The FPGA board reaches the exchange in 705 µs, 655 µs of it network: ~16,012× its
  decision time. ([final comparison](docs/final_comparison/table.md))
* **OS tuning buys the tail.** Tuned Linux C++ reacts in 2.4–2.8 µs at the median, and its p99.9 drops from 1.4–2.6 ms
  untuned to 20–36 µs. ([exchange/README.md](exchange/README.md))
* **Compiled code wins races.** C++ beat Python in 43 of 52 races judged on arrival at the exchange.
  ([final comparison](docs/final_comparison/table.md))
* **Speed only pays with the maker rebate.** The penny model loses at every latency without it; with it, it breaks even
  at roughly 1–2 ms. ([SPEED_VALUE.md](bench/SPEED_VALUE.md))

## Background

* **Avellaneda & Stoikov (2008)**: reservation price and optimal spread for a market maker with inventory risk.
* **Cont, Stoikov & Talreja (2010)**: queueing model of the limit order book. It gives
  P(next mid move is up | bid queue, ask queue), which skews the A-S reservation price.
* **LOBSTER**: NASDAQ message-level data (https://lobsterdata.com).
* **hftbacktest**: an independent backtester used to cross-check results (https://github.com/nkaz001/hftbacktest).

```
LOBSTER csv ─► lobster.py ─► calibration.py ─► cst.py (P_up table)
                    │              │                   │
                    │              ▼                   ▼
                    │        strategy.py: as_cst_quote (float)  ──►  backtest.py (own engine)
                    │                     as_cst_quote_fx (Q16) ──►  fpga.py ─► vectors ─► fpga/hls (C++/HLS)
                    └──────► hbt.py ─► hftbacktest (cross-check)
synthetic.py: CST simulator that writes LOBSTER-format data (tests, demos)
```

## Folder layout

| folder | what |
|---|---|
| `hftmodel/` | Python package: LOBSTER loader, calibration, CST queue model, strategies, backtest engine, fixed-point kernel |
| `scripts/` | research scripts: backtests, edge studies, lead-lag, FPGA vector export, data download |
| `bench/` | benchmarks and result builders: model speed, pitch results, value of speed, final comparison |
| `tests/` | Python tests for `hftmodel/` |
| `exchange/` | C++ exchange (LOBSTER replay over UDP, matching, race judging), C++ and Python traders, Linux tuning tools. See [exchange/README.md](exchange/README.md) |
| `fpga/` | CPU-vs-FPGA race project. See [fpga/README.md](fpga/README.md) |
| `fpga/matching-engine/` | the exchange and scoreboard used for the CPU-vs-FPGA race |
| `fpga/cpu-stoikov/` | CPU contestant, plus its copy of the Python model used to export parameters and test vectors |
| `fpga/fpga/` | FPGA contestant: HLS quote engine, AXI mailbox and cycle-counter RTL, Vivado block design and bitstreams, board software, Docker build scripts |
| `fpga/hls/` | HLS quote engine that `scripts/export_fpga_vectors.py` checks in C simulation |
| `fpga/output/` | measured FPGA latency runs and race logs |
| `docs/` | result write-ups: [pitch_results/](docs/pitch_results/) and [final_comparison/](docs/final_comparison/) |

`data/` (LOBSTER downloads) and `output/` (script outputs) are created locally and not committed.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[hbt,dev]'
```

Requirements:
* Python (version range in `pyproject.toml`). The install pulls numpy, numba, pandas, scipy and matplotlib;
  `hbt` adds hftbacktest and `dev` adds pytest.
* A C++17 compiler (clang or gcc) and `make`, for `exchange/` and `fpga/`.
* Optional: Verilator for the mailbox and cycle-counter RTL tests (skipped if missing), Docker for the Linux builds,
  and AMD Vivado/Vitis to rebuild the bitstream (see [fpga/fpga/KV260_BUILD.md](fpga/fpga/KV260_BUILD.md)).

## Data

```bash
scripts/download_lobster_sample.sh INTC MSFT 10
```

This saves the free 2012-06-21 samples (about 8 MB per zip) to `data/lobster/`. Other available samples are AAPL, AMZN and GOOG
at levels 1/5/10, plus AAPL/MSFT/SPY at levels 30/50. CST's queue model is written for
**large-tick** stocks, where the spread is almost always one tick. Use INTC or MSFT to
test the CST signal. AAPL/GOOG/AMZN have wide spreads in ticks, so the skew is rarely active there.

## Run

```bash
.venv/bin/python scripts/run_backtest.py --synthetic                 # no download needed
.venv/bin/python scripts/run_backtest.py --data data/lobster --ticker INTC --alphas 0 0.5 1
.venv/bin/python scripts/run_backtest.py --data data/lobster --ticker INTC --hbt            # + hftbacktest
.venv/bin/python scripts/run_backtest.py --data data/lobster --ticker INTC --fixed-point    # FPGA kernel
.venv/bin/python -m pytest -q tests
```

The runner skips the first and last 5 minutes. It calibrates on the next `--calib-min`
minutes and backtests the rest of the day out of sample. It writes `output/report_<T>.json`,
`backtest_<T>.png` (PnL, inventory and mid price) and `calibration_<T>.png` (the fill intensity fit, plus the CST
model next to the empirical P_up).

## Tests

Run from the repo root after [Setup](#setup). The tests marked *data* need `data/lobster/` (see [Data](#data)).

```bash
.venv/bin/python -m pytest -q tests              # Python model
make -C exchange test                            # C++ exchange: order book and matching
make -C exchange test-quote                      # data: C++ trader quotes exactly like the penny kernel
make -C fpga test                                # race exchange, protocol, order manager (+ RTL if Verilator is installed)
make -C fpga check                               # data: test + bit-exact CPU/FPGA checks on the golden vectors
make -C fpga/hls csim VEC=$PWD/output/fpga_vectors   # data: run scripts/export_fpga_vectors.py first
```

`make -C fpga check` needs the vectors from `fpga/cpu-stoikov/model/scripts/export_fpga_vectors.py` and runs the
CPU contestant's Python tests only if `fpga/cpu-stoikov/model/.venv` exists. Both steps are in the
[fpga/README.md](fpga/README.md) quick start. With the root venv instead:

```bash
cd fpga/cpu-stoikov/model
PYTHONPATH=. ../../../.venv/bin/python scripts/export_fpga_vectors.py --data ../../../data/lobster --ticker INTC
PYTHONPATH=. ../../../.venv/bin/python -m pytest -q tests
```

## Results

* **Strategy and the value of speed:** [docs/pitch_results/README.md](docs/pitch_results/README.md), full tables in
  [docs/pitch_results/summary.md](docs/pitch_results/summary.md), and [bench/SPEED_VALUE.md](bench/SPEED_VALUE.md).
* **Speed of every implementation** (Python, numba, C++, tuned Linux, FPGA fabric, FPGA board), with what can and
  can't be compared: [docs/final_comparison/table.md](docs/final_comparison/table.md).
* **Exchange and Linux tuning measurements:** [exchange/README.md](exchange/README.md).
* **FPGA per-message latency:** [fpga/output/latency/latency.md](fpga/output/latency/latency.md).
* **Research notes** (adverse selection, taker test, lead-lag, defensive signal): [docs/RESEARCH.md](docs/RESEARCH.md).

## Reproducing the results

All commands run from the repo root and need `data/lobster/` (see [Data](#data)).

| result | how |
|---|---|
| backtests and research notes | the commands in each section of [docs/RESEARCH.md](docs/RESEARCH.md) |
| pitch results (`docs/pitch_results/`) | `python bench/pitch_results.py sweep --tickers INTC` (one run per ticker), then `python bench/pitch_results.py robust` and `python bench/pitch_results.py figures`. Details in [docs/pitch_results/README.md](docs/pitch_results/README.md) |
| C++ vs Python race | `make -C exchange`, then `./exchange/scripts/race_py_vs_cpp.sh`. The published runs used Linux binaries under WSL (`BIN=build-linux`) |
| decision-time benchmarks | the commands listed in [docs/final_comparison/raw/machine.json](docs/final_comparison/raw/machine.json); they write into `docs/final_comparison/raw/` |
| final comparison table and charts | `.venv/bin/python bench/final_comparison.py` (reads the committed result files only) |
| tuned vs untuned Linux | [exchange/README.md](exchange/README.md), Phase 2 |
| FPGA latency and the CPU-vs-FPGA race | need a KV260: [fpga/fpga/KV260_BUILD.md](fpga/fpga/KV260_BUILD.md) and [fpga/README.md](fpga/README.md) |

Model details, backtest assumptions and the research notes (strategy results, adverse selection, taker test, SPY lead-lag, defensive signal, FPGA path) are in [docs/RESEARCH.md](docs/RESEARCH.md).
