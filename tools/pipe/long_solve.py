#!/usr/bin/env python3
"""Give the CP-SAT placer and the MRRG router a long time limit and record
what they do with it.

Two stages, each one process so they can be run in parallel:

  route-native   reference (PathFinder) placement -> MRRG router -> mapper + sim
  place-route    CP-SAT placement at the reference II -> mapper A* + sim,
                 then the same placement -> MRRG router -> mapper + sim

Every solve leaves a progress file (tools/ilp/progress.py): when the first
solution appeared, when the last improvement appeared, the final gap, and how
much CPU the solve really received.  Rows go to <out>/<tag>.rows.json;
long_report.py merges them.
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
from pipe.problem import Problem  # noqa: E402
from pipe import placing, routing  # noqa: E402
from sol import adapt  # noqa: E402
from sol.evaluate import evaluate  # noqa: E402

SOLVE_KEYS = ("status", "first_solution_at", "last_improvement_at", "solutions",
              "objective_value", "best_objective_bound", "gap", "wall", "user_time",
              "cpu_share", "deterministic_time", "variables", "constraints")


def base_row(prob, ii, placing_name, routing_name, step, args):
    return {"kernel": prob.kernel, "nodes": len(prob.nodes), "ii": ii,
            "placing": placing_name, "routing": routing_name, "step": step,
            "time_limit": args.time_limit, "workers": args.workers,
            "interleave": args.interleave,
            "solver_status": "", "first_solution_s": None, "last_improvement_s": None,
            "solutions": None, "objective": None, "bound": None, "gap": None,
            "wall_s": None, "cpu_s": None, "cpu_share": None, "det_time": None,
            "variables": None, "constraints": None,
            "eval_stage": "", "ii_used": None, "matches": None, "mismatches": None,
            "ok": False, "edges": None, "hops": None, "regs": None, "error": ""}


def take_progress(row, path):
    if not os.path.isfile(path):
        return
    p = json.load(open(path))
    row["solver_status"] = p.get("status", "")
    row["first_solution_s"] = p.get("first_solution_at")
    row["last_improvement_s"] = p.get("last_improvement_at")
    row["solutions"] = p.get("solutions", len(p.get("points", [])))
    row["objective"] = p.get("objective_value")
    row["bound"] = p.get("best_objective_bound")
    row["gap"] = p.get("gap")
    row["wall_s"] = p.get("wall")
    row["cpu_s"] = p.get("cpu_time")
    row["cpu_share"] = p.get("cpu_share")
    row["det_time"] = p.get("deterministic_time")
    row["variables"] = p.get("variables")
    row["constraints"] = p.get("constraints")


def judge(row, prob, sol, args):
    rep = evaluate(sol, prob.dir, args.binaries, mem=prob.mem,
                   timeout_map=args.timeout_map, timeout_sim=args.timeout_sim,
                   label=prob.kernel, simcap=args.simcap)
    d = rep.data
    rep.close(0 if d["ok"] else 2)
    row["eval_stage"] = d.get("stage", "")
    row["ii_used"] = d.get("ii_used")
    row["matches"] = d.get("matches")
    row["mismatches"] = d.get("mismatches")
    row["ok"] = bool(d.get("ok"))
    row["edges"] = d.get("edges")
    row["error"] = (d.get("error") or "")[:200]
    if sol.routing:
        row["hops"], row["regs"] = adapt.route_cost(sol.routing)
        row["edges"] = len(sol.routing)


def route_step(prob, l1, placing_name, tag, args):
    row = base_row(prob, l1.ii, placing_name, "MRRG", "route", args)
    prog = os.path.join(args.out, tag + ".route.progress.json")
    if os.path.isfile(prog):
        os.remove(prog)
    os.environ["MRRG_PROGRESS"] = prog
    l2 = None
    try:
        l2 = routing.mrrg(prob, l1, time_limit=args.time_limit, slack=1,
                          max_wrap=2, allow_long=True)
    except Exception as exc:
        row["error"] = ("%s: %s" % (type(exc).__name__, exc))[:200]
        row["eval_stage"] = "route"
    take_progress(row, prog)
    if l2 is not None:
        l2.save(os.path.join(args.out, tag + ".route.solution.json"))
        try:
            judge(row, prob, l2, args)
        except Exception as exc:
            row["eval_stage"] = "error"
            row["error"] = ("%s: %s" % (type(exc).__name__, exc))[:200]
    return row


def place_step(prob, ii, tag, args):
    row = base_row(prob, ii, "CP-SAT", "PathFinder", "place", args)
    prog = os.path.join(args.out, tag + ".place.progress.json")
    if os.path.isfile(prog):
        os.remove(prog)
    os.environ["ILP_PROGRESS"] = prog
    l1 = None
    try:
        l1 = placing.PLACERS["ilp"](prob, ii=ii, time_limit=args.time_limit,
                                    timeout=args.time_limit + 600, max_ii=ii)
    except Exception as exc:
        row["error"] = ("%s: %s" % (type(exc).__name__, exc))[:200]
        row["eval_stage"] = "placement"
    take_progress(row, prog)
    if l1 is not None:
        l1.save(os.path.join(args.out, tag + ".place.solution.json"))
        try:
            judge(row, prob, l1, args)
        except Exception as exc:
            row["eval_stage"] = "error"
            row["error"] = ("%s: %s" % (type(exc).__name__, exc))[:200]
    return row, l1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel", required=True)
    ap.add_argument("--stage", choices=("route-native", "route-sa", "place-route"), required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--time-limit", type=float, default=1200.0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--interleave", type=int, default=1,
                    help="router only: 1 = deterministic interleaved search (what the "
                         "matrix runs use), 0 = free-running parallel portfolio")
    ap.add_argument("--tag", default="")
    ap.add_argument("--binaries", default=os.path.join(ROOT, "out"))
    ap.add_argument("--timeout-map", type=float, default=300.0)
    ap.add_argument("--timeout-sim", type=float, default=120.0)
    ap.add_argument("--simcap", type=int, default=200000)
    args = ap.parse_args()

    # both solvers run inside their own temp directory, so every path we hand
    # them through the environment has to be absolute
    args.out = os.path.abspath(args.out)
    os.makedirs(args.out, exist_ok=True)
    os.environ["MRRG_WORKERS"] = str(args.workers)
    os.environ["MRRG_INTERLEAVE"] = str(args.interleave)
    os.environ["CP_SAT_THREADS"] = str(args.workers)
    os.environ.setdefault("CP_SAT_SEED", "0")
    os.environ["SIMCAP"] = str(args.simcap)

    prob = Problem(os.path.join(args.binaries, args.kernel))
    ref, _ = adapt.from_baseline(prob.dir)
    tag = "%s__%s%s" % (prob.kernel, args.stage, ("__" + args.tag) if args.tag else "")
    rows = []
    started = time.time()
    if args.stage in ("route-native", "route-sa"):
        # GIVEN_PLACEMENT: a placement that came from the C++ mapper, judged twice:
        # once as it is (inject mode routes it edge by edge with A*), once
        # after the port-level router has routed it.
        if args.stage == "route-native":
            name, l1 = "PathFinder", adapt.project(ref, "L1")
        else:
            name, l1 = "SA", placing.PLACERS["sa"](prob, ii=0, timeout=900)
        l1.save(os.path.join(args.out, tag + ".place.solution.json"))
        prow = base_row(prob, l1.ii, name, "PathFinder", "place", args)
        try:
            judge(prow, prob, l1, args)
        except Exception as exc:
            prow["eval_stage"] = "error"
            prow["error"] = ("%s: %s" % (type(exc).__name__, exc))[:200]
        rows.append(prow)
        rows.append(route_step(prob, l1, name, tag, args))
    else:
        row, l1 = place_step(prob, int(ref.ii), tag, args)
        rows.append(row)
        if l1 is not None:
            rows.append(route_step(prob, l1, "CP-SAT", tag, args))
    with open(os.path.join(args.out, tag + ".rows.json"), "w") as fh:
        json.dump(rows, fh, indent=1)
    for r in rows:
        print("%-14s %-10s %-10s II=%s %-10s first=%s last=%s gap=%s wall=%s share=%s | %s %s/%s %s" % (
            r["kernel"], r["placing"], r["routing"], r["ii"], r["solver_status"],
            r["first_solution_s"], r["last_improvement_s"], r["gap"], r["wall_s"],
            r["cpu_share"], r["eval_stage"], r["matches"], r["mismatches"],
            "PASS" if r["ok"] else r["error"][:60]))
    print("%s done in %.0f s" % (tag, time.time() - started))
    return 0


if __name__ == "__main__":
    sys.exit(main())
