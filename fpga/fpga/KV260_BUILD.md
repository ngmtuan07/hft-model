# Building and running on the KV260

Everything the KV260 needs is in this folder and compiles once you have the two build environments below.
Everything here has now run in Vivado and on the board. Section 6 is the original pre-hardware checklist.

There are three things to build, each in a different place:

| what | where it runs | built with | output |
|---|---|---|---|
| **board contestant** (C++, the program on the ARM) | KV260 ARM, Ubuntu 22.04 | aarch64 Ubuntu 22.04 container (Mac with Docker Desktop is fine) | `fpga/board/build-kv260/board_contestant` |
| **quote engine IP** (HLS) | the fabric | Vitis HLS 2023.2, **x86-64 Linux** | `fpga/hls/quote_engine_prj/sol1/impl/ip` + reports |
| **bitstream** (engine + cycle counter + AXI4 mailbox + PS; legacy: FIFO) | the fabric | Vivado 2023.2, **x86-64 Linux** | `fpga/vivado/overlay/quote_engine.{bit,hwh}` |

```
Mac (or any machine)                          x86-64 Linux + Vivado/Vitis 2023.2            KV260 (Kria Ubuntu 22.04 + PYNQ)
--------------------                          ----------------------------------            ---------------------------------
export vectors (Python)  ──output/fpga_vectors──►  run_vivado.sh hls / probe / bitstream
build_board.sh ──board_contestant──────────────────────────────────────────────────────────►  load_overlay.py quote_engine.bit
                                                        overlay/quote_engine.{bit,hwh} ────►  board_contestant --selftest vectors/
                                                                                              board_contestant --engine pl (race)
```

---

## 1. Board contestant container (do this first; ~5 minutes)

On the Mac: start **Docker Desktop**, then from the repo root:

```bash
fpga/docker/build_board.sh
```

It builds an aarch64 Ubuntu 22.04 image (`fpga/docker/Dockerfile.board`), compiles `board_contestant` statically for the
Cortex-A53, prints `file` output (expect `ELF 64-bit LSB executable, ARM aarch64, statically linked`), and runs the C-model
self-test inside the container (expect `0 mismatches, 0 packing differences`).

On an x86 Linux host instead: enable arm64 emulation once (`docker run --privileged --rm tonistiigi/binfmt --install arm64`),
then the same command. Or build on the board itself: `sudo apt install g++ make && make -C fpga/board kv260-native`.

---

## 2. Vivado / Vitis HLS environment (the long pole: several hours)

**You need:** an x86-64 Linux machine (Ubuntu 22.04 recommended; a lab machine or a cloud VM with 8+ cores, 32 GB RAM, 150 GB disk),
an AMD account, and internet access.

1. **Download** the *AMD Unified Installer for FPGAs & Adaptive SoCs 2023.2: Linux Self Extracting Web Installer* from
   amd.com → Support → Downloads → Vivado (Archive → 2023.2). Version 2023.2 because `fpga/hls/run_hls.tcl` uses the
   `vitis_hls` command, which later releases replace.
2. **Generate an install config** (choose only what we need, ~60 GB instead of ~200 GB):
   ```bash
   chmod +x FPGAs_AdaptiveSoCs_Unified_2023.2_*_Lin64.bin
   ./FPGAs_AdaptiveSoCs_Unified_2023.2_*_Lin64.bin --keep --noexec --target ./installer
   cd installer
   ./xsetup -b AuthTokenGen            # log in with your AMD account
   ./xsetup -b ConfigGen               # product: "Vitis" (includes Vivado and Vitis HLS)
   ```
   Edit the generated `~/.Xilinx/install_config.txt`: `Destination=/tools/Xilinx`; under devices keep **only Zynq UltraScale+ MPSoC**
   (the K26 SOM is one); turn off the other families, DocNav and Vitis embedded platforms you don't need.
3. **Install:**
   ```bash
   sudo mkdir -p /tools/Xilinx && sudo chown $USER /tools/Xilinx
   ./xsetup --agree XilinxEULA,3rdPartyEULA --batch Install --config ~/.Xilinx/install_config.txt
   ```
