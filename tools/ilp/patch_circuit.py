#!/usr/bin/env python3
"""Stronger formulation for mrrg_router: one simple path per edge (AddCircuit).

Balance + lap counter + hop bound make the model correct (the native routing is
a solution, MRRG_PIN_SOL) but CP-SAT cannot find any solution for more than ~8
free edges: the lap and hop counters are integer chains behind OnlyEnforceIf,
which propagate almost nothing.

CP-SAT's circuit constraint is the native way to say "these arc literals form
one path": every node is either on the source -> sink path or skipped (a
self-loop), and the path is closed by a fixed sink -> source arc.  Subtours --
the detached register cycles -- are excluded by propagation, so the lap counter
becomes redundant (MRRG_LAP now defaults to 0).

Also adds a linear cut for the hop bound: a path with r register steps has at
most r + 1 combinational segments, so it makes at most max_hops * (r + 1)
PE-to-PE hops in total.  The exact per-cycle bound stays.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

A1 = "        # HOPS: at most MRRG_MAX_HOPS PE-to-PE hops inside one clock cycle\n"
I1 = '''        # CIRCUIT: the used arcs of an edge form one simple source -> sink path
        # (see tools/ilp/patch_circuit.py).
        if os.environ.get("MRRG_CIRCUIT", "1") != "0":
            _snk = (dx, dy, dt, meta["sinks"][sp["operand"]])
            _ids, _carcs = {}, []
            for (u, v) in edge_arcs[ei]:
                for _nd in (u, v):
                    if _nd not in _ids:
                        _ids[_nd] = len(_ids)
                _carcs.append((_ids[u], _ids[v], flow[ei][(u, v)]))
            if src_node in _ids and _snk in _ids:
                for _nd, _i in _ids.items():
                    if _nd != src_node and _nd != _snk:
                        _carcs.append((_i, _i, model.NewBoolVar(
                            "skip_%d_%d" % (ei, _i))))
                _carcs.append((_ids[_snk], _ids[src_node], True))
                model.AddCircuit(_carcs)
''' + A1

A2 = "            if src_node in _h:\n                model.Add(_h[src_node] == 0)\n"
I2 = A2 + '''            # HOPS_CUT: r register steps split a path into r + 1 segments.
            _inter = [flow[ei][(u, v)] for (u, v) in edge_arcs[ei]
                      if not edge_arcs[ei][(u, v)] and (u[0], u[1]) != (v[0], v[1])]
            _rg = [flow[ei][(u, v)] for (u, v) in edge_arcs[ei]
                   if edge_arcs[ei][(u, v)]]
            if _inter:
                model.Add(sum(_inter) <= _mh * (sum(_rg) + 1))
'''

A3 = 'if _bal and os.environ.get("MRRG_LAP", "1") != "0":'
I3 = 'if _bal and os.environ.get("MRRG_LAP", "0") != "0":'


def main():
    src = io.open(P, encoding="utf-8").read()
    if "# CIRCUIT: the used arcs of an edge" in src:
        print("already patched")
        return 0
    for anchor, insert in ((A1, I1), (A2, I2), (A3, I3)):
        if src.count(anchor) != 1:
            print("anchor not unique (%d): %s" % (src.count(anchor), anchor.strip()[:50]))
            return 1
        src = src.replace(anchor, insert, 1)
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
