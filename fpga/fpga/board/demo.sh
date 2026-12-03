#!/bin/bash
# Run on the KV260 after every power-up: ~/race/demo.sh
# Loads the quote-engine overlay so the Mac demo (demo/demo.py) can use the fabric.
[ "$(id -u)" -eq 0 ] || exec sudo "$0" "$@"
cd "$(dirname "$(readlink -f "$0")")" || exit 1
for f in board_contestant load_overlay.py overlay/quote_engine.bit overlay/quote_engine.hwh; do
    [ -e "$f" ] || { echo "missing $PWD/$f (see README.md, demo runbook step 0)"; exit 1; }
done
# activate PYNQ inside the root shell: sudo resets PATH, which gives "No module named pynq"
source /etc/profile.d/pynq_venv.sh || exit 1
python3 load_overlay.py overlay/quote_engine.bit && echo "Board ready. On the Mac, from fpga/: python3 demo/demo.py -live"
