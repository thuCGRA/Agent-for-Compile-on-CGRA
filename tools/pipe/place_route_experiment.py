"""Benchmark placing x routing with one evaluator and explicit II retries.

The native row is the mapper's recorded reference.  The six measured rows are:
PathFinder/SA/CP-SAT placement crossed with PathFinder (delegate) or MRRG routing.
Every attempt is appended to attempts.csv; summary.csv selects the first PASS,
otherwise the least-bad attempt.  All solvers run single-threaded with fixed seeds.
"""
import argparse
import copy
import csv
import json
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
from pipe.problem import Problem
from pipe import placing, routing
from sol import adapt
from sol.evaluate import evaluate

KERNELS = ["array_add", "array_cond", "conv2", "fir", "gemm", "gemm_w1",
           "hpcg", "mac", "microspeech_1", "microspeech_2", "microspeech_4",
           "mults1", "mults2", "sum", "trmm"]
COMBOS = [("PathFinder", "PathFinder", "astar", "delegate"),
          ("PathFinder", "MRRG", "astar", "mrrg"),
          ("SA", "PathFinder", "sa", "delegate"),
          ("SA", "MRRG", "sa", "mrrg"),
          ("CP-SAT", "PathFinder", "ilp", "delegate"),
          ("CP-SAT", "MRRG", "ilp", "mrrg")]
FIELDS = ["kernel", "nodes", "placing", "routing", "attempt", "attempts", "ii_requested",
          "ii_asked", "ii_used", "freedom", "ok", "stage", "matches",
          "mismatches", "cycles", "lat", "hops", "regs", "edges", "pins_applied",
          "pins_total", "wall_map", "wall_sim", "wall_total", "mapper_sha",
          "sim_sha", "route_status", "error"]
RE_CYCLES = re.compile(r"CGRA cycles:\s*(\d+)")
RE_LAT = re.compile(r"\blat\s*=\s*(\d+)")


def _read(path):
    try:
        return open(path, encoding="utf-8", errors="replace").read()
    except (IOError, OSError):
        return ""


def _row_base(prob, pname, rname, attempt, ii):
    return {"kernel": prob.kernel, "nodes": len(prob.nodes), "placing": pname,
            "routing": rname, "attempt": attempt, "attempts": 1, "ii_requested": ii,
            "ii_asked": ii, "ii_used": None, "freedom": "", "ok": False,
            "stage": "", "matches": None, "mismatches": None, "cycles": None,
            "lat": None, "hops": None, "regs": None, "edges": None,
            "pins_applied": None, "pins_total": None, "wall_map": None,
            "wall_sim": None, "wall_total": None, "mapper_sha": "", "sim_sha": "",
            "route_status": "", "error": ""}


def _finish(row, rep, sol, started, scratch=""):
    d = rep.data
    for key in ("ii_asked", "ii_used", "freedom", "ok", "stage", "matches",
                "mismatches", "lat", "hops", "regs", "edges", "pins_applied",
                "pins_total", "wall_map", "wall_sim", "wall_total", "mapper_sha",
                "sim_sha", "error"):
        if key in d and d[key] is not None:
            row[key] = d[key]
    row["wall_total"] = round(time.time() - started, 3)
    row["route_status"] = (sol.provenance.get("router_status", "")
                           if sol is not None else "")
    if scratch:
        simlog = _read(os.path.join(scratch, "sim.log"))
        maplog = _read(os.path.join(scratch, "map.log"))
        m = RE_CYCLES.search(simlog)
        if m:
            row["cycles"] = int(m.group(1))
        m = RE_LAT.search(maplog)
        if m:
            row["lat"] = int(m.group(1))
    if row["stage"] == "done" and row["mismatches"] == 0 and row["matches"]:
        row["ok"] = True
    return row


def run_cell(prob, pname, rname, placer, router, ii, attempt, args, cache=None):
    started = time.time()
    row = _row_base(prob, pname, rname, attempt, ii)
    sol = None
    try:
        cache_key = (placer, int(ii))
        if cache is not None and cache_key in cache:
            cached = cache[cache_key]
            if isinstance(cached, Exception):
                raise cached
            sol = copy.deepcopy(cached)
        else:
            try:
                sol = placing.PLACERS[placer](prob, ii=ii, timeout=args.place_timeout,
                                              time_limit=args.solve_time)
            except Exception as exc:
                if cache is not None:
                    cache[cache_key] = exc
                raise
            if cache is not None:
                cache[cache_key] = copy.deepcopy(sol)
        row["freedom"] = sol.freedom
        row["ii_asked"] = sol.ii
        routed = routing.ROUTERS[router](prob, sol, time_limit=args.solve_time,
                                         slack=args.slack, max_wrap=args.max_wrap,
                                         allow_long=True)
        if routed is not None:
            sol = routed
        sol.validate()
        rep = evaluate(sol, prob.dir, args.binaries, mem=prob.mem,
                       timeout_map=args.timeout_map, timeout_sim=args.timeout_sim,
                       label=prob.kernel, keep=True, simcap=args.simcap)
        scratch = rep.data.get("scratch", "")
        code = 0 if rep.data["ok"] else (2 if rep.data["stage"] in ("done", "hang")
                                         else 1)
        rep.close(code)
        _finish(row, rep, sol, started, scratch)
        if args.save_solutions:
            tag = "%s__%s__%s__a%d" % (prob.kernel, placer, router, attempt)
            sol.save(os.path.join(args.out, tag + ".solution.json"))
            with open(os.path.join(args.out, tag + ".report.json"), "w") as fh:
                json.dump(rep.data, fh, indent=1, ensure_ascii=False)
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
        return row
    except Exception as exc:  # every failed cell remains a data row
        row["stage"] = row["stage"] or ("route" if sol is not None else "placement")
        row["error"] = ("%s: %s" % (type(exc).__name__, exc)).replace("\n", " ")[:400]
        row["wall_total"] = round(time.time() - started, 3)
        return row


