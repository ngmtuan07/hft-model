# Decision-time demo: M4 Max vs KV260 FPGA

Both machines run the same quote model with the same parameters. Only the decision is timed: no network, no
ARM-to-fabric transfer. Results show in the browser at `http://localhost:8090`.

## Quick start

Run from `fpga/` on the Mac:

```bash
python3 demo/demo.py          # snapshot
python3 demo/demo.py -live    # continuous updates
```

Stop with Ctrl-C. Needs Python 3 (no extra packages) and the Xcode command line tools (`c++`).

| mode | Mac | FPGA with a board | FPGA without a board |
|---|---|---|---|
| snapshot | measured once; "Measure the Mac again" button | measured once at startup | recorded run, badge says `RECORDED` |
| `-live` (or `--live`) | measured continuously, with a jitter chart | updates in batches of 2,000 | stays at 0 and shows the expected values |

Options: `--port 8091` (another port), `--board user@address` (default `ubuntu@192.168.10.2`).

## Using the FPGA

**Once per Mac:** set up an SSH key. The demo can't type an SSH password.

```bash
ssh-keygen                       # only if you don't have a key yet
ssh-copy-id ubuntu@192.168.10.2
```

**Once per board:** `~/race/` on the board needs `demo.sh`, `board_contestant`, `load_overlay.py` and `overlay/`
(see "Demo runbook" step 0 in [../README.md](../README.md)).

**After every board power-up:**

1. Connect the Ethernet cable (Mac `192.168.10.1`, board `192.168.10.2`).
2. Load the overlay:
   ```bash
   ssh -t ubuntu@192.168.10.2 '~/race/demo.sh'
   ```
3. Start the demo on the Mac and enter the board's **sudo** password when asked (Enter if it needs none).

In `-live` mode the board can be plugged in after the demo has started. In snapshot mode, restart the demo.

## What the page shows

| panel | meaning | expected winner |
|---|---|---|
| Typical decision | median time per decision | Mac (about 4 ns against 44 ns) |
| Clock cycles per decision | typical time x clock speed | FPGA (11 against about 16-19) |
| Worst decision | slowest single decision in the latest measurement | FPGA |
| Jitter | worst minus typical (FPGA: slowest minus fastest) | FPGA |
| Jitter, live (`-live` only) | worst decision in each update, log scale | FPGA stays flat |

Mac values change between runs and with what else the machine is doing.

## How it is measured

* **FPGA:** the board's cycle counter times the engine alone, at 250 MHz (4 ns per cycle).
* **Mac typical:** the macOS timer ticks every 41.7 ns, longer than one decision, so most single timings read 0. Instead,
  1,000 decisions are chained, each waiting for the previous answer, and the total is divided by 1,000.
* **Mac clock speed:** measured with a chain of instructions that take one cycle each.
* **Mac worst:** every decision is timed on its own (2,000,000 per measurement).
* **Inputs:** real INTC book updates if they are in `../output/fpga_vectors/` or in `~/race/fpga_vectors/` on the board,
  otherwise synthetic ones. The page says which. With a board, both machines get the same inputs.

## Presenting it fairly

* The Mac is much faster on a typical decision. The FPGA's win is that it takes the same time every time.
* Fewer cycles is not the same as faster: the FPGA's clock is far slower than the Mac's.
* The Mac's worst case includes the operating system interrupting the program.
* The FPGA time leaves out getting data to and from the fabric, which is much slower than the decision itself
  (see [../fpga/reports/latency_table.md](../fpga/reports/latency_table.md)).
* A recorded FPGA run used real INTC inputs, which may differ from the Mac's inputs in that session.

## Troubleshooting

| what you see | fix |
|---|---|
| `Address already in use` | another demo is running: `kill $(lsof -t -iTCP:8090 -sTCP:LISTEN)`, or use `--port 8091` |
| `no FPGA currently read` | check power and cable: `ping 192.168.10.2` |
| `SSH key not set up` | run `ssh-copy-id ubuntu@192.168.10.2` |
| `no overlay loaded since boot` | load the overlay (above) |
| a sudo password error | restart the demo and retype the password |
| page says `demo.py is not running` | start the demo again and reload the page |
| board freezes | power-cycle it and load the overlay again. Never use `--no-overlay-check` |

## Files

| file | what |
|---|---|
| `demo.py` | builds the Mac benchmark, talks to the board, serves the page |
| `mac_bench.cpp` | Mac measurement, using `../fpga/hls/quote_engine.cpp` |
| `page.html` | the page |
| `build/` | generated files (gitignored) |
