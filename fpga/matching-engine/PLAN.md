# Matching engine: complete plan

Owner: **Connor** (the matching engine has no separate owner). Micah/Lucas help with the network and benchmark runs, since they
own Laptop 2. Everything here runs from this repo. The code was copied from `hft-model/exchange` and extended.

Status key: ✅ done and verified · ☐ to do

---

## 0. Setup for the demo

```
                     ┌──────────────────────────────┐
                     │ Laptop 1 (Connor's Mac)      │
                     │ exchange + scoreboard :8080  │
                     └──────────────┬───────────────┘
                                    │ Ethernet
                              ┌─────┴─────┐
                              │  switch   │   same model, same cable length on both contestant ports
                              └──┬─────┬──┘
        ┌────────────────────────┘     └──────────────────────┐
┌───────┴────────────────────┐                ┌──────────────┴───────────────┐
│ Laptop 2 (Micah/Lucas)     │                │ KV260 (Connor)               │
│ cpu-stoikov/stoikov_trader │                │ ARM: fpga/board contestant   │
│ quote_core on the CPU      │                │ quote_core in the fabric     │
└────────────────────────────┘                └──────────────────────────────┘
```

Both contestants run the same model, bit-exact: the same `quote_core` source and the same parameter file. See `../cpu-stoikov/README.md`.

---

## 1. What exists now

| piece | status | where |
|---|---|---|
| Matching engine: price-time book, post-only, IOC, cancels | ✅ unit tests pass | `include/book.hpp`, `tests/test_book.cpp` |
| LOBSTER replay as background flow, snapshot reconciliation | ✅ INTC replay matches LOBSTER's top of book **100.0000%** (624,039 messages) | `src/exchange.cpp`, `include/lobster.hpp` |
| 32-byte UDP protocol | ✅ + new `Timing` (0x04) message | `include/proto.hpp` |
| Race judging on the exchange clock (quote races + stale-quote snipes) | ✅ | `judge()`, `snipe()` in `src/exchange.cpp` |
| **Self-reported timing**: receive, join with the exchange's own reaction time, derive network time, stats, CSV log | ✅ tested in a local race: 1,340 reports joined, 0 invalid | `on_timing()` in `src/exchange.cpp`, `--timing-log` |
| Live scoreboard incl. new **"Where the time goes"** panel | ✅ snapshot JSON checked live, JS syntax-checked | `ui/scoreboard.html` |
| Results analysis: verdict with 95% CI, latency table, stage breakdown, plots | ✅ | `analysis/compare.py` |
| CPU A-S/CST contestant | ✅ races locally, sends `Timing` | `../cpu-stoikov/` |
| Nanosecond clock on macOS (was 1 µs ticks) | ✅ `CLOCK_UPTIME_RAW` on macOS | `include/util.hpp` |
| Three machines over Ethernet | ☐ | section 3 |
| FPGA contestant | ☐ | `../fpga/PLAN.md` section 5 |
| Repeated benchmark runs + demo script | ☐ | sections 6, 7 |

---

## 2. Local setup (one machine), done once per machine

```bash
# from the repo root
make -C matching-engine                       # build/exchange, trader, test_book, udp_pingpong
make -C matching-engine test verify           # tests pass; verify prints "top_of_book_exact": 100.0000
make -C cpu-stoikov check                     # needs output/fpga_vectors (see ../README.md quick start)
cpu-stoikov/scripts/race_local.sh             # two A-S contestants, scoreboard http://localhost:8080
cpu-stoikov/model/.venv/bin/python matching-engine/analysis/compare.py output/race_local
```

Sanity checks that prove the judging works (both done once already):
* Identical contestants → about a 50/50 split of stale quotes.
* `B_DELAY_NS=20000` (20 µs handicap on B) → A wins ~all stale quotes. Seen: **404 / 404**. B's self-reported `out` stage
  shows the extra ~20 µs, and its network time stays the same as A's. So the breakdown puts the delay in the right stage.

---

## 3. Three machines over Ethernet ☐

