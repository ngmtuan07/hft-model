# CPU vs FPGA market-making race

Two machines run the same Avellaneda-Stoikov + Cont-Stoikov-Talreja market maker and race each other on a live
replay of a real NASDAQ day. The exchange judges who reacts first on its own clock. Each contestant also reports
where its time went (receive, compute, send), so the demo shows both who won and why.

```
                 matching-engine/  (Laptop 1: exchange + scoreboard)
                    ▲  UDP, 32-byte messages  ▲
        cpu-stoikov/ (Laptop 2)          fpga/ (KV260: ARM + quote engine in fabric)
```

| folder | what | plan / docs |
|---|---|---|
| [matching-engine/](matching-engine/) | C++ exchange: LOBSTER replay, price-time matching, race judging, self-reported timing, live scoreboard, results analysis | [PLAN.md](matching-engine/PLAN.md), [README.md](matching-engine/README.md) |
| [cpu-stoikov/](cpu-stoikov/) | CPU contestant running the model, plus the Python model (calibration, parameter export) | [README.md](cpu-stoikov/README.md) |
| [fpga/](fpga/) | HLS quote engine, Vivado block design, cycle counter, board contestant | [PLAN.md](fpga/PLAN.md), [README.md](fpga/README.md) |

* **Two machines, two CPU contestants, live scoreboard:** [TWO_CPU_TEST.md](TWO_CPU_TEST.md)
* **Unit tests and benchmarking plan:** [TEST_AND_BENCHMARK_PLAN.md](TEST_AND_BENCHMARK_PLAN.md). Run them: `make test`, `make check`, `make integration`
* **Building for and running on the KV260:** [fpga/KV260_BUILD.md](fpga/KV260_BUILD.md)

