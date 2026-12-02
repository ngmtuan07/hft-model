#!/usr/bin/env python3
"""Programs the KV260 fabric with the quote-engine overlay and sets the PL clock (Kria-PYNQ).

    sudo -E python3 load_overlay.py overlay/quote_engine.bit        # .hwh must sit next to the .bit

The fabric stays programmed after this exits, so board_contestant can then use it through /dev/mem.
It prints the PL clock and checks that the cycle counter and the PS<->PL path answer at the addresses
board_contestant expects. Two overlays exist:
    fast    fpga/vivado/kv260_bd.tcl       AXI4 mailbox at 0xB0000000 (board_contestant --pl-path mailbox, the default)
    legacy  fpga/vivado/kv260_bd_fifo.tcl  AXI-Stream FIFO at 0xA0000000 (board_contestant --pl-path fifo)
The overlay's IP list decides which is checked, and the matching --pl-path is printed.
"""
import os
import sys

from pynq import MMIO, Overlay

FIFO_BASE, PROBE_BASE, MBOX_BASE = 0xA0000000, 0xA0010000, 0xB0000000
MBOX_MAGIC = 0x4D424F58                   # "MBOX", STATUS word 2 of fpga/mailbox/axi_mailbox.v
# Which overlay is in the fabric now, for board_contestant to check before it touches any fabric address: a read
# from a PS port the loaded design does not use hangs the whole board (it happened: error-log E14). /run is
# cleared at boot, so after a reboot (fabric unprogrammed) the file is gone and board_contestant refuses too.
STATE_FILE = "/run/kv260-overlay"


def write_state(path: str, bit: str) -> None:
    try:
        with open(STATE_FILE, "w") as f:
            f.write(f"path={path}\nbit={os.path.abspath(bit)}\n")
    except OSError as e:
        print(f"WARNING: could not write {STATE_FILE} ({e}): board_contestant will refuse to run without --no-overlay-check")


def main() -> int:
    bit = sys.argv[1] if len(sys.argv) > 1 else "overlay/quote_engine.bit"
    ol = Overlay(bit)                     # downloads the bitstream; PYNQ also sets PL0 from the .hwh, but on Kria
    print("loaded", bit)                  # it lands on 200 MHz (the firmware's IOPLL is 1000 MHz; error-log E9)
    print("IP blocks:", ", ".join(sorted(ol.ip_dict)))
    probe = MMIO(PROBE_BASE, 0x1000)
    clk_khz = probe.read(0x28)
    print(f"cycle counter: CLK_KHZ = {clk_khz} (the clock the bitstream met timing at); counter = {probe.read(0x04)}")
    clock_ok = set_pl_clock(clk_khz / 1000.0, probe)
    # Which overlay: read its .hwh ourselves. PYNQ's ip_dict can be stale (it caches overlay metadata: after
    # loading the mailbox overlay it still listed the legacy FIFO), and probing 0xB0000000 is not safe on the
    # legacy overlay, where HPM1_FPD is disabled and a read there could hang the bus.
    hwh = os.path.splitext(bit)[0] + ".hwh"
    with open(hwh, encoding="utf-8", errors="replace") as f:
        is_mailbox = 'INSTANCE="mbox_0"' in f.read()
    write_state("mailbox" if is_mailbox else "fifo", bit)
    if is_mailbox:                        # fast path
        mbox = MMIO(MBOX_BASE, 0x1000)
        magic, launched = mbox.read(0x38), mbox.read(0x34)
        print(f"AXI4 mailbox: STATUS magic = {magic:#010x} (expect {MBOX_MAGIC:#010x}), packets launched = {launched}"
              " -> board_contestant --pl-path mailbox")
        path_ok = magic == MBOX_MAGIC
    else:                                 # legacy path
        fifo = MMIO(FIFO_BASE, 0x1000)
        fifo.write(0x08, 0xA5)            # reset transmit FIFO
        print(f"AXI-Stream FIFO: transmit vacancy = {fifo.read(0x0C)} words -> board_contestant --pl-path fifo")
        path_ok = fifo.read(0x0C) > 0
    ok = 0 < clk_khz < 1_000_000 and path_ok
    print("OK" if ok and clock_ok else "FAIL: " + ("PL clock does not match CLK_KHZ" if ok else
                                                  "registers not where expected (check the address editor in Vivado)"))
    return 0 if ok and clock_ok else 1


def set_pl_clock(target_mhz: float, probe) -> bool:
    """Sets PL0 as close to target_mhz as the PS can make, never above it (above = past timing closure),
    then checks the fabric really runs there by timing the cycle counter against the ARM clock."""
    import time
    from pynq.ps import Clocks
    import warnings
    ask = target_mhz
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")              # PYNQ warns when it rounds to the closest divider
        for _ in range(8):
            Clocks.fclk0_mhz = ask
            got = Clocks.fclk0_mhz
            if got <= target_mhz * 1.0005:
                break
            ask = got * 0.9                          # it rounded up (e.g. 300 -> 333.3): ask for less
    print(f"PL clock 0: asked {target_mhz:.3f} MHz, set {got:.3f} MHz")
    time.sleep(0.05)                                 # let the new clock settle (first reading after a switch is off)
    c0, t0 = probe.read(0x04), time.perf_counter()
    time.sleep(1.0)
    c1, t1 = probe.read(0x04), time.perf_counter()
    measured = ((c1 - c0) & 0xFFFFFFFF) / (t1 - t0) / 1e6
    print(f"cycle counter measures {measured:.3f} MHz")
    if got > target_mhz * 1.0005:
        print("WARNING: could not get at or below the timing-closed clock")
        return False
    if abs(got - target_mhz) / target_mhz > 0.01 or abs(measured - target_mhz) / target_mhz > 0.01:
        print(f"WARNING: the fabric runs at {measured:.1f} MHz but the bitstream reports {target_mhz:.1f} MHz:"
              " ns figures would be wrong (rebuild with pl_mhz set to a clock this board can make)")
        return False
    return True


if __name__ == "__main__":
    raise SystemExit(main())
