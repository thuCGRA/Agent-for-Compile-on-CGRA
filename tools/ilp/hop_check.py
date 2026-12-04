#!/usr/bin/env python3
"""How many PE-to-PE hops does a value make inside ONE clock cycle?

HyCUBE forwards a value combinationally through crossbars, so a route may cross
several PEs without spending a register.  That is bounded by the clock period
(the mapper calls it MaxHops) and by the simulator's per-cycle evaluation.  The
MRRG router has no such bound: any zero-cost arc chain is "free".  This tool
measures, per solution, the longest same-cycle hop chain and whether a route
enters the same PE twice in one cycle.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402


def measure(sol):
    ii = sol.ii
    worst, worst_edge, revisit, total_hops = 0, None, [], 0
    for r in sol.routing:
        p = r["path"]
        seg_hops, seen = 0, {(p[0][0], p[0][1])} if p else set()
        for k in range(1, len(p)):
            if (p[k][2] - p[k - 1][2]) % ii == 1:      # a register step: new cycle
                seg_hops, seen = 0, {(p[k][0], p[k][1])}
                continue
            a, b = (p[k - 1][0], p[k - 1][1]), (p[k][0], p[k][1])
            if a != b:
                seg_hops += 1
                total_hops += 1
                if b in seen:
                    revisit.append((r["src"], r["dst"]))
                seen.add(b)
                if seg_hops > worst:
                    worst, worst_edge = seg_hops, (r["src"], r["dst"])
    return worst, worst_edge, sorted(set(revisit)), total_hops


def main():
    print("%-30s %-3s %-5s %-9s %-10s %-6s %s" % (
        "solution", "II", "edges", "max hops", "worst edge", "hops", "same-cycle PE revisits"))
    for a in sys.argv[1:]:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            name = os.path.basename(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
        w, e, rv, th = measure(sol)
        print("%-30s %-3d %-5d %-9d %-10s %-6d %s" % (
            name[:30], sol.ii, len(sol.routing), w,
            "%d>%d" % e if e else "-", th,
            " ".join("%d>%d" % x for x in rv[:6]) or "-"))


if __name__ == "__main__":
    main()