**Same model on both sides, by construction.** The CPU contestant compiles `fpga/hls/quote_engine.cpp`, the
file the FPGA synthesizes. Both load the same parameters: `cpu-stoikov/params/INTC_2012-06-21.hex` (committed; identical to the config packets at the top of the
FPGA's `stream_in.hex`). Both are checked
bit for bit against the Python golden model on 100,000 real INTC book updates.

## Quick start (one machine, macOS or Linux)

```bash
# 1. Python model + data (Python 3.11-3.13; numba doesn't support 3.15 yet)
cd cpu-stoikov/model
python3.11 -m venv .venv && .venv/bin/pip install -e '.[dev]'
scripts/download_lobster_sample.sh INTC MSFT AAPL 10          # -> data/lobster/ at the repo root

# 2. calibrate on INTC, export parameters + test vectors, run both bit-exact checks (FPGA csim + CPU)
.venv/bin/python scripts/export_fpga_vectors.py --data ../../data/lobster --ticker INTC
cd ../..

# 3. matching engine checks
make -C matching-engine test verify

# 4. local race with the scoreboard at http://localhost:8080, then the results table and plots
cpu-stoikov/scripts/race_local.sh
cpu-stoikov/model/.venv/bin/python matching-engine/analysis/compare.py output/race_local
```

Outputs (gitignored) go to `output/`, data to `data/`.

---

## Decision-time demo (M4 Max vs FPGA)

```bash
python3 demo/demo.py          # snapshot at http://localhost:8090
python3 demo/demo.py -live    # continuous updates
```
Setup and troubleshooting: [demo/README.md](demo/README.md).

---

## Demo runbook: benchmarks and the live race

The setup this was last run on (29 Nov 2026): the **Mac** (M4 Max) runs the exchange, the scoreboard and the CPU contestant; the
**KV260** is on a direct Ethernet cable (Mac `192.168.10.1`, board `ubuntu@192.168.10.2`, files in `~/race/`). Swap in your own
addresses if the network differs. Do steps 1–3 before the audience arrives; steps 4–6 are the demo.

| step | what it shows | time |
|---|---|---|
| 1. Tests | everything is bit-exact and the RTL passes | 1 min |
| 2. Board bring-up | the fabric is loaded and computes the same quotes as the CPU | 2 min |
| 3. Benchmarks, no network | engine time per message: fabric, ARM software, Mac | 5 min |
| 4. Live race | three contestants on the scoreboard, judged on engine time | 1–10 min |
| 5. Handicap demo | the latency slider: a few µs decide who wins | 2 min |
| 6. Results | tables and plots from the saved runs | 1 min |

### 0. Once per machine

* **Mac:** the quick start above (Python venv, LOBSTER data, `output/fpga_vectors/`). Verilator (`brew install verilator`) for the RTL
  tests. Docker Desktop only if you need to rebuild the board program.
* **Board program** (only after changing `fpga/board/` or `cpu-stoikov/include/`): `fpga/docker/build_board.sh`, then copy it over:
  ```bash
  scp fpga/board/build-kv260/board_contestant fpga/board/load_overlay.py fpga/board/demo.sh ubuntu@192.168.10.2:race/
  scp -r fpga/vivado/overlay output/fpga_vectors cpu-stoikov/params/INTC_2012-06-21.hex ubuntu@192.168.10.2:race/
  ```
* **Bitstream** (only after changing `fpga/hls/`, `fpga/probe/`, `fpga/mailbox/` or `fpga/vivado/`): `fpga/docker/run_vivado.sh hls`, then
  `fpga/docker/run_vivado.sh bitstream`. It must print a post-route WNS ≥ 0. All of this is in [fpga/KV260_BUILD.md](fpga/KV260_BUILD.md).

### 1. Tests (Mac)

```bash
make test          # matching engine, order manager, protocol, cycle-counter + mailbox RTL sims
make check         # + bit-exact HLS csim, CPU and board-program checks on 100k INTC updates, Python model tests
```

Expect `all ... tests passed`, `0 mismatches`, `all latency_probe tests passed` and `all axi_mailbox tests passed (307 packets)`.

### 2. Board bring-up (KV260, after every power-up)

```bash
ssh ubuntu@192.168.10.2
cd ~/race
./demo.sh     # fast AXI4 mailbox design; stays loaded until reboot
sudo ./board_contestant --engine pl --selftest fpga_vectors  # every golden vector through the real fabric
```

The self-test must show `0 mismatches, 0 packing differences` over 100,000 updates, engine cycles `min == max == 11`
(44 ns at 250 MHz, zero jitter), and a round trip p50 of about 300 ns.

> **Always load the overlay first.** `board_contestant` refuses to touch the fabric if nothing was loaded since boot, or if the
> loaded design doesn't match `--pl-path` (default `mailbox`; the legacy FIFO design in `overlay_fifo/` needs `--pl-path fifo`).
> Reading addresses that the loaded design doesn't use freezes the whole board until a power cycle.

### 3. Benchmarks with no networking

Golden vectors go straight into each engine; there's no Ethernet, no exchange and no network stack. Each run writes one CSV row
per message.

**On the board:**
```bash
sudo ./board_contestant --engine pl --latency-bench fpga_vectors --csv kv260-mbox.csv              # fabric, one message at a time
sudo ./board_contestant --engine pl --latency-bench fpga_vectors --csv kv260-mbox-burst.csv --burst 16
./board_contestant      --engine sw --latency-bench fpga_vectors --csv kv260-arm-sw.csv             # same model, ARM software
```
The single-message fabric run also writes `kv260-mbox-stages.csv`, which splits each round trip into ARM→fabric, engine,
fabric→ARM and ARM read, all timed on the fabric's 4 ns clock.

**On the Mac:**
```bash
make -C fpga/board latency                                   # -> output/latency/<host>-sw.csv (Mac software engine)
scp 'ubuntu@192.168.10.2:race/kv260-*.csv' output/latency/
/usr/local/bin/python3 fpga/board/latency_summary.py output/latency/*.csv \
    --md fpga/reports/latency_table.md --out output/latency  # table + engine_cycles.png + roundtrip_cdf.png
```
`latency_summary.py` needs pandas and matplotlib: use any Python that has them, such as the model venv.

What to expect, from [fpga/reports/latency_table.md](fpga/reports/latency_table.md):

| engine | engine time | round trip p50 |
|---|---|---|
| KV260 fabric, mailbox, one at a time | 11 cycles = **44 ns, min = max** | 410 ns |
| KV260 fabric, mailbox, bursts of 16 | 44 ns | 165 ns per message |
| KV260 fabric, legacy FIFO path | 44 ns | 1.27 µs |
| KV260 ARM software | – | 219 ns |
| Mac M4 Max software | – | below one 42 ns clock tick |

The fabric's compute time is fixed and has zero jitter. The time to get data from the ARM into the fabric and back is what
dominates the round trip.

### 4. Live race on the scoreboard

Three contestants run the same model: the Mac CPU, the KV260 fabric and the KV260 ARM in software. Quote races are judged on the
engine time each contestant reports (`--judge reported`), so the Mac's loopback advantage and the board's slow link drop out of
the comparison. Start them in this order.

**Mac, terminal 1: the exchange and scoreboard**
```bash
EX_FLAGS="--judge reported --tie-ns 42" WAIT=3 DUR=60 SNIPE_MS=0 matching-engine/scripts/serve.sh
```
Open http://localhost:8080. The replay waits until all three contestants have registered. For the live demo, use a longer `DUR`
(default 600 s) and leave out `SNIPE_MS=0` to keep the stale-quote races running alongside.

**Mac, terminal 2: CPU contestant**
```bash
EXCHANGE=127.0.0.1:9000 NAME=cpu-mac cpu-stoikov/scripts/contestant.sh
```

**Board, two shells** (overlay already loaded in step 2):
```bash
sudo ./board_contestant --engine pl --name fpga-kv260 --exchange 192.168.10.1:9000 --params INTC_2012-06-21.hex \
     --core 3 --busy-poll 50 --kernel-ts --mlock
sudo ./board_contestant --engine sw --name arm-kv260  --exchange 192.168.10.1:9000 --params INTC_2012-06-21.hex \
     --core 2 --busy-poll 50 --kernel-ts --mlock
```

The last run (`output/race-reported-mailbox/`) gave these results:
* **Fabric vs ARM software on the same board:** the fabric's engine was faster on 215 of 215 updates.
* **Mac vs fabric:** Mac faster 76%, tie 19.6%, fabric faster 4.4%.
* **Engine times:** fabric 44 ns with min = max; ARM p50 203 ns; Mac p50 below one tick, p99 167 ns.

**Arrival judging:** run the same commands without `EX_FLAGS`. The exchange then judges on whose order arrives first. The
Mac wins almost every race this way, because its contestant talks to the exchange over loopback and the board's link adds about
500 µs. That result measures the network, not the engines.

### 4b. Variant: a second CPU on Ethernet to the Mac

Use this to race a second CPU machine (Laptop 2), cabled to the Mac's exchange, alongside the board. These are the changes from
step 4:

**1. Network.** The board already uses one Mac Ethernet port (`en11`, `192.168.10.x`). Either:
* **(recommended) one switch:** Mac, board and laptop all on it, all in `192.168.10.x` (e.g. laptop `192.168.10.3`). Every remote
  contestant then has the same kind of path to the exchange, which an arrival race needs.
* **or a second USB-Ethernet adapter** on the Mac, on its own subnet: Mac `10.0.0.1`, laptop `10.0.0.2`, mask `255.255.255.0`, no
  gateway. Fine for judging on engine time; for an arrival race the two links can differ.

Check from the laptop: `ping <mac-ip-on-that-link>`. If the laptop can't connect, allow `exchange` in the macOS firewall.

**2. Commands.**
```bash
# Mac: the exchange. WAIT=4 adds the laptop as a fourth contestant
# (or keep WAIT=3 and leave out the Mac's own contestant)
EX_FLAGS="--judge reported --tie-ns 42" WAIT=4 DUR=60 SNIPE_MS=0 matching-engine/scripts/serve.sh

# Laptop 2 (Linux: add the tuning flags; macOS: leave out FLAGS)
EXCHANGE=<mac-ip-on-that-link>:9000 NAME=laptop2 FLAGS="--core 2 --busy-poll 50 --kernel-ts --mlock" \
    cpu-stoikov/scripts/contestant.sh
```
The board commands are the same as in step 4.

**3. Judging on engine time (`--judge reported`) barely changes.** The Ethernet hop isn't counted; the laptop competes on its
compute time. The one setting to revisit is `--tie-ns`: 42 matches the Mac's 41.7 ns clock tick. If the Mac's contestant isn't
racing and the laptop runs Linux (much finer clock), use `--tie-ns 0`.

**4. Judging on arrival becomes meaningful.** Drop the Mac's own contestant (`WAIT=3` with laptop, fabric and ARM, and no
`EX_FLAGS`). Every contestant is then off the exchange machine, so the race compares real network paths and is no longer a
loopback-vs-cable mismatch. Before trusting the result:
* Use the one-switch layout, so the paths are equivalent.
* Run two identical CPU contestants on that same layout first ([TWO_CPU_TEST.md](TWO_CPU_TEST.md)). They should split about
  50/50; if they don't, the network is biased.
