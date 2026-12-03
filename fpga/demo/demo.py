#!/usr/bin/env python3
"""Decision-time demo: M4 Max vs KV260 fabric, at http://localhost:8090.

  python3 demo/demo.py          snapshot: one measurement, with a button to re-measure the Mac. The FPGA numbers come
                                from one run at startup if the board answers, else from the recorded run.
  python3 demo/demo.py -live    both sides update continuously; the FPGA stays at 0 until the board is read.

Using the board needs an SSH key on it (ssh-copy-id) and the overlay loaded (fpga/README.md, step 2).
"""
import argparse, csv, getpass, io, json, shutil, subprocess, threading, time, webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "demo" / "build"
VEC = BUILD / "vectors"
PARAMS = ROOT / "cpu-stoikov" / "params" / "INTC_2012-06-21.hex"
FILES = ("stream_in.hex", "stream_out.hex")
BATCH = 2000          # board messages per update
HISTORY = 120         # points kept for the live chart

ap = argparse.ArgumentParser()
ap.add_argument("-live", "--live", action="store_true", help="update continuously")
ap.add_argument("--board", default="ubuntu@192.168.10.2")
ap.add_argument("--port", type=int, default=8090)
args = ap.parse_args()

SSH = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=2"]
password = ""
RECORDED = ROOT / "output" / "latency" / "kv260-mbox.csv"

lock = threading.Lock()
measuring = threading.Lock()   # one Mac measurement at a time
state = {"live": args.live, "recorded": False, "mac": None, "fpga": None, "status": "looking for the board", "source": "",
         "mac_history": deque(maxlen=HISTORY), "fpga_history": deque(maxlen=HISTORY)}
mac_proc = None


def run(cmd, stdin=None):
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=180)


def build():
    VEC.mkdir(parents=True, exist_ok=True)
    exe = BUILD / "mac_bench"
    subprocess.run(["c++", "-O3", "-mcpu=native", "-std=c++17", "-Wno-unknown-pragmas",
                    f"-I{ROOT}/cpu-stoikov/include", f"-I{ROOT}/matching-engine/include", f"-I{ROOT}/fpga/hls",
                    "-o", str(exe), str(ROOT / "demo" / "mac_bench.cpp")], check=True)
    local = ROOT / "output" / "fpga_vectors"
    if all((local / f).exists() for f in FILES):
        for f in FILES:
            shutil.copy(local / f, VEC / f)
        state["source"] = "real INTC book updates"
    else:
        subprocess.run([str(exe), str(PARAMS), str(VEC), "--make"], check=True)
        state["source"] = "synthetic book updates"
    return exe


def mac_loop(exe):
    global mac_proc
    while True:   # restarted when the inputs change
        mac_proc = subprocess.Popen([str(exe), str(PARAMS), str(VEC)], stdout=subprocess.PIPE, text=True)
        for line in mac_proc.stdout:
            m = json.loads(line)
            with lock:
                state["mac"] = m
                state["mac_history"].append(m["worst"])
        mac_proc.wait()
        time.sleep(1)


def connect():
    """Gives the board the same inputs as the Mac, preferring the real ones it may already hold."""
    if state["source"].startswith("synthetic"):
        tmp = BUILD / "from_board"
        tmp.mkdir(exist_ok=True)
        if all(run(["scp", "-q", *SSH, f"{args.board}:race/fpga_vectors/{f}", str(tmp / f)]).returncode == 0 for f in FILES):
            for f in FILES:
                (tmp / f).replace(VEC / f)
            with lock:
                state["source"] = "real INTC book updates"
                state["mac_history"].clear()
            if mac_proc:
                mac_proc.terminate()
    if run(["ssh", *SSH, args.board, "mkdir -p race/demo_vectors"]).returncode:
        return False
    return run(["scp", "-q", *SSH, *(str(VEC / f) for f in FILES), f"{args.board}:race/demo_vectors/"]).returncode == 0


