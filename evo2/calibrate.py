"""Measure what one unit of deterministic time costs in wall clock, on this machine.

A deterministic budget is only useful if it is also *bounded* in wall clock, so
every solve also carries `--time-limit`.  This script runs the same solve twice at
a few budgets, records wall/det, and checks that the two runs agree -- the second
part matters more than the first: if the pins differ, `--det-time` is not actually
deterministic here (wrong or-tools build, too few workers, a shared machine with
cgroup throttling) and the whole evaluation scheme has to be reconsidered before
spending hours on it.

    python -m evo2.calibrate                    # writes evo2/calibration.json
"""

import json
import os
import subprocess
import sys
import time

from . import paths, runner, split


def solve(kernel, ii, det, wall, threads=8, tag="c"):
    x, y, _, _ = runner.dims_of(kernel)
    d = paths.ensure(os.path.join(paths.WORK, "calib"))
    out = os.path.join(d, "%s_%s_%s.txt" % (tag, kernel, det))
    cmd = [paths.PY, paths.ILP,
           "--dfg", os.path.join(paths.DATA, kernel, "dfg.xml"),
           "--arch", os.path.join(paths.DATA, kernel, "arch.json"),
           "--ii", str(ii), "--max-ii", str(ii),
           "--time-limit", str(wall), "--det-time", str(det),
           "--relax", "auto", "-o", out]
    env = dict(os.environ, CP_SAT_THREADS=str(threads), CP_SAT_SEED="0")
    t0 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=wall + 120, env=env)
    took = time.time() - t0
    text = open(out).read() if os.path.isfile(out) else ""
    ok = "nodes" in text or text.strip().startswith("#")
    return {"wall": round(took, 2), "ok": bool(ok and text),
            "pins": text.strip(), "info": (r.stdout or "").strip().splitlines()[-1:] ,
            "rc": r.returncode, "cmd": " ".join(cmd[1:])}


def calibrate(kernels=None, budgets=(5.0, 20.0), reps=2, threads=8, wall_factor=8.0):
    kernels = kernels or ["trmm", "conv2d_2x2", "gemm_w1"]
    meta = json.load(open(paths.REFERENCE))["kernels"] if os.path.isfile(paths.REFERENCE) else {}
    rows = []
    for k in kernels:
        ii = int((meta.get(k) or {}).get("bound") or 4)
        for det in budgets:
            first = None
            for rep in range(reps):
                r = solve(k, ii, det, det * wall_factor, threads=threads,
                          tag="r%d" % rep)
                same = None if first is None else (r["pins"] == first)
                first = r["pins"] if first is None else first
                rows.append({"kernel": k, "ii": ii, "det": det, "rep": rep,
                             "wall": r["wall"], "ratio": round(r["wall"] / det, 2),
                             "ok": r["ok"], "same_pins_as_rep0": same,
                             "info": r["info"]})
                print("  %-12s ii=%d det=%-5.1f rep=%d  wall=%6.1fs  ratio=%5.2f  %s%s"
                      % (k, ii, det, rep, r["wall"], r["wall"] / det,
                         "solved" if r["ok"] else "unsolved",
                         "" if same is None else ("  identical" if same else "  DIFFERS")))
    ratios = [r["ratio"] for r in rows if r["ok"]]
    determ = [r["same_pins_as_rep0"] for r in rows if r["same_pins_as_rep0"] is not None]
    out = {
        "wall_scale": round(max(ratios) * 1.3, 2) if ratios else split.WALL_SCALE,
        "ratio_median": round(sorted(ratios)[len(ratios) // 2], 2) if ratios else None,
        "reproducible": all(determ) if determ else None,
        "pairs": len(determ),
        "threads": threads,
        "rows": rows,
    }
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibration.json"), "w") as fh:
        json.dump(out, fh, indent=1)
        fh.write("\n")
    print("\nwall_scale=%.2f  (median ratio %s)  reproducible=%s over %d pairs"
          % (out["wall_scale"], out["ratio_median"], out["reproducible"], out["pairs"]))
    if determ and not all(determ):
        print("WARNING: --det-time did not produce identical pins; fix that before evolving.")
    return out


if __name__ == "__main__":
    ks = sys.argv[1:] or None
    calibrate(ks)
