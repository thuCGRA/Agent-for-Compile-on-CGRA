#!/usr/bin/env python3
"""CEGIS with *local* cuts: two-stage placement/routing, but the feedback is a
small clause instead of the whole placement.

The existing tools/ilp/cegis.py forbids the entire placement whenever routing
fails.  That is sound but nearly useless: with 20 nodes over 6-16 PE slots the
number of placements is astronomical, so "not this one" moves the solver one
arbitrary step and convergence is a lottery.  (It was worse than useless until
the nogood key bug was fixed -- see docs/14 section 8.3: every clause was
silently dropped, so the loop could not learn anything at all.)

This runs the same place -> route loop, but asks the router a different
question when the physical model (MRRG_CAP=1) says INFEASIBLE:

    relax the port capacity to 2, route again, and look at *which* resource
    the relaxed solution had to share.

A shared resource is a concrete `(x, y, cycle, port)` with at least two
producers on it.  That gives a clause over a handful of placement decisions:

    not (u at its slot AND v at its slot)

which is what the solver needs to hear: move one of these two, not "everything".

Honest status of the cut: it is a *guided* cut, not a proof.  Routing with
capacity 2 chose to share that port, but a different routing of the same
placement might have avoided it, so the clause can exclude a placement that was
in fact routable.  That is the deliberate trade: a sound cut learns almost
nothing, a guided cut learns fast and is verified at the end (the loop only
reports ROUTABLE when MRRG_CAP=1 solves).

Usage
-----
    python tools/ilp/cegis_local.py --dfg out/array_add/dfg.xml \
        --arch out/array_add/arch.json --ii 4 --rounds 8 --pins-out /tmp/p.txt
"""

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ilp_mapper import build_and_solve, parse_arch, parse_dfg  # noqa: E402
import mrrg_router  # noqa: E402

OK = ("OPTIMAL", "FEASIBLE")


def route(dfg, arch_path, pins, ii, cap, time_limit, slack=1, max_wrap=2):
    """Route at a given port capacity.  MRRG_CAP is read inside solve()."""
    old = os.environ.get("MRRG_CAP")
    os.environ["MRRG_CAP"] = str(cap)
    try:
        return mrrg_router.solve(dfg, arch_path, pins, ii, slack=slack,
                                 time_limit=time_limit, max_wrap=max_wrap)
    finally:
        if old is None:
            os.environ.pop("MRRG_CAP", None)
        else:
            os.environ["MRRG_CAP"] = old


def shared_ports(res):
    """port -> {producer node indices using it}, keeping only the contested ones."""
    use = {}
    for r in res.get("routes", []):
        src = r["src"]
        for step in r["path"]:
            key = (step[0], step[1], step[2], step[3])
            use.setdefault(key, set()).add(src)
    return {k: v for k, v in use.items() if len(v) > 1}