def summarize(text):
    """A latency-bench CSV -> the numbers on the page, or None without cycle-counter readings."""
    rows = list(csv.DictReader(io.StringIO(text)))
    timed = [r for r in rows if r.get("engine_cycles")]
    if not timed:
        return None
    cyc = sorted(int(r["engine_cycles"]) for r in timed)
    per = float(timed[0]["engine_ns"]) / int(timed[0]["engine_cycles"])
    mid = cyc[len(cyc) // 2]
    return {"ns": mid * per, "cycles": mid, "mhz": 1000 / per, "worst": cyc[-1] * per,
            "jitter": (cyc[-1] - cyc[0]) * per, "n": len(cyc), "total": len(rows),
            "exact": sum(r["bit_exact"] == "1" for r in rows)}


def measure_fpga(count=BATCH):
    """One batch on the board. Returns (result, None) or (None, why not)."""
    # board_contestant refuses to touch the fabric without the matching overlay; never override that here
    cmd = ("cd race && sudo -S -p '' sh -c './board_contestant --engine pl --latency-bench demo_vectors "
           f"--max {count} --csv demo-fpga.csv >&2 && cat demo-fpga.csv'")
    p = run(["ssh", *SSH, args.board, cmd], stdin=password + "\n")
    if p.returncode:
        return None, (p.stderr.strip().splitlines() or ["board run failed"])[-1]
    result = summarize(p.stdout)
    return result, None if result else "board answered without cycle-counter readings"


def measure_mac(exe):
    """One window of the Mac measurement."""
    p = subprocess.Popen([str(exe), str(PARAMS), str(VEC)], stdout=subprocess.PIPE, text=True)
    try:
        return json.loads(p.stdout.readline())
    finally:
        p.terminate()
        p.wait()


def snapshot(exe):
    """Fills the page once: the board if it answers, else the recorded run."""
    global password
    result, why = None, "board not reachable"
    try:
        if run(["ssh", *SSH, args.board, "true"]).returncode == 0:
            password = getpass.getpass("Board sudo password (Enter if it needs none): ")
            if connect():
                print("Running the FPGA...", flush=True)
                result, why = measure_fpga(100000)
            else:
                why = "could not copy inputs to the board"
    except subprocess.TimeoutExpired:
        why = "board stopped responding"
    state["recorded"] = result is None
    if result is None:
        print(f"Using the recorded FPGA run ({why}).")
        result = summarize(RECORDED.read_text())
    state["fpga"] = result
    print("Measuring the Mac...", flush=True)
    state["mac"] = measure_mac(exe)


def fpga_loop():
    connected, batches = False, 0
    while True:
        try:
            if not connected:
                p = run(["ssh", *SSH, args.board, "true"])
                if p.returncode:
                    why = "SSH key not set up: run ssh-copy-id" if "Permission denied" in p.stderr else "no FPGA currently read"
                    result = None
                else:
                    connected = connect()
                    result, why = (measure_fpga() if connected else (None, "could not copy inputs to the board"))
            else:
                result, why = measure_fpga()
        except subprocess.TimeoutExpired:
            result, why = None, "board stopped responding"
        with lock:
            state["fpga"] = result
            if result:
                batches += 1
                state["status"] = f"batch {batches}"
                state["fpga_history"].append(result["worst"])
            else:
                connected = False
                state["status"] = why
                state["fpga_history"].clear()
        time.sleep(0.3 if result else 2)


def current():
    with lock:
        return json.dumps({k: list(v) if isinstance(v, deque) else v for k, v in state.items()}).encode()


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):   # snapshot mode: re-measure the Mac
        if self.path != "/run" or args.live:
            return self.send_error(404)
        with measuring:
            m = measure_mac(exe)
            with lock:
                state["mac"] = m
        self.reply(current())

    def do_GET(self):
        if self.path == "/":
            self.reply((ROOT / "demo" / "page.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/data":
            self.reply(current())
        else:
            self.send_error(404)

    def log_message(self, *a):
        pass


exe = build()
server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
if args.live:
    password = getpass.getpass("Board sudo password (Enter if it needs none): ")
    threading.Thread(target=mac_loop, args=(exe,), daemon=True).start()
    threading.Thread(target=fpga_loop, daemon=True).start()
else:
    snapshot(exe)
url = f"http://localhost:{args.port}"
print(f"{'Live' if args.live else 'Snapshot'} at {url}  (Ctrl-C to stop)", flush=True)
webbrowser.open(url)
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    if mac_proc:
        mac_proc.terminate()
