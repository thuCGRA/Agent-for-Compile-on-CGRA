#!/usr/bin/env python3
"""Rules the bitstream emitter enforces and the router does not model.

printHyCUBEBinary derives every mux bit from which DFG node sits on which
port.  A routing can be accepted edge by edge and still be unemittable.  This
tool checks a solution, before the mapper runs, against the rules found so far:

  bypass   one bypass bit per direction and cycle.  If producer n enters a PE
           on <DIR>_I and goes straight to <DIR>_XBARI, the read side of that
           direction's register must not hold n in the same cycle
           (PathFinderMapper.cpp:4709/4721/4733/4745).
  two-time one producer on one port of one (PE, phase) at two different
           absolute cycles: the port records a single latency, so one of the
           two consumers cannot find its source (:4571/:4618).
  dp-step  a same-PE edge written as a bare sink port (see sol/portpath.py).

Exit status 0 if every solution is clean.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402

DIRS = (("NORTH", "NR"), ("EAST", "ER"), ("WEST", "WR"), ("SOUTH", "SR"))


def check(sol, kdir):
    """Every rule is stated in absolute time, so the edges must share a frame.

    A route's steps carry phases only; the absolute cycle of a step follows from
    the consumer's absolute time T(dst) minus how many cycles back that step
    was.  Without that alignment two edges on the same port look simultaneous
    when they are a whole iteration apart.
    """
    import balance_check
    ii = sol.ii
    T, bad, phase_bad = balance_check.potentials(sol, kdir)
    if bad or phase_bad:
        return None, None, None, "unbalanced (%d edge(s) off by k*II)" % (len(bad) + len(phase_bad))
    on = {}       # (x, y, phase, port) -> {producer: set(absolute cycle)}
    bare = []
    for r in sol.routing:
        path = r["path"]
        if len(path) == 1:
            bare.append("%d>%d" % (r["src"], r["dst"]))
        rel = [0]
        for i in range(1, len(path)):
            rel.append(rel[-1] + (1 if (path[i][2] - path[i - 1][2]) % ii == 1 else 0))
        end = T[r["dst"]]
        for i, st in enumerate(path):
            on.setdefault((st[0], st[1], st[2] % ii, st[3]), {}).setdefault(
                r["src"], set()).add(end - (rel[-1] - rel[i]))
    bypass = []
    for (x, y, t, port), prods in sorted(on.items()):
        for name, reg in DIRS:
            if port != name + "_XBARI":
                continue
            inp = on.get((x, y, t, name + "_I"), {})
            held = on.get((x, y, t, reg + "_RI"), {})
            for n, cycs in prods.items():
                if n in inp and n in held and (cycs & inp[n]) and (cycs & held[n]):
                    bypass.append("producer %d at (%d,%d,t%d) %s" % (n, x, y, t, name))
    twotime = []
    for (x, y, t, port), prods in sorted(on.items()):
        for n, cycs in prods.items():
            if len(cycs) > 1:
                twotime.append("producer %d at (%d,%d,t%d) %s cycles %s" % (
                    n, x, y, t, port, sorted(cycs)))
    return bypass, twotime, bare, ""


def main():
    bad = 0
    print("%-34s %-3s %-5s %-6s %-8s %-7s %s" % (
        "solution", "II", "edges", "bypass", "two-time", "dp-step", "first violation"))
    for a in sys.argv[1:]:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            name = os.path.basename(a).replace(".route.solution.json", "").replace(".json", "")
            kdir = os.path.join("out", sol.kernel)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
        bypass, twotime, bare, note = check(sol, kdir)
        if bypass is None:
            print("%-34s %-3d %-5d %s" % (name[:34], sol.ii, len(sol.routing), note))
            bad += 1
            continue
        first = (bypass or twotime or ["-"])[0]
        if bypass or twotime:
            bad += 1
        print("%-34s %-3d %-5d %-6d %-8d %-7d %s" % (
            name[:34], sol.ii, len(sol.routing), len(bypass), len(twotime), len(bare), first[:70]))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