* Expect the board's socket path (about 50 µs to send) to matter more than its 44 ns engine.

### 5. Handicap demo (Mac only, no board needed)

```bash
matching-engine/scripts/demo.sh     # two identical CPU contestants, scoreboard at http://localhost:8080
```
Drag one card's **extra latency** slider to a few µs. Within seconds, the "last 100 stale quotes" bar flips to the other
contestant. The "where the time goes" panel shows the delay landing under network, not compute.

### 6. Results

```bash
cpu-stoikov/model/.venv/bin/python matching-engine/analysis/compare.py output/serve-<timestamp>
```
The exchange also writes `summary.json` to that folder, with wins, fills and timing per contestant, and `timing.csv` with
every self-reported engine time.

### If something goes wrong

| symptom | fix |
|---|---|
| board freezes (SSH dead, no ping) | power-cycle it, then step 2. Cause: the fabric was read before the matching overlay was loaded |
| `no overlay loaded since boot` / `the loaded overlay ... is the fifo design, but --pl-path is mailbox` | run `load_overlay.py` for the design you want, or pass the matching `--pl-path` |
| board can't reach the exchange | `ping 192.168.10.1` from the board; check the macOS firewall allows `exchange` |
| board has no internet (apt, pip) | on the Mac: `sudo sysctl net.inet.ip.forwarding=1` and the pf NAT rule (reset by a Mac reboot) |
| `exchange: bind ... Address already in use` | `pkill -f "exchange run"` |
| more | [TWO_CPU_TEST.md](TWO_CPU_TEST.md) section 7, [fpga/KV260_BUILD.md](fpga/KV260_BUILD.md) |
