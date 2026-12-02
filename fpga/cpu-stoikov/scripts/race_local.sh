#!/usr/bin/env bash
# Local race on one machine: exchange + two A-S/CST contestants (both this CPU contestant).
# Contestant B stands in for the FPGA until the board is ready; give it a handicap with B_DELAY_NS to
# check that the judging and the self-reported timing pick up the difference.
#
#   ./scripts/race_local.sh                                     # 30 s INTC, scoreboard at http://localhost:8080
#   B_DELAY_NS=20000 DUR=60 ./scripts/race_local.sh
#
#   MSG      LOBSTER message file (default INTC, the stock the model was calibrated on)
#   PARAMS   model parameters (default: the committed params/INTC_2012-06-21.hex)
#   DUR SPEED START    replay window: seconds, x real time, HH:MM:SS
#   SNIPE_MS stale-quote race interval in ms (0 = off)      UI_PORT  scoreboard port (empty = off)
#   OUT      output folder: summary.json, stats.jsonl, timing.csv, logs
#   A_BIN / B_BIN      contestant program (default build/stoikov_trader; e.g. B_BIN=../fpga/board/build/board_contestant)
#   A_FLAGS / B_FLAGS  extra contestant flags (e.g. B_FLAGS="--engine model --timing-every 0")
#   B_EXTRA_US         set B's scoreboard latency slider to this many us before the race (needs UI_PORT)
set -euo pipefail
CALLER=$PWD
cd "$(dirname "$0")/.."
ROOT=$(cd .. && pwd)
abs() { case "$1" in /*) echo "$1" ;; *) echo "$CALLER/$1" ;; esac; }
MSG=${MSG:-$ROOT/data/lobster/INTC_2012-06-21_34200000_57600000_message_10.csv}
PARAMS=${PARAMS:-$PWD/params/INTC_2012-06-21.hex}
DUR=${DUR:-30}; SPEED=${SPEED:-10}; START=${START:-10:00:00}; SNIPE_MS=${SNIPE_MS:-50}; UI_PORT=${UI_PORT-8080}
A_NAME=${A_NAME:-cpu-stoikov}; B_NAME=${B_NAME:-fpga-standin}
A_DELAY_NS=${A_DELAY_NS:-0}; B_DELAY_NS=${B_DELAY_NS:-0}
OUT=$(abs "${OUT:-$ROOT/output/race_local}")
A_BIN=${A_BIN:-./build/stoikov_trader}; B_BIN=${B_BIN:-./build/stoikov_trader}
mkdir -p "$OUT"
make -s -C ../matching-engine
make -s
[ -f "$PARAMS" ] || { echo "missing $PARAMS"; exit 1; }

(cd ../matching-engine && ./build/exchange run --messages "$MSG" --start "$START" --duration "$DUR" --speed "$SPEED" --wait 2 \
    --stats "$OUT/stats.jsonl" --summary "$OUT/summary.json" --timing-log "$OUT/timing.csv" \
    ${SNIPE_MS:+--snipe-every-ms "$SNIPE_MS"} ${UI_PORT:+--http "$UI_PORT"}) > "$OUT/exchange.log" 2>&1 &
EX=$!
trap 'kill $EX 2>/dev/null || true' EXIT
[ -n "$UI_PORT" ] && echo "scoreboard: http://localhost:$UI_PORT"
if [ -n "${B_EXTRA_US:-}" ]; then
    [ -n "$UI_PORT" ] || { echo "B_EXTRA_US needs UI_PORT"; exit 1; }
    curl -s --retry-connrefused --retry 30 --retry-delay 1 -o /dev/null "http://localhost:$UI_PORT/control?c=2&extra_us=$B_EXTRA_US"
fi
$A_BIN --name "$A_NAME" --params "$PARAMS" --delay-ns "$A_DELAY_NS" --duration $((DUR + 90)) ${A_FLAGS:-} > "$OUT/$A_NAME.log" 2>&1 &
TA=$!
# start B only once A has registered, so A is contestant 1 and B is contestant 2 (the slider ids)
for _ in $(seq 1 300); do grep -q "registered as contestant" "$OUT/$A_NAME.log" 2>/dev/null && break; sleep 0.2; done
$B_BIN --name "$B_NAME" --params "$PARAMS" --delay-ns "$B_DELAY_NS" --duration $((DUR + 90)) ${B_FLAGS:-} > "$OUT/$B_NAME.log" 2>&1 &
TB=$!
wait $EX
kill $TA $TB 2>/dev/null || true
wait $TA $TB 2>/dev/null || true
cat "$OUT/$A_NAME.log" "$OUT/$B_NAME.log"
echo "outputs in $OUT"