def make_cuts(shared, pins, limit, clause_len):
    """Turn contested ports into small clauses over placement decisions."""
    ranked = sorted(shared.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    cuts = []
    for port, prods in ranked[:limit]:
        picked = sorted(prods)[:clause_len]
        if len(picked) < 2:
            continue
        clause = {n: tuple(pins[n]) for n in picked if n in pins}
        if len(clause) >= 2:
            cuts.append((port, clause))
    return cuts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dfg", required=True)
    ap.add_argument("--arch", required=True)
    ap.add_argument("--ii", type=int, required=True)
    ap.add_argument("--rounds", type=int, default=8)
    ap.add_argument("--max-hops", type=int, default=4)
    ap.add_argument("--route-cycles", type=int, default=1,
                    help="allowed cycle difference d between an edge's endpoints "
                         "beyond the source latency: 1 = {0,1} (what the mapper's "
                         "emitter can realise), -1 = anything up to manhattan+1")
    ap.add_argument("--place-time-limit", type=float, default=25.0)
    ap.add_argument("--route-time-limit", type=float, default=25.0)
    ap.add_argument("--relaxed-time-limit", type=float, default=40.0,
                    help="time limit for the capacity-2 diagnosis solve")
    ap.add_argument("--cuts", type=int, default=3,
                    help="how many contested ports to turn into clauses per round")
    ap.add_argument("--clause-len", type=int, default=2,
                    help="how many producers to put in one clause")
    ap.add_argument("--pins-out", default=None)
    ap.add_argument("--sol-out", default=None,
                    help="write the routable solution as cgra-solution/1 JSON, "
                         "so tools/sol/evaluate.py can judge it")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    os.environ.setdefault("CP_SAT_THREADS", "1")
    os.environ.setdefault("CP_SAT_SEED", "0")

    nodes = parse_dfg(args.dfg)
    arch = parse_arch(args.arch)
    print("kernel: %d node(s), arch %dx%d, II=%d" %
          (len(nodes), arch["xdim"], arch["ydim"], args.ii))

    cuts = []          # list of dicts: forbid all of these slots at once
    seen = set()
    rows = []
    t0 = time.time()
    solved = None
    solved_routes = None
    for rnd in range(1, args.rounds + 1):
        pins, info = build_and_solve(
            nodes, arch, args.ii, args.max_hops, args.place_time_limit,
            "hops", args.route_cycles, "bypass", cuts, "exactly")
        if pins is None:
            print("round %d: placement FAILED (%s) -- the cuts have excluded "
                  "every placement" % (rnd, info))
            rows.append({"round": rnd, "verdict": "place-fail", "info": info})
            break
        hops = info
        # the real question first: does the physical model accept it?
        res1 = route(args.dfg, args.arch, pins, args.ii, 1, args.route_time_limit)
        if res1["status"] in OK:
            print("round %d: placement %s | CAP=1 %s -> ROUTABLE" %
                  (rnd, hops, res1["status"]))
            rows.append({"round": rnd, "verdict": "routable", "info": hops,
                         "cap1": res1["status"], "cuts": len(cuts)})
            solved = pins
            solved_routes = res1
            break
        # diagnosis: relax to capacity 2 and see what had to be shared
        res2 = route(args.dfg, args.arch, pins, args.ii, 2, args.relaxed_time_limit)
        shared = shared_ports(res2) if res2["status"] in OK else {}
        new = make_cuts(shared, pins, args.cuts, args.clause_len)
        added = 0
        for port, clause in new:
            key = tuple(sorted(clause.items()))
            if key in seen:
                continue
            seen.add(key)
            cuts.append(clause)
            added += 1
        print("round %d: placement %s | CAP=1 %s | CAP=2 %s, %d contested port(s) "
              "(%s), +%d clause(s), total %d"
              % (rnd, hops, res1["status"], res2["status"], len(shared),
                 "; ".join("%s:%s" % ("%d,%d,c%d,%s" % (p[0], p[1], p[2], p[3]),
                                      ",".join(str(n) for n in sorted(v)))
                           for p, v in sorted(shared.items(), key=lambda kv: -len(kv[1]))[:2]),
                 added, len(cuts)))
        rows.append({"round": rnd, "verdict": "unroutable", "info": hops,
                     "cap1": res1["status"], "cap2": res2["status"],
                     "shared": len(shared), "added": added, "cuts": len(cuts)})
        if not added:
            print("       no new clause -> stop (the same ports keep coming back)")
            break
    else:
        print("round %d: budget exhausted, still not routable at CAP=1" % args.rounds)

    ok = solved is not None
    print("\n%s after %d round(s), %.1fs total"
          % ("ROUTABLE at CAP=1" if ok else "NOT ROUTABLE", len(rows), time.time() - t0))
    if solved and args.pins_out:
        with open(args.pins_out, "w") as f:
            f.write("# idx x y t  (cegis_local, CAP=1 routable)\n")
            for idx in sorted(solved):
                x, y, t = solved[idx]
                f.write("%d %d %d %d\n" % (idx, x, y, t))
        print("wrote pins -> %s" % args.pins_out)
    if solved and args.sol_out:
        sol = {
            "schema": "cgra-solution/1",
            "kernel": os.path.basename(os.path.dirname(os.path.abspath(args.dfg))),
            "arch": os.path.basename(args.arch),
            "xdim": arch["xdim"], "ydim": arch["ydim"],
            "freedom": "L2",
            "ii": args.ii,
            "placement": [{"node": int(n), "x": int(p[0]), "y": int(p[1]),
                           "t": int(p[2])} for n, p in sorted(solved.items())],
            "routing": [{"src": int(r["src"]), "dst": int(r["dst"]),
                         "operand": r["operand"],
                         "path": [[int(s[0]), int(s[1]), int(s[2]), str(s[3])]
                                  for s in r["path"]]}
                        for r in solved_routes["routes"]],
            "metrics": {"hops": sum(len(r["path"]) - 1 for r in solved_routes["routes"]),
                        "regs": sum(int(r.get("regs", 0)) for r in solved_routes["routes"])},
            "provenance": {"tool": "tools/ilp/cegis_local.py", "rounds": len(rows),
                           "cuts": len(cuts)},
        }
        json.dump(sol, open(args.sol_out, "w"), indent=1)
        print("wrote solution -> %s (%d routed edge(s))"
              % (args.sol_out, len(sol["routing"])))
    if args.json_out:
        json.dump({"rounds": rows, "ok": ok, "cuts": len(cuts)},
                  open(args.json_out, "w"), indent=1)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
