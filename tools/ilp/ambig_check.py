#!/usr/bin/env python3
"""Can the emitter tell which crossbar input a value came from?

printHyCUBEBinary derives every mux setting from port -> DFG node identity: for
an output port (or an ALU operand) it asks "which of NORTH_XBARI, EAST_XBARI,
WEST_XBARI, SOUTH_XBARI, TREG_RI, FU0.DP0_T holds the same node?" and takes the
first match.  If one producer's value sits on two of those six sources of the
same PE in the same cycle, the choice is ambiguous: the emitter may wire the
output to the other copy, which can be a different loop iteration or a
combinational loop.  The router knows nothing about this.

This tool counts, per solution, the (PE, cycle, producer) triples with more
than one such source.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402

SOURCES = ("NORTH_XBARI", "EAST_XBARI", "WEST_XBARI", "SOUTH_XBARI",
           "TREG_RI", "FU0.DP0_T")


def ambiguous(sol):
    ii = sol.ii
    seen = {}
    for r in sol.routing:
        for st in r["path"]:
            if st[3] in SOURCES:
                seen.setdefault((st[0], st[1], st[2] % ii, r["src"]), {}).setdefault(
                    st[3], set()).add((r["src"], r["dst"]))
    return [(k, v) for k, v in sorted(seen.items()) if len(v) > 1]


def main():
    print("%-30s %-3s %-5s %-9s %s" % ("solution", "II", "edges", "ambiguous", "first case"))
    for a in sys.argv[1:]:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            name = os.path.basename(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
        bad = ambiguous(sol)
        det = "-"
        if bad:
            (x, y, t, prod), by = bad[0]
            det = "producer %d at (%d,%d,t%d): " % (prod, x, y, t) + ", ".join(
                "%s[%s]" % (p.replace("_XBARI", ""), " ".join("%d>%d" % e for e in sorted(es)))
                for p, es in sorted(by.items()))
        print("%-30s %-3d %-5d %-9d %s" % (name[:30], sol.ii, len(sol.routing), len(bad), det[:110]))


if __name__ == "__main__":
    main()
