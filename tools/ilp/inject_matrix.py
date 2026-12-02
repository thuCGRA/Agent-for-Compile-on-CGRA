#!/usr/bin/env python3
"""Inject-mode A*: phase pins vs absolute-time pins, with and without the
port-occupancy check.

For every placement (the mapper's own, and the CP-SAT placements of earlier
runs) the routing is thrown away and the mapper's inject A* routes it again
under six settings:  pins {phase, lat} x --inject_busy {0, 1, 2}.

    inject_matrix.py [kernel ...] [--out DIR]
"""
import argparse
import csv
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
for d in (TOOLS, os.path.join(TOOLS, "sol"), os.path.join(TOOLS, "ilp")):
    sys.path.insert(0, d)
from sol import adapt, schema            # noqa: E402
from sol.evaluate import evaluate        # noqa: E402

KERNELS = ["trmm", "sum", "array_add", "fir", "conv2", "mac", "array_cond", "gemm_w1"]


def placements(kernel, binaries):
    kdir = os.path.join(binaries, kernel)
    ref, _ = adapt.from_baseline(kdir)
    yield "PathFinder", "native", ref
    seen = set()
    for pat in ("runs/se3/%s__place-route*.route.solution.json",
                "runs/ms1/%s__place-route*.route.solution.json"):
        for f in sorted(glob.glob(pat % kernel)):
            sol = schema.Solution.load(f)
            sig = tuple(sorted(sol.slots().items()))
            if sig in seen:
                continue
            seen.add(sig)
            if not adapt.attach_lat(sol, kdir):
                print("  %s: routes define no schedule, skipped" % f)
                continue
            tag = os.path.basename(f).split(".")[0].split("__")
            yield "CP-SAT", "%s/%s" % (f.split("/")[1], tag[-1] if len(tag) > 2 else "s0"), sol


def judge(sol, kdir, binaries, pins, busy):
    os.environ["PIN_LAT"] = "1" if pins == "lat" else "0"
    os.environ["INJECT_BUSY"] = str(busy)
    rep = evaluate(sol, kdir, binaries, timeout_map=300.0, timeout_sim=120.0,
                   label=sol.kernel, simcap=200000)
    d = rep.data
    rep.close(0 if d["ok"] else 2)
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kernels", nargs="*", default=KERNELS)
    ap.add_argument("--binaries", default="out")
    ap.add_argument("--out", default="runs/inject_matrix")
    args = ap.parse_args()
    # evaluate() runs the mapper inside a scratch directory
    args.binaries = os.path.abspath(args.binaries)
    os.makedirs(args.out, exist_ok=True)
    cols = ["kernel", "placing", "source", "ii", "pins", "inject_busy", "ok", "stage",
            "matches", "mismatches", "wall_map", "error"]
    rows = []
    for k in args.kernels:
        kdir = os.path.join(args.binaries, k)
        for placing, source, sol in placements(k, args.binaries):
            l1 = adapt.project(sol, "L1")
            for pins in ("phase", "lat"):
                for busy in (0, 1, 2):
                    d = judge(l1, kdir, args.binaries, pins, busy)
                    rows.append({"kernel": k, "placing": placing, "source": source,
                                 "ii": l1.ii, "pins": pins, "inject_busy": busy,
                                 "ok": int(bool(d["ok"])), "stage": d.get("stage"),
                                 "matches": d.get("matches"), "mismatches": d.get("mismatches"),
                                 "wall_map": d.get("wall_map"),
                                 "error": (d.get("error") or "")[:80]})
                    r = rows[-1]
                    print("%-11s %-10s %-10s pins=%-5s busy=%d  %s" % (
                        k, placing, source, pins, busy,
                        "PASS %s/%s" % (r["matches"], r["mismatches"]) if r["ok"] else
                        ("%s/%s" % (r["matches"], r["mismatches"]) if r["matches"] is not None
                         else "%s: %s" % (r["stage"], r["error"][:50]))), flush=True)
    with open(os.path.join(args.out, "report.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print("\n%-10s %-6s %-5s %s" % ("placing", "pins", "busy", "pass / placements"))
    for placing in ("PathFinder", "CP-SAT"):
        for pins in ("phase", "lat"):
            for busy in (0, 1, 2):
                sel = [r for r in rows if (r["placing"], r["pins"], r["inject_busy"]) == (placing, pins, busy)]
                print("%-10s %-6s %-5d %d / %d" % (placing, pins, busy, sum(r["ok"] for r in sel), len(sel)))


if __name__ == "__main__":
    main()
