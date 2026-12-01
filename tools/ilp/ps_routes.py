#!/usr/bin/env python3
"""Second pass: print the actual reference route of every predicate edge.

`ps_edges.py` said "regs = 0" for every PS edge, which is suspicious: if the
operand key did not match, the path defaults to empty and regs is trivially 0.
So dump the raw steps and the absolute cycle of the first and last step.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from sol import adapt  # noqa: E402
from ilp.ps_edges import parse_dfg, mem_pes, REG_RE  # noqa: E402


def main(kernels):
    for k in kernels:
        kdir = os.path.join(ROOT, "out", k)
        sol, log = adapt.from_baseline(kdir)
        ii = sol.ii
        nodes, order = parse_dfg(os.path.join(kdir, "dfg.xml"))
        place = sol.slots()
        routes = {}
        for r in sol.routing or []:
            routes[(r.get("src"), r.get("dst"))] = r
        print("=" * 100)
        print("%s  II=%d  reference=%s" % (k, ii, os.path.basename(log or "")))
        for u in order:
            for (v, typ, nxt) in nodes[u]["out"]:
                if not typ.upper().startswith("P"):
                    continue
                r = routes.get((u, v))
                path = (r or {}).get("path") or []
                regs = [str(st[-1]) for st in path if REG_RE.search(str(st[-1]))]
                ts = [st[2] for st in path]
                print("  %3d->%-6d %-3s op=%-8s steps=%-2d regs=%-2d t=%s..%s"
                      % (u, v, typ, nodes[v]["op"], len(path),
                         len(regs), ts[0] if ts else "?", ts[-1] if ts else "?"))
                for st in path:
                    print("        %s" % (",".join(str(x) for x in st)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["mac"]))