4. **License:** none needed. The K26 device is supported by the free Standard edition. If Vivado says the part is unlicensed,
   check that Zynq UltraScale+ was selected in step 2.
5. **Container (optional but recommended):** the tools stay on the host; the container supplies the exact OS libraries.
   ```bash
   docker build --platform linux/amd64 -t kv260-vivado -f fpga/docker/Dockerfile.vivado fpga/docker
   ```
   `fpga/docker/run_vivado.sh` mounts `/tools/Xilinx` read-only and runs each step inside. To skip Docker, set `NO_DOCKER=1`
   (the host then needs the libraries listed in the Dockerfile: `libtinfo5 libncurses5 ...`).
6. **Check:** `fpga/docker/run_vivado.sh shell` then `vivado -version && vitis_hls -version`.

Copy the repo (with `output/fpga_vectors/`, which is gitignored) to the Linux machine:
`rsync -a quant-fall-2026/ linuxbox:quant-fall-2026/` from the Mac, or clone and rerun the vector export there.

---

## 3. Tool steps on the Linux machine

From the repo root, in order:

| command | does | check |
|---|---|---|
| `fpga/docker/run_vivado.sh hls` | C simulation (100k vectors) + synthesis + IP export | `0 mismatches`; `fpga/reports/csynth/quote_engine_csynth.rpt`: Interval **1**, latency min = max, estimated clock ≤ 3.33 ns |
| `fpga/docker/run_vivado.sh cosim` | RTL co-simulation (export 2k vectors first: fpga/PLAN.md 2.1) | `Pass`; RTL latency equals the csynth latency |
| `fpga/docker/run_vivado.sh probe` | cycle-counter testbench in xsim | `all latency_probe tests passed` |
| `fpga/docker/run_vivado.sh bitstream` | block design (fast AXI4 mailbox path, `kv260_bd.tcl`) + implementation + bitstream | prints `post-route WNS: ... ns`; must be ≥ 0. Writes `fpga/vivado/overlay/` and `fpga/reports/impl/` |
| `fpga/docker/run_vivado.sh bitstream-fifo` | LEGACY block design (AXI-Stream FIFO path, `kv260_bd_fifo.tcl`), kept for comparison | writes `fpga/vivado/overlay_fifo/` and `fpga/reports/impl_fifo/` |
| `make -C fpga/mailbox sim` | mailbox RTL testbench (Verilator) | `all axi_mailbox tests passed` |

If **timing fails** (negative WNS): set `pl_mhz 250` at the top of `fpga/vivado/kv260_bd.tcl` and rerun `bitstream` (the cycle counter
and software pick up the new clock automatically).

If the **block design script errors** (most likely on the first run; it has never been run): open `fpga/vivado/kv260_qe/kv260_qe.xpr`
in the Vivado GUI, look at the failing step, and fix the property name or IP version in the Tcl. The likely spots, in order:
`axi_fifo_mm_s` property names, the width converters' TKEEP/TSTRB settings, `assign_bd_address` segment names for `probe_0`.

---

## 4. Board setup (once)

1. Flash **Kria Ubuntu 22.04** to the SD card, boot, log in (`ubuntu` / set a password).
2. Install **Kria-PYNQ** (used only to load the bitstream and set the PL clock):
   ```bash
   git clone https://github.com/Xilinx/Kria-PYNQ.git && cd Kria-PYNQ && sudo bash install.sh -b KV260
   ```
3. Network: Ethernet to the switch; give it a static address on the race network (e.g. `10.0.0.3`).
4. Copy over: `board_contestant`, `fpga/board/load_overlay.py`, `fpga/vivado/overlay/`, `output/fpga_vectors/`,
   `cpu-stoikov/params/INTC_2012-06-21.hex`.

---

## 5. On the board, every session

