#!/usr/bin/env python3
"""Add a lap counter to mrrg_router so register budget cannot be paid off-path.

The MRRG is a modulo graph: following registers for II cycles returns to the
same node.  Flow conservation therefore admits a *detached cycle* -- a loop of
register arcs that is not connected to the source -> sink path but still counts
towards `sum(regs) == budget`.  PATH_CHECK detects this after the fact (status
INVALID); this patch forbids it in the model.

Every node an edge may visit gets a small integer q = "how many times has this
value crossed the II boundary since it left its producer".  Along a used arc q
is unchanged, except on the register arc that leaves phase offset II-1, where it
grows by one.  Going round any cycle that contains a register arc would need
q > q, so such a cycle cannot carry flow.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

A = "        _reg_vars[ei] = regs_here\n"
I = '''        # LAP: forbid detached register cycles (see tools/ilp/patch_lap.py).
        if _bal and os.environ.get("MRRG_LAP", "1") != "0":
            _q = {}
            for (u, v) in edge_arcs[ei]:
                for _nd in (u, v):
                    if _nd not in _q:
                        _q[_nd] = model.NewIntVar(0, max_wrap + 2,
                                                  "q_%d_%d" % (ei, len(_q)))
                _inc = 1 if (edge_arcs[ei][(u, v)]
                             and (u[2] - st) % ii == ii - 1) else 0
                model.Add(_q[v] == _q[u] + _inc).OnlyEnforceIf(flow[ei][(u, v)])
            if src_node in _q:
                model.Add(_q[src_node] == 0)
''' + A


def main():
    src = io.open(P, encoding="utf-8").read()
    if "# LAP: forbid detached register cycles" in src:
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
