#!/usr/bin/env python3
"""Make the PE output-port reservation soft, and fix EXPLAIN to walk the MRRG.

Measured with MRRG_EXPLAIN_SOL on the native array_add routing: of the 23 edges
the model rejected, 9 were rejected because a value transits a PE's <DIR>_O at
a cycle where that PE has a resident op.  The mapper itself does this and the
network still simulates correctly, so reserving all four directions hard is too
strong -- the resident op only *may* drive one of them.  Keep the hard form as
an option (MRRG_OUT_RESERVE=hard) and make the default a penalty.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

A1 = '''    for ei, sp in enumerate(specs):
        for (u, v) in list(edge_arcs[ei]):
            if edge_arcs[ei][(u, v)]:
                continue
            _o = _owner_out.get(v)
            if _o is not None and _o != sp["src"]:
                del edge_arcs[ei][(u, v)]
'''
I1 = '''    # MRRG_OUT_RESERVE: hard deletes a transit arc (the old behaviour), soft
    # penalises it, off ignores the reservation entirely.  Measured on the
    # native array_add routing, hard reservation rejects 9 of 23 edges that the
    # mapper routes and the network simulates correctly, so soft is the default.
    _out_mode = os.environ.get("MRRG_OUT_RESERVE", "soft")
    _out_pen_keys = []
    for ei, sp in enumerate(specs):
        for (u, v) in list(edge_arcs[ei]):
            if edge_arcs[ei][(u, v)]:
                continue
            _o = _owner_out.get(v)
            if _o is not None and _o != sp["src"]:
                if _out_mode == "hard":
                    del edge_arcs[ei][(u, v)]
                elif _out_mode == "soft":
                    _out_pen_keys.append((ei, (u, v)))
'''

A2 = '''    bypass_cost = int(os.environ.get("MRRG_BYPASS_COST", "1000"))
'''
I2 = '''    _out_cost = int(os.environ.get("MRRG_OUT_COST", "1000"))
    out_pen = [flow[ei][(u, v)] for (ei, (u, v)) in _out_pen_keys
               if (u, v) in flow[ei]]
    _out_term = _out_cost * sum(out_pen) if out_pen else 0
''' + A2

A3 = '''                   + xbar_cost * sum(xbar_pen) + sum(all_f))
'''
I3 = '''                   + xbar_cost * sum(xbar_pen) + _out_term + sum(all_f))
'''

# EXPLAIN must walk the MRRG between consecutive route steps.
A4 = '''        regs = 0
        for a, b in zip(nodes, nodes[1:]):
'''
I4 = '''        regs = 0
        _fix = []
        for a, b in zip(nodes, nodes[1:]):
            if (a, b) in all_arcs or a == b:
                _fix.append(a)
                continue
            # the route names FU ports (`FU0.DP0_I1`) but may print the datapath
            # port (`FU0.DP0.I1`); the MRRG always holds the FU-level name.
            _mid = (a[0], a[1], a[2], a[3].replace(".DP0.", ".DP0_"))
            _farb = (b[0], b[1], b[2], b[3].replace(".DP0.", ".DP0_"))
            if (_mid, _farb) in all_arcs:
                _fix.append(_mid)
            else:
                _fix.append(a)
        _fix.append(nodes[-1])
        nodes = _fix
        for a, b in zip(nodes, nodes[1:]):
'''


def main():
    src = io.open(P, encoding="utf-8").read()
    if "_out_pen_keys" in src:
        print("already patched")
        return 0
    for anchor, insert in ((A1, I1), (A2, I2), (A3, I3), (A4, I4)):
        if src.count(anchor) != 1:
            print("anchor not unique (%d): %s" % (src.count(anchor), anchor.strip()[:50]))
            return 1
        src = src.replace(anchor, insert, 1)
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
