"""Times each scene of heavy_body.py in ManimGX at 1080p60: rounds interleaved, one render at a time, 16 threads."""
import csv, os, re, resource, shutil, subprocess, sys, threading, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
W = Path(os.environ["BENCH_DIR"]); W.mkdir(parents=True, exist_ok=True)
OUT = HERE / "results"; OUT.mkdir(exist_ok=True)
ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 5
LIMIT = 300   # s; a scene that takes longer is reported as too slow and not repeated
SCENES = ("Blank DotsCloud1k DotsCloud10k DotsCloud50k DotsObjects1k DotsObjects10k TracksJoined1k TracksJoined10k "
          "TracksReveal10k TracksObjects1k TracksObjects10k CellsZoom MovingCloud10k MovingCloud50k MovingObjects1k MovingObjects10k").split()
os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:16])
os.environ["UV_CACHE_DIR"] = str(W / "uv_cache")
os.environ["UV_PYTHON_INSTALL_DIR"] = str(W / "python")
if not (W / "venv/bin/manimgx").exists():
    subprocess.run(["uv", "venv", "-p", "3.13", str(W / "venv")], check=True)
    subprocess.run(["uv", "pip", "install", "-p", str(W / "venv/bin/python"), "manimgx==0.1.1"], check=True)

def gpu(stop, seen):
    q = ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"]
    while not stop.wait(0.3):
        seen.append([int(x) for x in subprocess.run(q, capture_output=True, text=True, check=True).stdout.split(",")])

rows, slow, k = [], set(), 0
for i in range(ROUNDS):
    for s in SCENES:
        k += 1
        if s in slow: continue
        stop, seen = threading.Event(), []; th = threading.Thread(target=gpu, args=(stop, seen)); th.start()
        c0 = resource.getrusage(resource.RUSAGE_CHILDREN); t0 = time.time()
        try:
            r = subprocess.run([str(W / "venv/bin/manimgx"), "render", str(HERE / "heavy_gx.py"), s, "-o", str(W / f"{s}.mp4"),
                "-r", "1920x1080", "--fps", "60", "--crf", "14", "--preset", "slow"], capture_output=True, text=True, timeout=LIMIT)
        except subprocess.TimeoutExpired:
            r = None
        wall = time.time() - t0; stop.set(); th.join(); c1 = resource.getrusage(resource.RUSAGE_CHILDREN)
        if r is None:
            slow.add(s); rows.append([i, s, "", f">{LIMIT}", "", "", "", ""]); print(s, "TOO SLOW: over", LIMIT, "s", flush=True); continue
        done = re.search(r"rendered in ([\d.]+) s", r.stdout + r.stderr)
        if not done: sys.exit(f"FAILED {s} (exit {r.returncode}): {(r.stdout + r.stderr)[-1500:]}")
        if r.returncode:   # the video was reported complete, then the program ended badly: counted, times kept
            print(f"BAD EXIT {r.returncode} after {s} was written: {r.stderr[-300:]!r}", flush=True)
        inside = float(done.group(1))
        cpu = c1.ru_utime + c1.ru_stime - c0.ru_utime - c0.ru_stime
        rows.append([i, s, inside, round(wall, 2), round(cpu, 1), max([x[0] for x in seen], default=""), max([x[1] for x in seen], default=""), r.returncode])
        print(f"PROGRESS {k}/{ROUNDS * len(SCENES)} {s} {inside} s", flush=True)
with open(OUT / "times.csv", "w", newline="") as f:
    csv.writer(f).writerows([["round", "scene", "rendered_s", "wall_s", "cpu_s", "gpu_peak_pct", "gpu_peak_mib", "exit"], *rows])
for s in SCENES:
    if (W / f"{s}.mp4").exists(): shutil.copy(W / f"{s}.mp4", OUT)
