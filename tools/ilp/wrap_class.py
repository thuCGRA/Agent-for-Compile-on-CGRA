#!/usr/bin/env python3
"""What is the real timing rule? Measure absolute register delay, not just mod II.

For every edge of the reference solution we print:

    regs = number of register steps in the reference route
    d    = regs % II          (the thing our ILP models as 0 or 1)
    w    = regs // II         (the whole-II periods the value waits)
    nxt  = the DFG's nextiter flag

If the reference satisfies `w == nxt` (and d in {0,1}), then the rule the ILP is
missing is not "predicate timing" but "a value may only cross as many II periods
as the edge is a recurrence": that is a constraint on the *absolute* delay, which
a placement-only model cannot see and only the router can enforce.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from sol import adapt  # noqa: E402
from ilp.ps_edges import parse_dfg, REG_RE  # noqa: E402


def main(kernels):
    for k in kernels:
        kdir = os.path.join(ROOT, "out", k)
        sol, log = adapt.from_baseline(kdir)
        ii = sol.ii
        nodes, order = parse_dfg(os.path.join(kdir, "dfg.xml"))
        routes = {(r["src"], r["dst"]): (r.get("path") or []) for r in (sol.routing or [])}
        hist = {}
        missing = 0
        rows = []
        for u in order:
            for (v, typ, nxt) in nodes[u]["out"]:
                path = routes.get((u, v))
                if not path:
                    missing += 1
                    continue
                regs = sum(1 for st in path if REG_RE.search(str(st[-1])))
                d = regs % ii
                w = regs // ii
                kind = "PS" if typ.upper().startswith("P") else "data"
                hist.setdefault((kind, nxt), {}).setdefault((d, w), 0)
                hist[(kind, nxt)][(d, w)] += 1
                rows.append((kind, nxt, d, w, u, v, nodes[v]["op"], regs))
        print("--- %s  II=%d  (%d edges without a route)" % (k, ii, missing))
        for key in sorted(hist):
            tot = sum(hist[key].values())
            cells = " ".join("d=%d,w=%d:%d" % (d, w, c)
                             for (d, w), c in sorted(hist[key].items()))
            print("    %-4s nextiter=%d  total=%-3d %s" % (key[0], key[1], tot, cells))
        # anything that breaks the candidate rule w == nxt ?
        bad = [r for r in rows if r[3] != r[1]]
        print("    edges with w != nextiter: %d %s"
              % (len(bad), ["%s %d>%d %s regs=%d w=%d nxt=%d"
                            % (b[0], b[4], b[5], b[6], b[7], b[3], b[1]) for b in bad[:6]]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["array_add", "mac"]))
