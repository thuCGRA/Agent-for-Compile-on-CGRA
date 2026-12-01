#!/usr/bin/env python3
"""Bound the number of PE-to-PE hops a value makes inside one clock cycle.

HyCUBE forwards combinationally through crossbars, so a route may cross several
PEs without a register.  The mapper bounds that chain (PathFinderMapper.cpp:240,
`curr_hops_to_port[currPort] > cgra->max_hops`, default 4; an inter-PE arc at
the same latency adds one, a latency change resets to zero, lines 447-456).
The MRRG router had no such bound: any zero-cost chain was free.

Measured (tools/ilp/hop_check.py): all 15 native mappings have at most 4 hops
per cycle; balanced router outputs that still produced 20 wrong values had 6-9.

Each node an edge may visit gets h = hops made in the current cycle.  Along a
used arc: +1 if it changes PE without a register, 0 after a register, unchanged
otherwise.  The domain [0, max_hops] is the bound.  A combinational loop that
changes PE would need h > h, so it cannot carry flow either.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

A = "        # LAP: forbid detached register cycles (see tools/ilp/patch_lap.py).\n"
I = '''        # HOPS: at most MRRG_MAX_HOPS PE-to-PE hops inside one clock cycle
        # (see tools/ilp/patch_hops.py; the mapper's own bound is 4).
        _mh = int(os.environ.get("MRRG_MAX_HOPS", "4"))
        if _mh > 0:
            _h = {}
            for (u, v) in edge_arcs[ei]:
                for _nd in (u, v):
                    if _nd not in _h:
                        _h[_nd] = model.NewIntVar(0, _mh, "h_%d_%d" % (ei, len(_h)))
                _f = flow[ei][(u, v)]
                if edge_arcs[ei][(u, v)]:
                    model.Add(_h[v] == 0).OnlyEnforceIf(_f)
                elif (u[0], u[1]) != (v[0], v[1]):
                    model.Add(_h[v] == _h[u] + 1).OnlyEnforceIf(_f)
                else:
                    model.Add(_h[v] == _h[u]).OnlyEnforceIf(_f)
            if src_node in _h:
                model.Add(_h[src_node] == 0)
''' + A


def main():
    src = io.open(P, encoding="utf-8").read()
    if "# HOPS: at most MRRG_MAX_HOPS" in src:
        print("already patched")
        return 0
    if src.count(A) != 1:
        print("anchor not unique (%d)" % src.count(A))
        return 1
    io.open(P, "w", encoding="utf-8").write(src.replace(A, I, 1))
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
