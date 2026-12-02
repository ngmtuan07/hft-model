#!/usr/bin/env bash
# Installs Vivado + Vitis HLS 2023.2 into a Docker volume, so the tools work on any Docker host,
# including Apple silicon Macs (the kv260-vivado image is x86-64 Ubuntu 22.04 and runs under Rosetta).
#
#   fpga/docker/install_vivado.sh ~/Downloads/FPGAs_AdaptiveSoCs_Unified_2023.2_*_Lin64.bin
#
# Run it in your own terminal: it is interactive.
#   1. AuthTokenGen asks for your AMD account email + password.
#   2. ConfigGen asks which product to install: choose "Vivado", then "Vivado ML Standard" (free; includes Vitis HLS).
#   3. The script keeps only the Zynq UltraScale+ MPSoC / Kria devices, shows the module list, and asks before installing.
# The download + install takes 1-3 hours and about 40-60 GB in the Docker disk image.
#
#   XILINX_VOLUME=xilinx            volume mounted at /tools/Xilinx (the tools)
#   XILINX_HOME_VOLUME=xilinx-home  volume mounted at /root/.Xilinx (login token, install config, Vivado board store)
# fpga/docker/run_vivado.sh mounts the same two volumes.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
BIN=${1:?usage: $0 path/to/FPGAs_AdaptiveSoCs_Unified_2023.2_*_Lin64.bin}
VER=${VER:-2023.2}; IMAGE=${IMAGE:-kv260-vivado}
VOL=${XILINX_VOLUME:-xilinx}; HOMEVOL=${XILINX_HOME_VOLUME:-xilinx-home}

[ -f "$BIN" ] || { echo "installer not found: $BIN"; exit 1; }
[ -t 0 ] || { echo "run this in an interactive terminal (it asks for your AMD login)"; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker is not running: start Docker Desktop first"; exit 1; }
MEM_GB=$(( $(docker info --format '{{.MemTotal}}') / 1073741824 ))
[ "$MEM_GB" -ge 16 ] || echo "NOTE: Docker has only ${MEM_GB} GB of memory; fine for installing, but give it 32+ GB before building (Settings -> Resources)"
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker build --platform linux/amd64 -t "$IMAGE" -f "$ROOT/fpga/docker/Dockerfile.vivado" "$ROOT/fpga/docker"
docker volume create "$VOL" >/dev/null
docker volume create "$HOMEVOL" >/dev/null
BIN_ABS="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")"

read -r -d '' SCRIPT <<'EOF' || true
set -e
if [ -f "/tools/Xilinx/Vivado/$VER/settings64.sh" ]; then
    echo "Vivado $VER is already installed in the volume."; exit 0
fi
echo "== extracting the installer"
cp /inst/installer.bin /tmp/installer.bin && chmod +x /tmp/installer.bin
/tmp/installer.bin --keep --noexec --target /tmp/installer >/dev/null
cd /tmp/installer

echo; echo "== AMD login (your AMD account)"
./xsetup -b AuthTokenGen

echo; echo "== choose the product: Vivado -> Vivado ML Standard"
CFG=/root/.Xilinx/install_config.txt
rm -f "$CFG"
./xsetup -b ConfigGen
[ -f "$CFG" ] || { echo "ConfigGen did not write $CFG"; exit 1; }

# keep only what the KV260 flow needs: Zynq UltraScale+ MPSoC / Kria devices, the design tools, Vitis HLS
python3 - "$CFG" <<'PY'
import re, sys
path = sys.argv[1]
drop = re.compile(r"Versal|Kintex|Virtex|Artix|Spartan|Zynq-7000|RFSoC|Alveo|DocNav|Documentation|Model Composer|Engineering Sample", re.I)
out = []
for line in open(path):
    if line.startswith("Destination="):
        line = "Destination=/tools/Xilinx\n"
    elif line.startswith("Modules="):
        mods = []
        for m in line[len("Modules="):].strip().split(","):
            name, _, val = m.rpartition(":")
            if drop.search(name): val = "0"
            if re.search(r"Zynq UltraScale\+ MPSoC|Kria|Vitis HLS", name, re.I): val = "1"
            mods.append(f"{name}:{val}")
        line = "Modules=" + ",".join(mods) + "\n"
        print("modules to install:")
        for m in mods:
            if m.endswith(":1"): print("   ", m[:-2])
        if not any("Vitis HLS" in m and m.endswith(":1") for m in mods):
            print("WARNING: no 'Vitis HLS' module in this product; the HLS step needs it (choose Vivado or Vitis in ConfigGen)")
    out.append(line)
open(path, "w").writelines(out)
PY
echo
read -r -p "Install these into /tools/Xilinx (the '$XILINX_VOLUME' volume)? [y/N] " ok
[ "$ok" = y ] || [ "$ok" = Y ] || { echo "stopped; rerun to try again"; exit 1; }
./xsetup --agree XilinxEULA,3rdPartyEULA --batch Install --config "$CFG"

echo; echo "== check"
source "/tools/Xilinx/Vivado/$VER/settings64.sh"
vivado -version | head -1
if [ -f "/tools/Xilinx/Vitis_HLS/$VER/settings64.sh" ]; then
    source "/tools/Xilinx/Vitis_HLS/$VER/settings64.sh" && vitis_hls -version | head -1
else
    echo "WARNING: Vitis HLS not found under /tools/Xilinx/Vitis_HLS/$VER"
fi
EOF

exec docker run --rm -it --platform linux/amd64 \
    -e VER="$VER" -e XILINX_VOLUME="$VOL" \
    -v "$BIN_ABS":/inst/installer.bin:ro \
    -v "$VOL":/tools/Xilinx -v "$HOMEVOL":/root/.Xilinx \
    "$IMAGE" bash -c "$SCRIPT"
