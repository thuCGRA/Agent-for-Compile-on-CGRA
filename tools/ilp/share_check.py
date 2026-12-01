#!/usr/bin/env python3
"""Does one wire ever carry two different iterations of the same producer?

Routing is multicast: several edges of one producer may share a port.  That is
only physical if they reach the port after the SAME number of register steps,
because then it is literally the same value.  If edge A reaches (x, y, phase,
port) after d registers and edge B after d + II, the phase is equal but the two
flows are consecutive loop iterations of the producer -- two different values on
one wire in one cycle.  The router's capacity rule counts producers, not
(producer, delay), so it cannot see this.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402


def conflicts(sol):
    ii = sol.ii
    seen = {}       # (producer, x, y, phase, port) -> {delay: edge}
    for r in sol.routing:
        p, d = r["path"], 0
        for k, st in enumerate(p):
            if k and (st[2] - p[k - 1][2]) % ii == 1:
                d += 1
            key = (r["src"], st[0], st[1], st[2] % ii, st[3])
            seen.setdefault(key, {}).setdefault(d, (r["src"], r["dst"]))
    return [(k, v) for k, v in sorted(seen.items()) if len(v) > 1]


def main():
    print("%-30s %-3s %-5s %-9s %s" % ("solution", "II", "edges", "conflicts", "first conflict"))
    rc = 0
    for a in sys.argv[1:]:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            name = os.path.basename(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
        bad = conflicts(sol)
        det = "-"
        if bad:
            rc = 1
            (prod, x, y, t, port), by = bad[0]
            det = "(%d,%d,t%d) %s: " % (x, y, t, port) + ", ".join(
                "%d>%d after %d reg" % (e[0], e[1], d) for d, e in sorted(by.items()))
        print("%-30s %-3d %-5d %-9d %s" % (name[:30], sol.ii, len(sol.routing), len(bad), det))
    return rc


if __name__ == "__main__":
    sys.exit(main())
