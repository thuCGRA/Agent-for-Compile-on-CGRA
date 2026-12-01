#!/usr/bin/env python3
"""Placer: the two start-up rules the router already enforces.

PLACE_BALANCE gives every node an absolute time T(n) = phase(n) + II*k(n), but
leaves two things open that the hardware fixes:

  src   a node without data inputs (a constant, LOADB loopstart) fires in the
        very first period.  All such nodes must share one k, otherwise a
        consumer waits for "iteration -1" of one of them and the first
        iteration is lost or the loop is entered twice.
  gate  STOREB loopstart of iteration i must land before LOADB loopstart reads
        again, and after it read: 1 <= T(store) - T(load) <= II-1.

Measured on the 15 native mappings: every source has k = 0 and the gate is 2
(3 on gemm_w1); the two natives that hit the SELECT assertion in simulation are
exactly the two whose gate is >= II.  A placement that violates either rule
cannot be repaired by any router, so the placer has to know them too.

ILP_STARTUP=0 switches the block off.
"""
import io
import sys

F = "tools/ilp/ilp_mapper.py"
MARK = "PLACE_STARTUP:"
ANCHOR = "    # Wire pressure first (hops), then route cycles"
BLOCK = '''    # PLACE_STARTUP: sources fire in the first period; the loop gate closes
    # within one II.  See tools/ilp/patch_place_startup.py.
    if _bal and __import__("os").environ.get("ILP_STARTUP", "1") != "0":
        _has_in = set()
        for _n in nodes.values():
            for (_v, _ni, _npb, _ty) in _n.outs:
                if _v in nodes and _ty != "PS":
                    _has_in.add(_v)
        _srcs = sorted(_i for _i in nodes if _i not in _has_in)
        for _s in _srcs:
            model.Add(k_var[_s] == 0)
        _ld = [_i for _i in sorted(nodes) if (nodes[_i].bp or "") == "loopstart"
               and "LOAD" in nodes[_i].op]
        _st = [_i for _i in sorted(nodes) if (nodes[_i].bp or "") == "loopstart"
               and "STORE" in nodes[_i].op]
        if _ld and _st:
            _gate = (ph_var[_st[0]] + ii * k_var[_st[0]]) - (ph_var[_ld[0]] + ii * k_var[_ld[0]])
            model.Add(_gate >= 1)
            model.Add(_gate <= ii - 1)

'''
s = io.open(F, encoding="utf-8").read()
if MARK in s:
    print("already patched")
    sys.exit(0)
if ANCHOR not in s:
    sys.exit("anchor not found")
io.open(F, "w", encoding="utf-8").write(s.replace(ANCHOR, BLOCK + ANCHOR, 1))
print("patched:", F)