```bash
# load the fabric (stays loaded until reboot); checks the cycle counter and the PS<->PL path, sets the clock,
# and records which overlay is loaded in /run/kv260-overlay (board_contestant refuses a mismatched --pl-path:
# reading the other design's addresses hangs the board)
sudo -E python3 load_overlay.py overlay/quote_engine.bit          # fast mailbox path (default --pl-path mailbox)
# sudo -E python3 load_overlay.py overlay_fifo/quote_engine.bit   # LEGACY FIFO path: then add --pl-path fifo below

# bring-up: every golden vector through the real fabric, round-trip time, cycle-counter histogram
sudo ./board_contestant --engine pl --selftest fpga_vectors

# race (exchange on Laptop 1)
sudo ./board_contestant --engine pl --name fpga --exchange 10.0.0.1:9000 --params INTC_2012-06-21.hex \
     --core 3 --busy-poll 50 --kernel-ts --mlock

# ARM-only baseline (same binary, quote_core in software): the "what does the fabric add" comparison
./board_contestant --engine sw --name arm-sw --exchange 10.0.0.1:9000 --params INTC_2012-06-21.hex

# FPGA latency per message with NO networking: golden vectors straight into the fabric
sudo ./board_contestant --engine pl --latency-bench fpga_vectors --csv kv260-pl.csv              # one message at a time
sudo ./board_contestant --engine pl --latency-bench fpga_vectors --csv kv260-pl-burst.csv --burst 16
./board_contestant --engine sw --latency-bench fpga_vectors --csv kv260-arm-sw.csv               # the ARM in software
```

`--latency-bench` writes one CSV row per message: `engine_cycles` (fabric only, from the cycle counter; in bursts from its
per-message log), `roundtrip_ns` (ARM clock, packet written → answer read), `roundtrip_cycles` (the same in fabric cycles) and
`bit_exact`. No Ethernet, no exchange, no OS network stack is involved. Get the matching CPU numbers on Laptop 2 with
`make -C fpga/board latency` (writes `output/latency/<host>-sw.csv`), then combine everything:

```bash
python fpga/board/latency_summary.py kv260-pl.csv kv260-pl-burst.csv kv260-arm-sw.csv output/latency/laptop2-sw.csv \
       --md fpga/reports/latency_table.md --out output/latency       # table + engine_cycles.png + roundtrip_cdf.png
```

What `--selftest` must show before racing:
* `0 mismatches, 0 packing differences` over 100,000 book updates. Anything else means the fabric doesn't compute the same
  quotes as the CPU, and race results would compare different strategies.
* cycle counter: `min == max`, equal to the cosim latency (fixed latency, zero jitter: the claim in the latency report).
* round trip and `PS->PL->PS` cycles: the cost of crossing between the ARM and the fabric. This is what the "compute" stage of
  the FPGA contestant shows on the scoreboard.

Fill `fpga/reports/latency_report.md` (template in `fpga/PLAN.md` section 3) from the csynth/cosim/impl reports and this output.

---

## 6. What has been checked so far, and how

| piece | checked | how |
|---|---|---|
| board contestant source | ✅ compiles warning-free (macOS arm64, same compiler flags) | `make -C fpga/board` |
| packet packing + config load + engine | ✅ 100,000 vectors bit-exact, 0 packing differences | `make -C fpga/board selftest` (HLS C model behind the same packet code) |
| board contestant in a race | ✅ vs the CPU contestant, 199 / 205 stale quotes, 0 invalid timing reports | `tests/integration.sh I6` (`--engine model`) |
| hardware engine error path | ✅ clean error without `/dev/mem` | `board_contestant --engine pl` on the Mac |
| cycle counter RTL | ✅ lint clean; testbench passes (fixed latency, back-pressure, overflow bin, disable, counter read, **per-message log checked entry by entry incl. 1,100 messages wrapping the 1,024-entry ring**) | `make -C fpga/probe lint sim` (Verilator 5) |
| per-message latency bench | ✅ on `model` and `sw` (100,000 messages bit-exact, single and burst 16); the `pl` path (probe reads) needs the board | `make -C fpga/board latency` |
| aarch64 static build | ☐ needs Docker running | `fpga/docker/build_board.sh` |
| AXI-Stream FIFO register protocol on hardware | ☐ written from AMD PG080 | first `--selftest` on the board |
| HLS synthesis, cosim, block design, bitstream | ☐ needs Vivado/Vitis | section 3 |
| `load_overlay.py` | ☐ syntax only | section 5 |
