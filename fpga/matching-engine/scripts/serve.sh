#!/usr/bin/env bash
# Exchange box for a multi-machine race: listens on every interface, waits for WAIT contestants,
# serves the scoreboard, and prints the exact command each contestant machine should run.
#
#   matching-engine/scripts/serve.sh                     # 2 contestants, 10 min of INTC, scoreboard :8080
#   WAIT=3 matching-engine/scripts/serve.sh              # e.g. CPU + CPU + FPGA
#
#   WAIT      contestants to wait for before the replay starts (default 2)
#   MSG       LOBSTER message file (default INTC 2012-06-21, the day the model was calibrated on)
#   START DUR SPEED   replay window: HH:MM:SS, wall seconds, x real time (default 10:00:00, 600, 10)
#   SNIPE_MS  stale-quote race interval in ms (default 50; 0 = off)
#   PORT      UDP order/market-data port (default 9000)      UI_PORT  scoreboard port (default 8080)
#   OUT       outputs: summary.json, stats.jsonl, timing.csv, exchange.log (default output/serve-<time>)
#   EX_FLAGS  extra exchange flags, e.g. "--busy-poll 50 --kernel-ts --core 2" on Linux
set -euo pipefail
CALLER=$PWD
cd "$(dirname "$0")/.."
ROOT=$(cd .. && pwd)
abs() { case "$1" in /*) echo "$1" ;; *) echo "$CALLER/$1" ;; esac; }
WAIT=${WAIT:-2}; PORT=${PORT:-9000}; UI_PORT=${UI_PORT:-8080}
MSG=${MSG:-$ROOT/data/lobster/INTC_2012-06-21_34200000_57600000_message_10.csv}
START=${START:-10:00:00}; DUR=${DUR:-600}; SPEED=${SPEED:-10}; SNIPE_MS=${SNIPE_MS:-50}
OUT=$(abs "${OUT:-$ROOT/output/serve-$(date +%Y%m%d-%H%M%S)}")
MSG=$(abs "$MSG")
[ -f "$MSG" ] || { echo "missing $MSG; run: cpu-stoikov/model/scripts/download_lobster_sample.sh INTC 10"; exit 1; }
make -s
mkdir -p "$OUT"

# this machine's addresses, for the contestant command lines
if command -v ipconfig >/dev/null 2>&1 && [ "$(uname)" = Darwin ]; then
    IPS=$(for i in $(ifconfig -l); do ipconfig getifaddr "$i" 2>/dev/null || true; done | sort -u)
else
    IPS=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -v ':' || true)
fi
IPS=$(echo "$IPS" | grep -v '^127\.' | grep -v '^$' || true)

echo "exchange: replaying $(basename "$MSG") from $START for ${DUR}s at ${SPEED}x, waiting for $WAIT contestants"
echo "scoreboard: http://localhost:$UI_PORT  (from other machines: http://<ip below>:$UI_PORT)"
echo "on each contestant machine run, from the repo root (pick the IP on the shared network):"
for ip in ${IPS:-<this-machine-ip>}; do
    echo "    EXCHANGE=$ip:$PORT NAME=<unique-name> cpu-stoikov/scripts/contestant.sh"
done
echo "outputs: $OUT   (Ctrl-C stops early; results are still written)"

SNIPE_ARGS=()
[ "$SNIPE_MS" != 0 ] && SNIPE_ARGS=(--snipe-every-ms "$SNIPE_MS")
exec ./build/exchange run ${EX_FLAGS:-} --host 0.0.0.0 --port "$PORT" --http "$UI_PORT" --messages "$MSG" \
    --start "$START" --duration "$DUR" --speed "$SPEED" --wait "$WAIT" ${SNIPE_ARGS[@]+"${SNIPE_ARGS[@]}"} \
    --stats "$OUT/stats.jsonl" --summary "$OUT/summary.json" --timing-log "$OUT/timing.csv" 2>&1 | tee -i "$OUT/exchange.log"
