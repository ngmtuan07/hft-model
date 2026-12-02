#!/usr/bin/env bash
# Integration tests: short scripted races on this machine (needs data/lobster/INTC..., ~3 minutes).
#
#   tests/integration.sh            all of I1-I6
#   tests/integration.sh I2 I3      just those
#
#   I1  identical contestants        stale-quote share's 95% CI contains 50%, no invalid timing reports
#   I2  B handicapped 20 us           A wins > 95%; B's self-reported "out" stage is 20 +/- 5 us longer than A's
#   I3  B slowed 1 ms by the slider   A wins > 95%; B's network grows by ~1 ms while its "out" stage doesn't
#   I4  contestants send no Timing    race still works, timing n == 0 for both
#   I5  SIGINT mid-run                summary.json, timing.csv, exchange.log written and parseable
#   I6  FPGA board contestant (C model of the PL) vs CPU contestant: both trade, B's Timing carries no cycles
#       (the C model has no cycle counter), and B's quotes are the model's (no invalid reports)
#
# Results go to output/integration/<test>/. Exit code 0 only if every selected test passes.
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
OUTROOT=$ROOT/output/integration
mkdir -p "$OUTROOT"
MSG=$ROOT/data/lobster/INTC_2012-06-21_34200000_57600000_message_10.csv
[ -f "$MSG" ] || { echo "missing $MSG (cpu-stoikov/model/scripts/download_lobster_sample.sh INTC 10)"; exit 2; }
make -s -C matching-engine >/dev/null && make -s -C cpu-stoikov >/dev/null || exit 2
SEL=("$@"); [ ${#SEL[@]} -eq 0 ] && SEL=(I1 I2 I3 I4 I5 I6)
PASS=0; FAIL=0; FAILED=()

race() {   # race <name> [ENV=value ...]: a local race into $OUTROOT/<name>
    local name=$1; shift
    env OUT="$OUTROOT/$name" UI_PORT= DUR=${DUR:-20} "$@" cpu-stoikov/scripts/race_local.sh > "$OUTROOT/$name.log" 2>&1
}

check() {  # check <name> <python expression over s (summary), A, B (contestants by name)> [A name] [B name]
    local name=$1 expr=$2
    python3 - "$OUTROOT/$name/summary.json" "$expr" "${3:-cpu-stoikov}" "${4:-fpga-standin}" <<'EOF'
import json, math, sys
s = json.load(open(sys.argv[1]))
cs = {c["name"]: c for c in s["contestants"]}
A, B = cs[sys.argv[3]], cs[sys.argv[4]]
def wilson(w, n, z=1.96):
    if n == 0: return (0.0, 1.0)
    p = w / n; c = (p + z*z/(2*n)) / (1 + z*z/n); h = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n)) / (1 + z*z/n)
    return (c - h, c + h)
taken = s["stale_quotes_taken"]
p50 = lambda c, k: c["timing"][k]["p50"]
ok = eval(sys.argv[2])
print(f"    stale quotes {A['name']} {A['snipe_wins']} / {B['name']} {B['snipe_wins']} of {taken}; "
      f"timing n {A['timing']['n']}/{B['timing']['n']} invalid {A['timing']['invalid']}/{B['timing']['invalid']}; "
      f"out p50 {p50(A,'out_ns')}/{p50(B,'out_ns')} ns; network p50 {p50(A,'network_ns')}/{p50(B,'network_ns')} ns")
sys.exit(0 if ok else 1)
EOF
}

result() {
    if [ "$2" = 0 ]; then echo "PASS $1"; PASS=$((PASS + 1)); else echo "FAIL $1 (log: output/integration/$1.log)"; FAIL=$((FAIL + 1)); FAILED+=("$1"); fi
}

for t in "${SEL[@]}"; do
    echo "== $t"
    case $t in
    I1) DUR=30 race I1
        check I1 'taken > 200 and wilson(A["snipe_wins"], taken)[0] <= 0.5 <= wilson(A["snipe_wins"], taken)[1] and A["timing"]["invalid"] == 0 and B["timing"]["invalid"] == 0'
        result I1 $? ;;
    I2) race I2 B_DELAY_NS=20000
        check I2 'taken > 100 and A["snipe_wins"] > 0.95 * taken and 15000 <= p50(B,"out_ns") - p50(A,"out_ns") <= 25000 and A["timing"]["invalid"] == 0 == B["timing"]["invalid"]'
        result I2 $? ;;
    I3) race I3 UI_PORT=8099 B_EXTRA_US=1000
        check I3 'taken > 100 and A["snipe_wins"] > 0.95 * taken and 800000 <= p50(B,"network_ns") - p50(A,"network_ns") <= 1300000 and abs(p50(B,"out_ns") - p50(A,"out_ns")) < 10000'
        result I3 $? ;;
    I4) race I4 A_FLAGS="--timing-every 0" B_FLAGS="--timing-every 0"
        check I4 'taken > 100 and A["timing"]["n"] == 0 and B["timing"]["n"] == 0 and A["fills"] + B["fills"] > 0'
        result I4 $? ;;
    I5) mkdir -p "$OUTROOT/I5"
        WAIT=0 DUR=600 UI_PORT=8098 OUT="$OUTROOT/I5" matching-engine/scripts/serve.sh > "$OUTROOT/I5.log" 2>&1 &
        curl -s --retry-connrefused --retry 30 --retry-delay 1 -o /dev/null http://localhost:8098/
        curl -s -m 2 -o /dev/null http://localhost:8098/events
        pkill -INT -f "exchange run.*--http 8098"; pkill -INT -f "tee -i $OUTROOT/I5/exchange.log"; wait
        python3 -c "
import json,csv,sys; d='$OUTROOT/I5'
json.load(open(d+'/summary.json')); next(csv.reader(open(d+'/timing.csv')))
sys.exit(0 if 'SUMMARY' in open(d+'/exchange.log').read() else 1)"
        result I5 $? ;;
    I6) if make -s -C fpga/board >/dev/null 2>&1; then
            race I6 B_BIN="$ROOT/fpga/board/build/board_contestant" B_FLAGS="--engine model" B_NAME=fpga-model
            check I6 'taken > 100 and B["fills"] > 0 and B["timing"]["n"] > 0 and B["timing"]["invalid"] == 0 and B["timing"]["compute_cycles_max"] == 0' cpu-stoikov fpga-model
            result I6 $?
        else echo "    fpga/board does not build"; result I6 1; fi ;;
    *) echo "unknown test $t"; result "$t" 1 ;;
    esac
done
echo "== $PASS passed, $FAIL failed${FAILED:+: ${FAILED[*]}}"
[ "$FAIL" = 0 ]
