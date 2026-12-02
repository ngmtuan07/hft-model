# CPU contestant: Avellaneda-Stoikov + CST

Owners: Micah, Lucas. Runs on Laptop 2 in the demo.

## The model

```
r    = mid − inv·γσ²τ + α·(2·P_up(bid queue, ask queue) − 1)      CST skew only when the spread is 1 tick
half = γσ²τ/2 + ln(1 + γ/k)/γ
bid  = floor(r − half),  ask = ceil(r + half),  post-only clamped,  no quote past ±MAX_POS lots,
       imbalance gate from the LUT
```

* **Offline (Python, `model/`):** calibrate σ, k and the CST rates λ, μ, θ on a LOBSTER day; solve P_up on a 32×32
  queue grid; quantize everything to the fixed-point constants `C_INV`, `C_HALF`, `Q_RECIP`, `MAX_POS` and a 32×32 LUT
  (`hftmodel/strategy.py: fixed_point_params`). Write them as config packets at the top of `output/fpga_vectors/stream_in.hex`.
* **Online (C++, this folder):** per market update, `quote_core()` turns (best bid, best ask, queue sizes, inventory)
  into a bid and an ask in a few nanoseconds, with integer math only. `quote_core()` is `fpga/hls/quote_engine.cpp`, compiled
  for the CPU; the FPGA synthesizes the same file.

## Files

| file | what |
|---|---|
| `src/stoikov_trader.cpp` | the contestant: UDP to the exchange, model per update, order management, stale-quote sniping, `Timing` reports |
| `include/stoikov.hpp` | loads the parameters from `stream_in.hex`; inventory-in-lots rule (shared with the FPGA board contestant) |
| `tests/test_parity.cpp` | bit-exact check against the golden model + bulk-timed compute cost |
| `scripts/race_local.sh` | exchange + two of these contestants on one machine, scoreboard on :8080 |
| `scripts/contestant.sh` | one contestant pointed at an exchange on any machine (`EXCHANGE=ip:port NAME=...`) |
| `params/INTC_2012-06-21.hex` | committed model parameters (PARAM + LUT packets), the default for every contestant; regenerate with `model/scripts/export_fpga_vectors.py` (writes `output/fpga_vectors/params.hex`) |
| `model/` | the Python model copied from `hft-model`: `hftmodel/` package, `scripts/export_fpga_vectors.py`, `scripts/run_backtest.py`, tests |

Shared code is used in place, not copied: the protocol and socket helpers from `../matching-engine/include`, the
quote datapath from `../fpga/hls`.

## Build and run

```bash
make                       # build/stoikov_trader, build/test_parity
make check                 # 0 mismatches expected; prints the CPU's compute ns/update
./build/stoikov_trader --name cpu --exchange <exchange-ip>:9000     # default --params params/INTC_2012-06-21.hex
make linux                 # Linux build in Docker
```

Latency flags for Linux (same as the reference trader): `--core N --busy-poll 50 --kernel-ts --mlock`, and
`--rt PRIO` only on an isolated core. Run `../matching-engine/tools/linux_tune.sh` on Laptop 2 first.

## Behaviour per update

1. Decides only on market-flow updates (`Tob 0x10`); contestant-caused updates (`0x11`) just refresh the book.
2. `inv = round(position / qty)` lots, half away from zero.
3. `quote_core(...)` → desired bid / ask (−1 = don't quote).
4. Per side: an order already at the desired price is kept (queue priority). Otherwise cancel it and post a new
   post-only GTC at the desired price. All messages go out in one `send_batch`.
5. Stale quote (`Flash 0x12`): one IOC on the other side immediately. No model involved, and inventory limits don't apply.
6. After sending, one `Timing` message: `in_ns` (rx → model input ready), `compute_ns` (around `quote_core`), `out_ns`
   (→ handed to the kernel), `total_ns`. `--timing-every N` thins them out; `0` turns them off.

## Measured so far (M-series Mac, everything on one machine)

* Bit-exact: **0 mismatches on 100,000 INTC book updates** (and the FPGA C-simulation passes the same file).
* Compute: **~2 ns per update** bulk-timed (`make check`). Timed per call inside the race it's under one clock tick (42 ns)
  at the median and ~125 ns at p99, because the clock read costs more than the model.
* In a race the contestant's own time is ~5 µs, almost all of it the macOS `sendto` syscalls. The rest of the ~40–50 µs reaction
  measured by the exchange is the macOS UDP stack on both sides. On tuned Linux this drops to a few µs.