def run_native(prob, args):
    started = time.time()
    row = _row_base(prob, "PathFinder(native)", "PathFinder(native)", 0, 0)
    sol = None
    try:
        sol, log = adapt.from_baseline(prob.dir)
        row["freedom"] = sol.freedom
        row["ii_asked"] = sol.ii
        rep = evaluate(sol, prob.dir, args.binaries, mem=prob.mem,
                       timeout_map=args.timeout_map, timeout_sim=args.timeout_sim,
                       label=prob.kernel, keep=True, simcap=args.simcap)
        scratch = rep.data.get("scratch", "")
        rep.close(0 if rep.data["ok"] else 2)
        _finish(row, rep, sol, started, scratch)
        row["route_status"] = "baseline:" + os.path.basename(log)
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    except Exception as exc:
        row["stage"] = "native"
        row["error"] = ("%s: %s" % (type(exc).__name__, exc)).replace("\n", " ")[:400]
        row["wall_total"] = round(time.time() - started, 3)
    return row


def rank(row):
    ii = row.get("ii_used") or row.get("ii_asked") or 9999
    mm = row.get("mismatches")
    if row.get("ok"):
        return (0, ii, 0, row.get("wall_total") or 0)
    return (1, mm if mm is not None else 999999, ii,
            row.get("wall_total") or 0)


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            out = dict(row)
            out["ok"] = "PASS" if row.get("ok") else "FAIL"
            w.writerow(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernels", nargs="+", default=KERNELS)
    ap.add_argument("--out", required=True)
    ap.add_argument("--solve-time", type=float, default=20.0)
    ap.add_argument("--place-timeout", type=float, default=90.0)
    ap.add_argument("--timeout-map", type=float, default=90.0)
    ap.add_argument("--timeout-sim", type=float, default=30.0)
    ap.add_argument("--simcap", type=int, default=200000)
    ap.add_argument("--slack", type=int, default=1)
    ap.add_argument("--max-wrap", type=int, default=2)
    ap.add_argument("--max-attempts", type=int, default=2)
    ap.add_argument("--binaries", default=os.path.join(ROOT, "out"))
    ap.add_argument("--save-solutions", action="store_true")
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)
    os.environ.setdefault("CP_SAT_THREADS", "1")
    os.environ.setdefault("CP_SAT_SEED", "0")
    os.environ.setdefault("SA_SEED", "0")
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    attempts = []
    summaries = []
    for kernel in args.kernels:
        try:
            prob = Problem(os.path.join(args.binaries, kernel))
            native = run_native(prob, args)
            attempts.append(native)
            native = dict(native)
            native["attempts"] = 1
            summaries.append(native)
            write_csv(os.path.join(args.out, "attempts.csv"), attempts)
            write_csv(os.path.join(args.out, "summary.csv"), summaries)
            print("NATIVE %-14s II=%s %s/%s %s" %
                  (kernel, native["ii_used"], native["matches"], native["mismatches"],
                   "PASS" if native["ok"] else native["stage"]), flush=True)
            native_ii = native["ii_used"] or 4
        except Exception as exc:
            print("SETUP %s %s" % (kernel, exc), flush=True)
            continue
        placement_cache = {}
        for pname, rname, placer, router in COMBOS:
            cell_rows = []
            next_ii = 0
            for attempt in range(args.max_attempts):
                row = run_cell(prob, pname, rname, placer, router, next_ii,
                               attempt, args, cache=placement_cache)
                attempts.append(row)
                cell_rows.append(row)
                write_csv(os.path.join(args.out, "attempts.csv"), attempts)
                print("%-14s %-10s %-10s a%d II=%s %s/%s %-7s %.1fs %s" %
                      (kernel, pname, rname, attempt, row["ii_used"] or row["ii_asked"],
                       row["matches"], row["mismatches"],
                       "PASS" if row["ok"] else row["stage"],
                       row["wall_total"] or 0, row["error"][:70]), flush=True)
                if row["ok"]:
                    break
                if attempt + 1 >= args.max_attempts:
                    break
                base = row["ii_used"] or row["ii_asked"] or native_ii
                next_ii = max(1, int(base) + 1)
            best = min(cell_rows, key=rank)
            best = dict(best)
            best["attempts"] = len(cell_rows)
            summaries.append(best)
            write_csv(os.path.join(args.out, "summary.csv"), summaries)
    write_csv(os.path.join(args.out, "attempts.csv"), attempts)
    write_csv(os.path.join(args.out, "summary.csv"), summaries)
    print("SUMMARY cells=%d pass=%d attempts=%d" %
          (len(summaries), sum(1 for r in summaries if r["ok"]), len(attempts)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
