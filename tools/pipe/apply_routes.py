#!/usr/bin/env python3
"""Attach a router's `routes.json` to a placement, producing an L2 solution.

This is the seam between "a placement" and "a route": it takes an L0/L1
solution plus one router output and yields the L2 object that `evaluate.py`
feeds to the mapper.  Keeping it separate from `pipe/routing.py` makes it
possible to compare routes for a *fixed* placement without re-running the
solver - which is what the wrap experiments need.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import schema  # noqa: E402


def attach(sol, routes_path, collapse=None, keep_long=True):
    with open(routes_path) as fh:
        data = json.load(fh)
    routes = data.get("routes", data)
    placement = {p["node"]: (p["x"], p["y"], p["t"]) for p in sol.placement}
    out = []
    dropped = 0
    for r in routes:
        path = r.get("path") or []
        steps = []
        for st in path:
            if isinstance(st, (list, tuple)):
                x, y, t, port = st
            else:
                raise SystemExit("route path must be a list of (x,y,t,port)")
            steps.append([int(x), int(y), int(t), port])
        if not steps:
            continue
        if collapse:
            steps = collapse(steps)
        out.append({"src": r["src"], "dst": r["dst"],
                    "operand": r.get("operand", "I1"), "path": steps})
        if len(steps) > sol.ii - 1:
            pass
    l2 = schema.Solution(kernel=sol.kernel, arch=sol.arch, xdim=sol.xdim,
                         ydim=sol.ydim, freedom="L2", ii=sol.ii,
                         placement=[{"node": n, "x": p[0], "y": p[1], "t": p[2]}
                                    for n, p in sorted(placement.items())],
                         routing=out, metrics=dict(sol.metrics or {}),
                         provenance={"source": "attach", "routes": routes_path})
    l2.provenance["routed_edges"] = len(out)
    l2.provenance["placement_from"] = (sol.provenance or {}).get("source", "?")
    return l2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sol", required=True)
    ap.add_argument("--routes", required=True)
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--collapse", action="store_true")
    args = ap.parse_args()
    sol = schema.Solution.load(args.sol)
    collapse = None
    if args.collapse:
        from sol.portpath import collapse_single_pe as collapse
    l2 = attach(sol, args.routes, collapse=collapse)
    l2.save(args.out)
    print("%s: %d edge(s) attached -> %s" % (sol.kernel, len(l2.routing), args.out))


if __name__ == "__main__":
    main()