| # | step | how | done when |
|---|---|---|---|
| 3.1 | Hardware | one gigabit switch, identical cables, a USB-C Ethernet adapter on each laptop (same model on both laptops if possible) | link lights on all three |
| 3.2 | Static IPs on a private subnet | e.g. 10.0.0.1 exchange, 10.0.0.2 Laptop 2, 10.0.0.3 KV260; Wi-Fi off during runs | `ping` both ways |
| 3.3 | Exchange listens on the wire | `./build/exchange run --host 0.0.0.0 --port 9000 --http 8080 ...`; allow UDP 9000 through the macOS firewall | contestant gets `HelloAck` |
| 3.4 | Network floor per link | `udp_pingpong --server` on Laptop 1; `--client` from Laptop 2 and from the KV260 | both round trips written down |
| 3.5 | Remote CPU contestant | `stoikov_trader --exchange 10.0.0.1:9000 --params ...` on Laptop 2 (copy `output/fpga_vectors/stream_in.hex` over) | it trades, scoreboard shows it |
| 3.6 | **Fairness check** | CPU contestant on Laptop 2 *and* one on the KV260's ARM (same binary built for aarch64), then **swap their cables/switch ports** and repeat | both runs ~50/50 for the same software, **or** a known, stable gap explained by the ARM being slower. Either way, the setup itself is shown to be unbiased by the swap |

Notes:
* The Mac as exchange adds ~40 µs of macOS UDP stack to every reaction, equally for both, but with a noisy tail. If a Linux
  box is available, run the exchange there: `--busy-poll 50 --kernel-ts --core N` and `tools/linux_tune.sh`.
* Building the CPU contestant on the KV260 (`make -C cpu-stoikov` on the board, Ubuntu aarch64) also gives the
  "same software on the ARM alone" baseline. It shows how much the fabric changes compared with the ARM running the model in software.

---

## 4. Self-reported timing (✅ implemented; spec for the FPGA side)

Every contestant sends, after its orders for an update, one 32-byte `Timing` message (`include/proto.hpp`):

| field | CPU (`stoikov_trader`) | FPGA board contestant |
|---|---|---|
| `trigger_seq` | the `Tob`/`Flash` seq | same |
| `in_ns` | kernel rx timestamp (`--kernel-ts`, Linux) or user rx → `quote_core` called | kernel rx → book update written to the PL |
| `compute_ns` | around `quote_core` | probe `LAST_LAT` ÷ clock (match `LAST_SEQ` to `trigger_seq`) |
| `out_ns` | `quote_core` returns → `send_batch` returns | quote read back → `sendto` returns |
| `total_ns` | kernel/user rx → `send_batch` returns (end to end, not a sum) | same |
| `compute_cycles`, `clk_khz` | 0, 0 | probe cycles, `CLK_KHZ` register |

Durations only, so the machines' clocks never need syncing. The exchange:
1. stores its own measured reaction per `(contestant, seq)` in `judge()` (first message only, quote and flash),
2. on `Timing`: looks up that reaction. If `total_ns` > reaction, the report is impossible and is counted as `invalid`. Otherwise it adds
   `network_ns = reaction − total_ns` and the four stages to per-contestant histograms,
3. publishes p50/p99 of each stage in the scoreboard snapshot (`timing`), full percentiles in `summary.json`, and one row per
   report in `--timing-log` CSV:
   `contestant,name,trigger_seq,kind,first,exch_reaction_ns,in_ns,compute_ns,out_ns,total_ns,network_ns,compute_cycles,clk_khz,valid`.

`Timing` never affects judging. It goes through the same latency-slider hold queue as the contestant's orders, so ordering is preserved.

---

## 5. Deciding who is fastest (✅ `analysis/compare.py`)

Three levels, in order of authority:

1. **Who won (exchange clock only).** Stale quotes won, with a 95% Wilson confidence interval. Declare a winner only if the CI
   excludes 50%. Also quote races won, fills, fills/s and first-in-line fills (the "who gets more orders filled per second" number).
2. **Reaction time (exchange clock).** p50 / p99 / p99.9 and jitter (p99.9 − p50), stale-quote and quote reactions kept separate.
3. **Where the time goes (self-reported).** Median and p99 of network, in, compute, out per contestant. For the FPGA, the cycle range from the probe.

Controls that make the comparison trustworthy:
* Fairness run with the cable swap before each FPGA session (3.6).
* Same LOBSTER window (`MSG`, `START`, `DUR`, `SPEED`) for every reported run.
* Bit-exact parity: `make -C cpu-stoikov check` and `make -C fpga/hls csim` both 0 mismatches on the same vectors (✅ on the Mac).
  On the board: the PYNQ check (fpga plan 2.5).
