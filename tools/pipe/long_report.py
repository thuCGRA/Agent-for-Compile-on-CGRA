#!/usr/bin/env python3
"""Merge the rows and progress files of long_solve.py into one CSV and a table.

For every solve it reports when the first solution appeared, the incumbent at
fixed wall-clock marks, when the last improvement appeared, and how the run
ended.  A run that stopped at the limit without closing the gap has no
completion time; the table says so instead of extrapolating.
"""
import csv
import glob
import json
import os
import sys

MARKS = (30, 60, 120, 300, 600, 1200)
COLS = ["kernel", "nodes", "ii", "placing", "routing", "step", "tag", "time_limit",
        "workers", "interleave", "variables", "constraints", "solver_status",
        "first_solution_s", "last_improvement_s", "solutions", "objective", "bound",
        "gap", "wall_s", "cpu_s", "cpu_share", "det_time"] + \
       ["obj_at_%ds" % m for m in MARKS] + \
       ["eval_stage", "ii_used", "matches", "mismatches", "ok", "edges", "hops",
        "regs", "error"]


def incumbent_at(points, mark):
    best = None
    for p in points:
        if p[0] <= mark:
            best = p[1]
    return best


def load(out_dir):
    rows = []
    for f in sorted(glob.glob(os.path.join(out_dir, "*.rows.json"))):
        base = os.path.basename(f)[:-len(".rows.json")]
        parts = base.split("__")
        tag = parts[2] if len(parts) > 2 else ""
        for r in json.load(open(f)):
            r["tag"] = tag
            prog = os.path.join(out_dir, "%s.%s.progress.json" % (base, r["step"]))
            pts = json.load(open(prog)).get("points", []) if os.path.isfile(prog) else []
            for m in MARKS:
                r["obj_at_%ds" % m] = incumbent_at(pts, m) if m <= r["time_limit"] else None
            rows.append(r)
    return rows


def running(out_dir, done):
    """Solves still in flight: a progress file without a rows file."""
    out = []
    for f in sorted(glob.glob(os.path.join(out_dir, "*.progress.json"))):
        base = os.path.basename(f).split(".")[0]
        if base in done:
            continue
        p = json.load(open(f))
        pts = p.get("points", [])
        out.append((os.path.basename(f)[:-len(".progress.json")], p.get("status"),
                    pts[0][0] if pts else None, pts[-1][0] if pts else None, len(pts)))
    return out


def verdict(r):
    if r["ok"]:
        return "PASS %s/%s" % (r["matches"], r["mismatches"])
    if r["matches"] is not None and r["mismatches"] is not None:
        return "%s/%s" % (r["matches"], r["mismatches"])
    if r["eval_stage"] in ("route", "placement"):
        return "no solution"
    e = r["error"] or ""
    if "never terminated" in e:
        return "sim hang"
    if "Assertion" in e or "hycube_simulator" in e:
        return "sim assert"
    if "refused" in e or "infeasible" in e:
        return "mapper refused"
    return r["eval_stage"] or "?"


def fmt(v, nd=0):
    if v is None or v == "":
        return "-"
    if isinstance(v, float):
        return ("%." + str(nd) + "f") % v
    return str(v)


def main():
    out_dir = sys.argv[1]
    csv_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(out_dir, "long_solve.csv")
    rows = load(out_dir)
    order = {"route": 0, "place": 1}
    rows.sort(key=lambda r: (r["placing"] != "PathFinder", r["step"] != "route" and 0 or 0,
                             r["nodes"], r["kernel"], order.get(r["step"], 9), r["tag"]))
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print("%-14s %-5s %-3s %-18s %-4s %-10s %-7s %-7s %-8s %-7s %-6s %s" % (
        "kernel", "nodes", "II", "solve", "tag", "status", "first", "last", "gap",
        "wall", "share", "result"))
    for r in rows:
        what = "%s %s" % (r["placing"], "placement" if r["step"] == "place" else "-> MRRG")
        print("%-14s %-5s %-3s %-18s %-4s %-10s %-7s %-7s %-8s %-7s %-6s %s" % (
            r["kernel"], r["nodes"], r["ii"], what[:18], r["tag"] or "",
            r["solver_status"] or "-", fmt(r["first_solution_s"]),
            fmt(r["last_improvement_s"]),
            "-" if r["gap"] is None else "%.1f%%" % (100 * r["gap"]),
            fmt(r["wall_s"]), fmt(r["cpu_share"], 2), verdict(r)))
    done = set(os.path.basename(f)[:-len(".rows.json")]
               for f in glob.glob(os.path.join(out_dir, "*.rows.json")))
    live = running(out_dir, done)
    if live:
        print("\nstill running:")
        for name, status, first, last, n in live:
            print("  %-46s %-9s first=%s last=%s solutions=%d" % (name, status, first, last, n))
    print("\n%d row(s) -> %s" % (len(rows), csv_path))


if __name__ == "__main__":
    main()
