#!/usr/bin/env python3
"""Pure-Python contestant: the same penny + flow logic as src/trader.cpp, for a latency baseline.

    python3 tools/py_trader.py --name python --exchange 127.0.0.1:9000 [--flow-window-ms 200 --flow-net 1 --speed 10]

The exchange measures every contestant's reaction latency on its own clock (Tob sent -> order
arrives), so racing this against build/trader gives a like-for-like Python vs C++ number.
Standard library only. Decisions mirror Trader::on_tob / Trader::plan (keep-ticks 1).
"""
from __future__ import annotations

import argparse
import collections
import signal
import socket
import struct
import time

HELLO, NEW, CANCEL, TOB, TOB_C, FLASH, TRADE = 0x01, 0x02, 0x03, 0x10, 0x11, 0x12, 0x13
ACK, REJECT, FILL, CANCELLED, HELLO_ACK = 0x81, 0x82, 0x83, 0x84, 0x85
BUY, SELL = 1, 2
S_HELLO = struct.Struct("<HHH26s")
S_NEW = struct.Struct("<HHIIIIBBBBQ")
S_CANCEL = struct.Struct("<HHII12sQ")
S_TOB = struct.Struct("<HHIQIIII")
S_REP = struct.Struct("<HHIIIIIQ")
S_TRADE = struct.Struct("<HHIQQBB6s")


class Side:
    __slots__ = ("coid", "px", "live")

    def __init__(self):
        self.coid, self.px, self.live = 0, 0, False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="python")
    ap.add_argument("--exchange", default="127.0.0.1:9000")
    ap.add_argument("--qty", type=int, default=100)
    ap.add_argument("--max-pos", type=int, default=500)
    ap.add_argument("--keep-ticks", type=int, default=1)
    ap.add_argument("--duration", type=float, default=150)
    ap.add_argument("--flow-window-ms", type=float, default=0)
    ap.add_argument("--flow-net", type=int, default=2)
    ap.add_argument("--speed", type=float, default=1.0)
    a = ap.parse_args()
    host, port = a.exchange.split(":")
    ex = (host, int(port))
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    sock.bind(("0.0.0.0", 0))
    sock.connect(ex)
    hello = S_HELLO.pack(HELLO, 32, sock.getsockname()[1], a.name.encode()[:26])
    sock.settimeout(0.2)
    for _ in range(300):
        sock.send(hello)
        try:
            d = sock.recv(64)
            if len(d) == 32 and struct.unpack_from("<H", d)[0] == HELLO_ACK:
                break
        except (socket.timeout, ConnectionRefusedError):    # exchange not up yet
            time.sleep(0.2)
    else:
        raise SystemExit(f"{a.name}: no answer from exchange")
    print(f"{a.name}: registered", flush=True)
    sock.setblocking(False)

    window_ns = int(a.flow_window_ms * 1e6 / (a.speed or 1.0))
    flow = collections.deque()
    net = 0
    bid, ask = Side(), Side()
    side_of = {}
    pos, coid = 0, 0
    last_seq = 0
    t2t = []
    end = time.monotonic() + a.duration
    out = []

    def plan(s, side, desired, best, seq):
        nonlocal coid
        more_aggr = desired > s.px if side == BUY else desired < s.px
        if s.live:
            if desired and s.px == desired:
                return
            if desired and s.px == best and more_aggr:
                return
            behind = (best - s.px if best > s.px else 0) if side == BUY else (s.px - best if s.px > best else 0)
            if desired and 0 < behind <= a.keep_ticks and more_aggr:
                return
            out.append(S_CANCEL.pack(CANCEL, 32, s.coid, seq, b"", 0))
            s.live = False
        improves = desired > best if side == BUY else (desired and desired < best)
        if desired and improves:
            coid += 1
            s.coid, s.px, s.live = coid, desired, True
            side_of[coid] = side
            out.append(S_NEW.pack(NEW, 32, coid, seq, desired, a.qty, side, 0, 1, 0, 0))

    stop = [False]
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__(0, True))   # report stats when killed
    while time.monotonic() < end and not stop[0]:
        latest = None
        try:
            while True:
                d = sock.recv(64)
                if len(d) != 32:
                    continue
                t = struct.unpack_from("<H", d)[0]
                if t == TRADE:
                    _, _, _, ts, _, b, s_, _ = S_TRADE.unpack(d)
                    for sign, on in ((1, b), (-1, s_)):
                        if on:
                            flow.append((ts, sign))
                            net += sign
                elif t >= ACK:
                    _, _, cid, px, q, leaves, _, _ = S_REP.unpack(d)
                    sd = side_of.get(cid)
                    s = bid if sd == BUY else ask
                    cur = s.live and s.coid == cid
                    if t == FILL:
                        pos += q if sd == BUY else -q
                        if cur and not leaves:
                            s.live = False
                    elif t in (REJECT, CANCELLED) and cur:
                        s.live = False
                elif t in (TOB, TOB_C):
                    tob = S_TOB.unpack(d)
                    if tob[2] >= last_seq:
                        last_seq = tob[2]
                        if t == TOB:
                            latest = (tob, time.perf_counter_ns())
        except BlockingIOError:
            pass
        if latest is None:
            continue
        (_, _, seq, ets, b, bq, k, kq), t_in = latest
        if not b or not k or k <= b:
            continue
        spread = k - b
        db, da = b, k
        if spread >= 3:
            db, da = b + 1, k - 1
        elif spread == 2:
            if pos < 0 or (pos == 0 and bq >= kq):
                db = b + 1
            else:
                da = k - 1
        if pos + a.qty > a.max_pos:
            db = 0
        if pos - a.qty < -a.max_pos:
            da = 0
        if window_ns:
            while flow and flow[0][0] + window_ns <= ets:
                net -= flow.popleft()[1]
            if net >= a.flow_net:
                da = 0
            if net <= -a.flow_net:
                db = 0
        out.clear()
        plan(bid, BUY, db, b, seq)
        plan(ask, SELL, da, k, seq)
        if out:
            for m in out:
                sock.send(m)
            t2t.append(time.perf_counter_ns() - t_in)
    if t2t:
        t2t.sort()
        p = lambda q: t2t[min(len(t2t) - 1, int(q / 100 * len(t2t)))] / 1e3  # noqa: E731
        print(f"{a.name}: tick-to-trade in process p50 {p(50):.1f}us p99 {p(99):.1f}us (n={len(t2t)}), position {pos:+d}",
              flush=True)


if __name__ == "__main__":
    main()