* At least 3 runs per configuration; report the spread across runs.

---

## 6. Remaining engineering work ☐

| # | task | owner | detail |
|---|---|---|---|
| 6.1 | `scripts/bench.sh` | Connor | runs N races with one config (names, MSG, START, DUR, SPEED, SNIPE_MS), each into `output/bench/<config>/run<k>/`, then `compare.py` on each and a combined table (mean ± spread of win share, p50, p99) |
| 6.2 | Remote-contestant mode for `race_local.sh` | Connor | `REMOTE=1`: start only the exchange on `0.0.0.0` and print the command line for each contestant machine |
| 6.3 | ✅ Automated timing-join test (now `tests/integration.sh` I2/I3 + `tests/test_judge.cpp`) | Connor | script: race with `B_DELAY_NS=20000`; assert `invalid == 0`, A wins > 95% of stale quotes, B's `out_ns` p50 − A's ≈ 20 µs ± 5 |
| 6.4 | Third contestant on the scoreboard | Connor | for the "ARM software alone" baseline next to CPU and FPGA. Up to 8 contestants and 4 colours already work; check the hero bar layout with 3 |
| 6.5 | Linux exchange host (optional) | Connor | if a Linux box shows up: `make linux` builds it, run with the tuning flags; reduces noise for everyone |
| 6.6 | Tuned Laptop 2 | Micah/Lucas | Linux if possible: `tools/linux_tune.sh`, `--core --busy-poll 50 --kernel-ts --mlock` |

---

## 7. Demo (~10 minutes)

| time | segment | on screen | point being made |
|---|---|---|---|
| 0:00 | **The setup** | photo/diagram of the three machines | a real NASDAQ day (INTC, 2012-06-21) replayed live; two machines run the same model and race for the same orders |
| 1:00 | **Same model** | `make check` output: 0 mismatches on 100k updates, both sides | the race is about speed, not strategy |
| 2:00 | **Fairness** | scoreboard: the cable-swap result | the wiring isn't biased |
| 3:00 | **The race** | scoreboard live: CPU vs FPGA, stale quotes won, fills/s | who wins end to end, by how much, with its confidence interval |
| 5:00 | **Where the time goes** | the breakdown panel, live | the model takes nanoseconds on both; the race is decided by the network stack and the OS on each side |
| 6:30 | **Compute head to head** | `compute_hist.png` + the FPGA latency report | FPGA: N cycles every time (zero jitter). CPU: ~2 ns typical, with a tail |
| 7:30 | **Sensitivity** | drag the extra-latency slider | how many µs decide a race; why firms pay for FPGAs and colocation |
| 8:30 | **What it would take to win wire to wire** | one slide | KR260 (network port wired to the fabric), MAC + UDP parser in hardware; kernel bypass on the CPU side |
| 9:30 | Q&A | | |

Backups (prepare before the day): a screen recording of a full run; the `output/` folder of the best rehearsal (summary.json,
timing.csv, results.md, plots) to show offline. If the FPGA contestant isn't ready: CPU vs the ARM-only baseline live, plus the FPGA
latency report (cycles, bit-exact on a full day).

Rehearsal checklist: machines on wall power, static IPs, firewall rule, `udp_pingpong` run, fairness run done, scoreboard full screen
on the projector, notifications off, Wi-Fi off.

---

## 8. Order of work

| # | step | done when | owner |
|---|---|---|---|
| 1 | local setup | ✅ tests, verify 100%, local race, compare.py | Connor |
| 2 | `Timing` message end to end (exchange + CPU) | ✅ 0 invalid, handicap shows up in the right stage | Connor |
| 3 | network bring-up (3.1–3.5) | Laptop 2 trades against the exchange over Ethernet | Connor + Lucas |
| 4 | 6.1–6.3 (bench script, remote mode, timing test) | one command produces the results table for 3 runs | Connor |
| 5 | fairness run (3.6) | cable swap shows no setup bias | Connor + Lucas |
| 6 | FPGA contestant joins | it trades and sends `Timing` with cycle counts | Connor (fpga plan) |
| 7 | 3 runs per configuration | results table filled | everyone |
| 8 | demo script + two rehearsals + backup recording | demo runs in under 10 min twice in a row | everyone |
