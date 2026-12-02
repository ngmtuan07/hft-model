# Testing the scoreboard with two CPU machines

These steps start the exchange and scoreboard on **Laptop 1** and run one CPU Stoikov contestant on each laptop, so you can check every
part of the scoreboard with real traffic between two machines. When the FPGA is ready, it joins the same way as a third contestant
or in place of one of the laptops (see the end).

This was tested on one Mac, with the contestants connecting through the Mac's own network address instead of localhost. Both
registered, all 404 stale quotes were taken and split 189 / 215, and all 1,314 timing reports were valid. It has not yet been
run across two physical laptops; section 7 lists what can go wrong there.

```
 Laptop 1                                               Laptop 2
 ┌────────────────────────────────────┐                ┌──────────────────────────┐
 │ serve.sh: exchange :9000 (UDP)     │ ◄── network ──►│ contestant.sh            │
 │           scoreboard :8080 (HTTP)  │                │   NAME=laptop2           │
 │ contestant.sh  NAME=laptop1        │                └──────────────────────────┘
 └────────────────────────────────────┘
```

---

## 1. One-time setup

### Both laptops

```bash
git clone <repo-url> quant-fall-2026
cd quant-fall-2026
```

A C++17 compiler and `make` are all a contestant needs. The model parameters are committed in `cpu-stoikov/params/`, so
no Python or data download is needed on Laptop 2.
* macOS: `xcode-select --install` (once)
* Linux: `sudo apt install build-essential` (once)

Check that the contestant builds: `make -C cpu-stoikov` (no output = success).

### Laptop 1 only (the exchange)

The exchange replays a real NASDAQ day, so it needs the data, about 175 MB for INTC:

```bash
cpu-stoikov/model/scripts/download_lobster_sample.sh INTC 10       # -> data/lobster/
make -C matching-engine test verify     # expect "all matching-engine tests passed" and "top_of_book_exact": 100.0000
```

---

## 2. Put both laptops on the same network

Any of these, best first:
1. **An Ethernet cable between the two laptops** (USB-C Ethernet adapters if needed). Lowest and steadiest latency, and the closest to the demo setup.
2. **A switch or router both are plugged into.**
3. **The same Wi-Fi.** Fine for checking visuals, but latency will be milliseconds and noisy. **Campus Wi-Fi (eduroam) usually blocks
   traffic between devices**; use a phone hotspot instead.

Find Laptop 1's address on that network:
* macOS: `ipconfig getifaddr en0` (Wi-Fi), or *System Settings → Network → (adapter) → Details* for Ethernet
* Linux: `hostname -I`

For a direct cable with no router, set static addresses: Laptop 1 `10.0.0.1`, Laptop 2 `10.0.0.2`, mask `255.255.255.0`, no gateway.
On macOS: *System Settings → Network → (USB Ethernet) → Details → TCP/IP → Configure IPv4: Manually*.

Check the connection from Laptop 2: `ping <laptop1-ip>` must get replies.

---

## 3. Start the exchange (Laptop 1)

```bash
matching-engine/scripts/serve.sh
```

It prints the scoreboard address and the exact contestant command with Laptop 1's IP filled in, for example:

```
exchange: replaying INTC_2012-06-21_..._message_10.csv from 10:00:00 for 600s at 10x, waiting for 2 contestants
scoreboard: http://localhost:8080  (from other machines: http://<ip below>:8080)
on each contestant machine run, from the repo root (pick the IP on the shared network):
    EXCHANGE=192.168.1.53:9000 NAME=<unique-name> cpu-stoikov/scripts/contestant.sh
```

* **macOS firewall:** if a dialog asks whether `exchange` may accept incoming connections, click **Allow**. If no dialog appears and
  Laptop 2 can't connect, see section 7.
* The replay does **not start until both contestants have joined**. The scoreboard shows "waiting for 2 more" until then.
* Defaults: 10 minutes of INTC from 10:00 at 10× speed, a stale quote every ~50 ms. Change them with variables, for example
  `DUR=1800 SPEED=5 matching-engine/scripts/serve.sh`. The header of `serve.sh` lists them all.

---

## 4. Start the two contestants

**Laptop 1**, second terminal:

```bash
EXCHANGE=127.0.0.1:9000 NAME=laptop1 cpu-stoikov/scripts/contestant.sh
```

**Laptop 2**:

```bash
EXCHANGE=<laptop1-ip>:9000 NAME=laptop2 cpu-stoikov/scripts/contestant.sh
```

Each prints `registered as contestant N`. Once the second one registers, the replay starts.

* Names must be different. They are what the scoreboard shows (25 characters max).
* A contestant waits up to 60 s for the exchange to answer, so start order doesn't matter much.
* This is a check of the visuals, not a fair race: Laptop 1's contestant talks to the exchange over loopback and Laptop 2's
  goes over the network, so **expect laptop1 to win most stale quotes**. For a fair race, run both contestants on machines
  other than the exchange (see `matching-engine/PLAN.md` section 3).

