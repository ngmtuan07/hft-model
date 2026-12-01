#!/usr/bin/env bash
# Latency baseline: the same penny + flow logic in C++ (build/trader) and pure Python
# (tools/py_trader.py), racing on one exchange that measures both reaction latencies.
#   BIN=build-linux DUR=120 SPEED=10 START=13:15:00 ./scripts/race_py_vs_cpp.sh
set -euo pipefail
cd "$(dirname "$0")/.."
MSG=${MSG:-../data/lobster/INTC_2012-06-21_34200000_57600000_message_10.csv}
DUR=${DUR:-120}; SPEED=${SPEED:-10}; START=${START:-13:15:00}; BIN=${BIN:-build}
FLOW=${FLOW:-"--flow-window-ms 200 --flow-net 1"}
OUT=${OUT:-../output/race_py_vs_cpp}
mkdir -p "$OUT"
./$BIN/exchange run --messages "$MSG" --start "$START" --duration "$DUR" --speed "$SPEED" --wait 2 \
    --summary "$OUT/summary.json" > "$OUT/exchange.log" 2>&1 &
EX=$!
trap 'kill $EX 2>/dev/null || true' EXIT
./$BIN/trader --name cpp $FLOW --speed "$SPEED" --duration $((DUR + 60)) > "$OUT/cpp.log" 2>&1 &
TC=$!
python3 tools/py_trader.py --name python $FLOW --speed "$SPEED" --duration $((DUR + 15)) > "$OUT/python.log" 2>&1 &
TP=$!
wait $EX
kill $TC $TP 2>/dev/null || true
wait $TC $TP 2>/dev/null || true
grep -v '^\[' "$OUT/exchange.log" | tail -n 3 || true
cat "$OUT/cpp.log" "$OUT/python.log"
