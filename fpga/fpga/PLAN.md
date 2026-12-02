# FPGA plan: HLS synthesis, latency report, cycle counter

Owner: Connor. Board: Kria KV260 (XCK26 SoC: ARM cores = "PS", FPGA fabric = "PL").
The design (HLS engine, Vivado Tcl, PYNQ script) is copied into this folder from `hft-model/fpga` and is the source of truth now.
`hls/quote_engine.cpp` is also compiled into the CPU contestant (`../cpu-stoikov`), so any change here changes both sides.

> **Status 2026-11-28.** Written and checked without the board: the cycle counter (`probe/`, passes in Verilator), the board
> contestant (`board/`, bit-exact through the C model), the block design and the build containers (`vivado/`, `docker/`).
> The PS↔PL transport is an **AXI4-Stream FIFO driven by memory-mapped registers** (no DMA buffers or drivers); section 6 below
> describes the DMA option it replaced. How to build and run everything: **[KV260_BUILD.md](KV260_BUILD.md)**.

Goal: answer two questions with measured numbers:

1. **How many clock cycles does the quote engine take per book update?** From the synthesis report, confirmed in hardware.
2. **How long does the FPGA contestant take in the live race, stage by stage?** The board measures its own times and reports them to the
   exchange (format in `../matching-engine/PLAN.md`, "Self-reported timing").

---

## 0. Prerequisites (do these first; they are the long poles)