---

## 5. Open the scoreboard and check each part

Open **http://localhost:8080** on Laptop 1, or **http://\<laptop1-ip\>:8080** from Laptop 2 or the projector machine.

| # | part of the page | what you should see | quick test |
|---|---|---|---|
| 1 | header | `INTC · replay 10:0x:xx · 10× speed · bid … × ask …`, status pill **live** (green) | clock and prices move |
| 2 | hero: stale quotes sniped | two percentages that add to 100, one colour per contestant, a bar for the last 100 stale quotes | expect laptop1 ahead (loopback) |
| 3 | contestant cards | stale quotes won, median and p99 reaction, orders filled, fills/second, first-in-line fills | numbers update ~5×/s |
| 4 | **extra latency slider** (each card) | value label changes as you drag | drag **laptop1 to 1 ms**: within a few seconds the "last 100 stale quotes" bar turns to laptop2's colour (the big percentages are cumulative and move slowly; Reset stats to see them flip). Set it back to 0 µs |
| 5 | latency distribution | two histograms on a log axis (100 ns – 10 ms), solid p50 and dashed p99 lines, hover tooltip | the slider in test 4 moves that contestant's histogram right by the delay |
| 6 | latency over time | rolling median (solid) and p99 (dashed) for the last 90 s | the slider change shows as a step |
| 7 | **where the time goes** | one bar per contestant: network + exchange, in, compute, out; text with p50 and p99 per stage | compute should be tens of ns; network much larger for laptop2. The slider does **not** change "out" (it delays at the exchange, so it shows as network) |
| 8 | Reset stats | all counters and charts restart from zero | click it |
| 9 | Table view (bottom) | the same numbers as a table | expand it |

Things that are expected, not bugs:
* "No contested races yet" for the quote race early on: those need both contestants to react to the same update.
* With a contestant handicapped, its **in/compute/out** stay the same and its **network** grows. The extra time is spent at the exchange, not in the contestant.
* `fills` keep growing for the winner of the stale quotes, because every stale quote it wins is a fill.

---

## 6. Stop and look at the results

* The exchange stops by itself after `DUR` seconds, or press **Ctrl-C** in its terminal. Either way it writes, in the `outputs:` folder it printed:
  `summary.json`, `timing.csv`, `stats.jsonl`, `exchange.log`.
* Contestants exit after `DURATION` (default 1 hour) or Ctrl-C. They print their own stats when they stop.
* Results table and plots (Laptop 1, needs the Python env from the main README quick start):
  ```bash
  cpu-stoikov/model/.venv/bin/python matching-engine/analysis/compare.py output/serve-<timestamp>
  ```
* To go again: start `serve.sh` again, then both contestants again (they don't reconnect to a new exchange by themselves).

---

## 7. Troubleshooting

| symptom | cause | fix |
|---|---|---|
| contestant: `no answer from exchange` | wrong IP, exchange not running, firewall, or Wi-Fi blocking traffic between devices | `ping <laptop1-ip>` from Laptop 2; confirm serve.sh is running; macOS: *System Settings → Network → Firewall → Options*: allow `exchange` (or turn the firewall off for the test); campus Wi-Fi → cable or hotspot |
| exchange: `bind 0.0.0.0:9000: Address already in use` | an old exchange is still running | `pkill -f "exchange run"`, or `PORT=9001` (and use `:9001` on the contestants) |
| scoreboard won't load from Laptop 2 | firewall on Laptop 1 blocks TCP 8080 | same firewall fix; or view it on Laptop 1 |
| status stays "waiting for 1 more" | the second contestant hasn't registered | check its terminal for `registered as contestant` |
| the two contestants have the same colour/name | same `NAME` | give each a unique `NAME` |
| "where the time goes" panel is empty | contestants built from an old checkout without `Timing` | `git pull && make -C cpu-stoikov` on both |
| everything is milliseconds and jumpy | Wi-Fi | use a cable for any numbers you plan to present |
| `missing .../data/lobster/...` | data not downloaded on Laptop 1 | step 1, Laptop 1 |

---

## 8. Adding the FPGA later

The FPGA board is just another contestant: the same 32-byte UDP protocol (`matching-engine/include/proto.hpp`) and the same `Hello` with
a unique name, so neither the exchange nor the scoreboard needs any change.

* **Three-way** (laptop1, laptop2, fpga): `WAIT=3 matching-engine/scripts/serve.sh`. The scoreboard already handles up to 8 contestants.
* **Head to head** (cpu vs fpga): `WAIT=2`, and start the FPGA board contestant instead of one laptop.
* When the board contestant sends `Timing` messages with `compute_cycles` and `clk_khz` filled in, the "where the time goes" panel
  shows the engine's cycle count next to its bar automatically.
* Before trusting FPGA results, rerun this two-CPU test with the cable layout you'll use for the FPGA. Both CPU contestants
  should split close to 50/50 when neither one is on the exchange machine.