| item | why | status |
|---|---|---|
| x86-64 Linux (Ubuntu 22.04) or Windows machine, ~150 GB free disk, 32 GB RAM recommended | Vivado / Vitis HLS **do not run on macOS** (Connor's laptop is an M-series Mac) | ☐ find one: lab machine, Linux box or cloud VM |
| AMD Vivado + Vitis HLS 2023.2 or 2024.x | 2022.2+ is required by our Tcl | ☐ |
| License | The free *Vivado ML Standard* edition supports the K26 SOM. Confirm in the installer's device list | ☐ |
| Kria board files (`kv260_som`) | `kv260_bd.tcl` applies the board preset | ☐ in Vivado: *Tools → Vivado Store → Boards → Kria KV260* |
| Kria-PYNQ on the board's SD card | loading the overlay, DMA buffers, quick checks | ☐ |
| Python model env (Mac) | generates parameters + test vectors | ✅ `cpu-stoikov/model/.venv` (Python 3.11) |
| LOBSTER samples | input to the vectors | ✅ `data/lobster/` (INTC, MSFT, AAPL) |

---

## 1. Folder layout (this repo)

```
fpga/
  PLAN.md                  this file
  hls/                     ✅ quote engine (HLS), testbench, run_hls.tcl
  probe/                   ☐ cycle-counter RTL (latency_probe.v) + its testbench
  vivado/                  ✅ kv260_bd.tcl (☐ insert the probe on both streams)
  board/                   ☐ C++ contestant for the ARM (UDP <-> engine), replaces PYNQ for the race
  pynq/                    ✅ kv260_quote_engine.py (bring-up and bit-exact check only)
  reports/
    latency_report.md      ☐ the deliverable (template in section 3)
    csynth/ cosim/ impl/   ☐ raw tool reports, copied in, committed
```

---

## 2. HLS synthesis

### 2.1 Vectors and C simulation (Mac, no AMD tools)

```bash
cd cpu-stoikov/model
.venv/bin/python scripts/export_fpga_vectors.py --data ../../data/lobster --ticker INTC       # -> output/fpga_vectors, runs both checks
.venv/bin/python scripts/export_fpga_vectors.py --data ../../data/lobster --ticker INTC --max-vectors 2000 \
    --out ../../output/fpga_vectors_2k                                                       # small set for cosim
cd ../.. && make -C fpga/hls csim                                                            # must print 0 mismatches
```

Pass: **0 mismatches**. ✅ Done on this copy: 101,025 packets (100,000 book updates), 0 mismatches. The CPU contestant passes the
same file (`make -C cpu-stoikov check`). Parameters from the INTC calibration: `C_INV 677, C_HALF 32768, Q_RECIP 34318, MAX_POS 5`.
Copy `output/fpga_vectors` to the Linux box and the board; it's gitignored.

### 2.2 C synthesis (Linux box)

```bash
make -C fpga/hls hls VEC=$PWD/output/fpga_vectors        # csim -> csynth -> IP export (run_hls.tcl)
```

Target: part `xck26-sfvc784-2LV-c`, clock 3.333 ns (300 MHz), `PIPELINE II=1`, `ap_ctrl_none` (free-running, no start/done handshake).

Read `quote_engine_prj/sol1/syn/report/quote_engine_csynth.rpt` and check:

| check | where in the report | pass if | if it fails |
|---|---|---|---|
| Timing estimate | *Timing → Estimated* | ≤ 3.333 ns (plus the 27% default uncertainty margin is OK) | add a register stage: split the 48-bit `r` sum; or relax to 250 MHz (4.0 ns) |
| Initiation interval | *Latency → Interval* | **1** | look for the reason in the log (usually the LUT port or a carried dependency); the `DEPENDENCE ... false` pragma is already there |
| Latency | *Latency (cycles) min / max* | min == max (fixed; that's the point) and small (expect ~5–15) | fine either way; it's the number we report |
| Resources | *Utilization Estimates* | ~3 DSP, 1 BRAM, low LUT/FF | a 64-bit multiply mapped to many DSPs means a type is wider than needed: check `qprod_t` / `acc_t` |
| Interfaces | *Interface* | `s_in` 256-bit AXIS, `s_out` 128-bit AXIS, no `ap_ctrl` | fix the pragmas |

Also save the **schedule viewer** screenshot (Vitis HLS GUI → *Analysis*). It shows which operation takes which cycle and makes a good slide.

### 2.3 C/RTL co-simulation (RTL timing confirmed in simulation)

```bash
COSIM=1 make -C fpga/hls hls VEC=$PWD/output/fpga_vectors_2k
```

Read `sol1/sim/report/quote_engine_cosim.rpt`:
* **Status Pass**: the RTL matches the C model bit for bit on the 2k vectors.
* **Latency min / avg / max**: should equal the csynth latency. **Interval** should be 1. The latency report quotes this number,
  because it was measured on the actual RTL, not estimated.

### 2.4 Implementation (the real timing)

The csynth timing is an estimate. The real one comes after place and route:

```bash
vivado -mode batch -source fpga/vivado/kv260_bd.tcl
```

In the Vivado project: `report_timing_summary` on `impl_1`. **WNS ≥ 0** at 300 MHz is required. If it's negative,
lower `PSU__CRL_APB__PL0_REF_CTRL__FREQMHZ` (250, then 200), re-run, and record the frequency used. The latency report
converts cycles to nanoseconds at the frequency that actually closed timing, using the exact `pl_clk0` the PS generates
(it may be 299.997 MHz, not 300.000). Read it on the board: `cat /sys/kernel/debug/clk/pl0_ref/clk_rate`, or from the `.hwh`.

Known risk: `kv260_bd.tcl` has never been run. Expect to fix IP version strings and the board-part name for your release.

### 2.5 On-board bit-exact check (PYNQ)

```bash
sudo -E python3 kv260_quote_engine.py --overlay overlay/quote_engine.bit --vectors fpga_vectors
```

Pass: 0 mismatches on the full day. Record the bulk throughput and the single-packet DMA round trip it prints. The round trip
is the "Linux + Python + DMA" cost and is expected to be tens of µs; that's what section 5 replaces.

---

## 3. Latency report (deliverable: `fpga/reports/latency_report.md`)

One page, filled in as each step completes. Template:

```
Quote engine on KV260 (XCK26), Vitis HLS <ver>, Vivado <ver>, clock <f> MHz (pl_clk0 measured: <exact>)

Engine (pure compute, AXI-Stream in -> out)
  csynth latency            <N> cycles = <N / f> ns      II = 1     est. clock <x> ns
  cosim latency (RTL)       min <> / avg <> / max <> cycles
  hardware (cycle counter)  min <> / p50 <> / p99 <> / max <> cycles over <count> updates
  post-route WNS            <> ns at <f> MHz
  resources                 <DSP> DSP, <BRAM> BRAM, <LUT> LUT, <FF> FF  (<%> of the device)
  throughput                1 update per cycle = <f> M updates/s (engine), <x> M/s measured through DMA

Path inside the board (PS <-> PL), from the cycle counter
  PS write of book update -> engine input     p50 <> / p99 <> ns
  engine output -> PS sees the quote          p50 <> / p99 <> ns

Contestant in the race (self-reported, see matching-engine/PLAN.md)
  kernel rx -> update in PL | compute | quote -> order handed to kernel | total     p50 / p99 / p99.9

Comparison to the CPU contestant: same model, same inputs, bit-exact outputs
  CPU quote_core            p50 <> / p99 <> / max <> ns   (laptop 2, rdtsc around the call)
  FPGA engine               <N> cycles = <> ns, every time
```

The key claim the report supports: **the FPGA's compute time is a fixed number of cycles with zero jitter. The CPU's is shorter or
similar at the median, but has a tail.** The end-to-end race is decided mostly by the network and OS path, which the
matching-engine timing breakdown shows.

---

## 4. Cycle counter (`fpga/probe/latency_probe.v`)

### Why a separate RTL block, not a counter inside the HLS code

The engine is `ap_ctrl_none` with `II=1` and blocks on `s_in.read()`, so a `static` counter inside it only advances when a
packet arrives. It counts packets, not clock cycles. A real cycle counter must run on every clock edge, independent of the
engine. A small hand-written Verilog block that watches the AXI-Stream handshakes does that without touching the verified engine.

### Design

```
 AXI DMA MM2S ──► [probe ch A: passthrough] ──► quote_engine ──► [probe ch B: passthrough] ──► AXI DMA S2MM
                         │ in handshake                                 │ out handshake
                         ▼                                              ▼
                  free-running 64-bit counter @ pl_clk0  ──►  timestamp FIFO  ──►  latency stats  ──► AXI-Lite regs ──► PS
```

* **Passthrough channels.** Both streams pass through the probe as plain wires (combinational: `m_tdata = s_tdata`, etc.), so the probe
  adds **0 cycles**. In the Vivado block design, insert it on both AXI-Stream links. That's easier than tapping an existing
  interface net in IP Integrator.
* **Counter.** 64-bit, increments every `pl_clk0` cycle, never stops (wraps in ~1,950 years at 300 MHz).
* **Timestamp at input.** On `s_in` handshake (`TVALID && TREADY`), push `{counter, type byte, seq[23:0]}` into a 16-deep FIFO. The type
  byte is `tdata[7:0]`, the seq is `tdata[31:8]` (the packet header).
* **Latency at output.** On `s_out` handshake, pop the FIFO. Packets leave in order (one in, one out), so the popped entry is this packet's.
  `lat = counter − t_in`. Only `type == 0` (BOOK) packets update the stats; config packets are ignored.
* **Stats in registers.** last latency, last seq, count, min, max, sum (64-bit), and a histogram of 32 one-cycle bins plus one overflow bin.
  This is enough for p50/p99 on the PS side without logging every packet.

### Register map (AXI-Lite, 32-bit)

| offset | name | access | meaning |
|---|---|---|---|
| 0x00 | CTRL | RW | bit0 = clear stats (self-clearing), bit1 = enable |
| 0x04 | CNT_LO | R | counter[31:0]; reading it latches CNT_HI |
| 0x08 | CNT_HI | R | counter[63:32] latched |
| 0x0C | LAST_LAT | R | cycles, last BOOK packet |
| 0x10 | LAST_SEQ | R | seq of that packet (24 bits) |
| 0x14 | COUNT | R | BOOK packets measured |
| 0x18 | MIN | R | cycles |
| 0x1C | MAX | R | cycles |
| 0x20 | SUM_LO | R | |
| 0x24 | SUM_HI | R | |
| 0x28 | CLK_KHZ | R | build-time constant: the pl_clk0 frequency, so software never guesses |
| 0x2C | LOG_COUNT | R | BOOK packets logged since the last clear |
| 0x80–0x104 | HIST[0..32] | R | bin i = latency of i cycles, bin 32 = ≥ 32 |
| 0x2000 + 8n | LOG[n] | R | **per-message log**, 1,024-entry ring (block RAM): word 0 = seq, word 1 = latency in cycles; message k since the clear is at n = k mod 1024. Reads take 2 cycles; the probe's address space is 16 KB |

### Four things it measures

1. **Engine latency (in hardware).** `LAST_LAT` / `MIN` / `MAX` / histogram. Expected: every value equals the cosim latency (min == max).
   That's the "zero jitter" evidence.
2. **PS → PL → PS round trip in PL cycles.** The ARM program reads `CNT_LO/HI` just before handing the update to the PL and again
   right after reading the quote back. Both readings come from one clock, so no clock conversion is needed. Subtract the cost of the read itself:
   calibrate by reading the counter twice back to back 10k times and taking the median.
4. **Every message in a burst.** When packets go into the engine back to back (`--burst`), software can't read `LAST_LAT` after
   each one; the log keeps every message's latency anyway. `board_contestant --latency-bench` writes them out, one CSV row per message.
3. **Per-update match with the race.** The ARM program writes the exchange's `Tob.seq` into the packet header seq field, so `LAST_SEQ`
   ties the hardware measurement to the exchange's `trigger_seq`. This is what goes into the self-reported timing message.

### Verification of the probe itself

* **xsim testbench** (`probe/tb_latency_probe.v`): drive input handshakes, release outputs after a known delay `D` (including back-pressure
  with `TREADY` low), and check `LAST_LAT == D`, min/max/hist and FIFO order. Also check it handles back-to-back packets at II=1.
* **ILA cross-check on the board, once.** Put an ILA on the two handshakes, trigger on a BOOK packet, and count the cycles by eye. That number
  must match `LAST_LAT`.
* **Fallbacks if time runs out.** Cosim latency plus the ILA screenshot alone are already a valid hardware-latency claim, but with no
  statistics over a full run.

---

## 5. The whole Stoikov model on the FPGA

### What "the whole model" is, and where each part runs

| part | what it does | CPU contestant | FPGA today | FPGA needs |
|---|---|---|---|---|
| **Calibration** | estimate σ, k, CST rates λ/μ/θ from a day of data; solve P_up | offline, Python | offline, Python | nothing: the same parameter file. Real desks calibrate offline too |
| **Quantization** | γ, σ, τ, k, α, P_up → `C_INV`, `C_HALF`, `Q_RECIP`, `MAX_POS`, 32×32 LUT | offline, Python | same file | nothing |
| **Quote datapath** | reservation price with inventory, optimal half-spread, CST skew, imbalance gate, post-only clamps, inventory limits | `quote_core` | ✅ `quote_core` in HLS, II=1, bit-exact | synthesis + timing closure (section 2) |
| **Parameter load** | get the constants into the engine | `load_model(stream_in.hex)` | ✅ PARAM + LUT config packets on the stream | send the first 1,025 packets of `stream_in.hex` at start-up |
| **Inventory** | position in shares from fills → lots | `inv_lots()` from FILL reports | ☐ an input word (`w5`) supplied by software | phase A: ARM computes it with the same `inv_lots()` rule. Phase B: in fabric |
| **Order management** | keep an order at the desired price, else cancel + new post-only | `plan()` in `stoikov_trader.cpp` | ☐ | phase A: ARM, a direct port of `plan()`. Phase B: in fabric |
| **Stale-quote snipe** | IOC at the flash price, opposite side | `snipe()` | ☐ | phase A: ARM. Phase B: in fabric (trivial) |
| **Message I/O** | parse `Tob`/`Flash`/`ExecReport`, build `NewOrder`/`Cancel`/`Timing` | sockets | ☐ | phase A: ARM sockets. Phase C: MAC + UDP in fabric (KR260 only) |

So the **Stoikov math is already complete in hardware**. What's missing is the trading logic around it: inventory, order management, sniping, I/O.

### Phase A: ARM runs the trading logic, fabric runs the model (needed for the race)

The board contestant (below) is `cpu-stoikov/src/stoikov_trader.cpp` with exactly one change: the `quote_core(...)` call becomes
"write BOOK packet to the PL, read the quote back". Reuse the CPU contestant's code directly:
* `#include "stoikov.hpp"` for `load_model()` (parameters to send at start-up) and `inv_lots()` (same rounding rule),
* copy `plan()`, `snipe()`, `on_report()` and the `Timing` send unchanged.

Behaviour is then identical to the CPU contestant by construction. The only difference is where the quote is computed, which is
exactly what the demo compares. Bonus baseline: the same binary with the CPU `quote_core` (no PL) is the "ARM in software" contestant.

### Phase B: trading logic in the fabric (if time allows; only matters for wire-to-wire)

Extend the HLS engine so a BOOK packet goes in and ready-to-send order messages come out:

1. **FILL packet type (3):** `w1 = signed shares`. The engine keeps `position` in a register and computes `inv` with a reciprocal
   multiply (`LOT_RECIP` in the PARAM packet, like `Q_RECIP`), rounding half away from zero to match `inv_lots()`. Add it to the Python
   golden model first, then to `quote_engine.cpp`.
2. **Order manager:** per side registers `{live, px, coid}`, next coid. After `quote_core`: keep / cancel / cancel+new exactly as `plan()`.
   Output up to 4 actions per update: `{kind, side, px, coid}`. ACK/REJECT/CANCELLED packets update `live`.
3. **Message builder:** output the 32-byte `NewOrder`/`Cancel` images directly (fixed offsets, `trigger_seq = seq`). Then the ARM only forwards bytes.
4. **Snipe:** FLASH packet type → one IOC image, no `quote_core`.
5. **Verification:** extend `export_fpga_vectors.py` to emit FILL/ACK packets and expected order images from the Python
   backtest, and extend the testbench and `cpu-stoikov/tests/test_parity.cpp` to the same vectors. Both sides must agree on every order, not just every quote.

Cost: still II=1 and a handful of cycles more. The order manager is a few comparators and registers. The win only shows on a board with
networking in the fabric, so it isn't needed for the KV260 race.

### Phase C: wire to wire (out of scope for the KV260)

KR260 (SFP+ wired to the PL): 10G MAC + IP/UDP parser for the 32-byte messages in front of the engine, and the message builder from phase B
straight into the transmit path. The ARM leaves the hot path entirely.

---

## 6. Board contestant (`fpga/board/`), phase A, needed so the FPGA can race

The race needs a program on the ARM that speaks the exchange's 32-byte UDP protocol. It's the CPU contestant with the PL doing the quote:

* C++, single thread, busy-polling one UDP socket. Start from `cpu-stoikov/src/stoikov_trader.cpp`; protocol and socket helpers from
  `matching-engine/include` (incl. the new `Timing` message).
* At start-up: send the PARAM + LUT packets from `output/fpga_vectors/stream_in.hex` to the PL.
* On `Tob 0x10`: build the 256-bit BOOK packet (`seq = Tob.seq`, `inv = inv_lots(position, qty)`), send it to the PL, wait for the
  128-bit quote, then run `plan()` exactly as the CPU contestant does and send.
* On `Flash 0x12`: send the IOC immediately (no PL needed), matching the CPU contestant.
* **PS ↔ PL transport, in order of preference:**
  1. Simple-mode AXI DMA driven from C++ through `/dev/mem` or UIO (poll the status register, no interrupts, no Python). Reuses the current block design.
  2. If DMA setup cost dominates, replace the DMA with an AXI-Lite register window around the engine (write 6 words, poll a valid bit,
     read 2 words). This needs a small HLS wrapper and a block design change; do it only if (1) measures > ~5 µs.
* After the orders are sent, send one `Timing` message (`matching-engine/include/proto.hpp`): `in_ns` = kernel rx → update in PL,
  `compute_ns` = probe cycles ÷ clock, `out_ns` = quote read back → order handed to the kernel, `total_ns`, plus `compute_cycles`
  and `clk_khz` from the probe. The exchange already accepts these, and the scoreboard shows the cycle count.
* Tune the ARM side the same way as laptop 2: pin to a core, busy poll, kernel receive timestamps (`--kernel-ts`) and `mlock`.

Be realistic about the result: the KV260's Ethernet port is wired to the PS, not the PL, so every message crosses the ARM's Linux network stack.
The ARM A53 is slower than the laptop's CPU, so **the FPGA contestant will probably lose the end-to-end race**. Its compute will be
a fixed handful of nanoseconds; its total will be dominated by Linux on the ARM. The demo is built around showing exactly this
breakdown (see the matching-engine plan). Racing wire to wire needs the KR260 (SFP+ wired to the PL) with a MAC and UDP parser in the fabric,
which is out of scope for now.

---

## 7. Order of work and checkpoints

| # | step | done when | needs |
|---|---|---|---|
| 1 | ✅ copy `hft-model/fpga` here, generate vectors, csim | 0 mismatches (done: 100,000 updates) | Mac |
| 2 | get a Linux box with Vivado/Vitis + board files | `vitis_hls -version` works | install takes hours, **start now** |
| 3 | csynth + cosim | II=1, timing estimate met, cosim Pass, latency recorded | 2 |
| 4 | probe RTL + xsim testbench | testbench passes, including back-pressure | Vivado (xsim) |
| 5 | block design with probe, bitstream | post-route WNS ≥ 0, `.bit` + `.hwh` | 3, 4 |
| 6 | PYNQ bring-up | 0 mismatches on the full day, probe min == max == cosim latency | board, 5 |
| 7 | ILA cross-check | one screenshot matching `LAST_LAT` | 5 |
| 8 | C++ board contestant | registers with the exchange, places orders, sends Timing messages | 6, matching engine step 3 |
| 9 | fill in `reports/latency_report.md` | every line filled | 3–8 |

| 10 | phase B (optional): FILL packets, order manager, message builder in HLS | extended vectors, 0 mismatches on orders | 3 |

If time runs short, steps 1–6 plus the report make a complete story ("this many cycles, every time, bit-exact on a full trading day").
Steps 8–9 are what put the FPGA in the live race.
