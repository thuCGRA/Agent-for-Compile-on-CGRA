#!/usr/bin/env python3
"""Router: two more rules the hardware has and the model did not.

xsrc   One producer may sit on at most one of the four crossbar inputs
       (<DIR>_XBARI) of a PE in a given phase.

       The emitter picks the source of every output mux and ALU operand by
       DFG-node identity, trying NORTH, EAST, WEST, SOUTH in that order and
       taking the first match.  If the value of producer p is on two crossbar
       inputs of the same PE in the same cycle, it cannot tell them apart.
       Measured on mac, edge 10>11 (same delay, same end points as native):

         0,1,2:EAST_XBARI -> NORTH_O -> 0,0,2:SOUTH_XBARI -> SOUTH_O
                          -> 0,1,2:NORTH_XBARI -> FU0.DP0.I2

       The emitter wires NORTH_O of (0,1) to NORTH_XBARI (first match), which
       is fed by (0,0), which is fed by that same NORTH_O: a combinational
       loop, the value never arrives, 165/2.  Swapping only this edge into the
       native routing reproduces the two wrong values.  No native mapping has
       one producer on two crossbar inputs of a PE (ambig_check: 0 of 15).

drain  The simulator stops 20 cycles after STOREB loopend lands.  A data STORE
       scheduled later than that never happens: array_add with
       T(store) - T(loopend) = 21 loses C[19] (242/1) and passes as soon as
       the epilogue is 40 cycles.  Native mappings stay within 10 cycles on
       the simple kernels.  MRRG_DRAIN_MAX (default 14) bounds
       T(data store) - T(loopend store).

Both are switched off through MRRG_SE_OFF=xsrc,drain like the other rules.
"""
import io
import sys

F = "tools/ilp/mrrg_router.py"
MARK = "EMIT2:"
ANCHOR = '    if os.environ.get("MRRG_SE_DEBUG"):\n'
BLOCK = '''    # EMIT2: one crossbar input per producer per PE-cycle, and a bounded drain.
    if "xsrc" not in _se_off:
        _xin = {}
        for (_p, _nd), _yv in y.items():
            if _nd[3].endswith("_XBARI"):
                _xin.setdefault((_p, _nd[0], _nd[1], _nd[2]), []).append(_yv)
        _se_stat["xsrc"] = 0
        for _vs in _xin.values():
            if len(_vs) > 1:
                model.Add(sum(_vs) <= 1)
                _se_stat["xsrc"] += 1
    if _bal and "drain" not in _se_off:
        _drain_max = int(os.environ.get("MRRG_DRAIN_MAX", "14"))
        with open(dfg) as _fh:
            _txt2 = _fh.read()
        _bp2 = {}
        _st2 = list(re.finditer(r"<Node\\s+([^>]*)>", _txt2))
        for _i, _m in enumerate(_st2):
            _im = re.search(r'idx="(\\d+)"', _m.group(1))
            if not _im:
                continue
            _end = _st2[_i + 1].start() if _i + 1 < len(_st2) else len(_txt2)
            _bm = re.search(r"<BasePointerName[^>]*>([^<]*)<", _txt2[_m.end():_end])
            _bp2[int(_im.group(1))] = _bm.group(1).strip() if _bm else ""
        _le = [_n for _n in sorted(pins) if _n in nodes_raw
               and "STORE" in nodes_raw[_n].op and _bp2.get(_n) == "loopend"]
        _ds = [_n for _n in sorted(pins) if _n in nodes_raw
               and "STORE" in nodes_raw[_n].op
               and _bp2.get(_n) not in ("loopstart", "loopend")]
        _se_stat["drain"] = 0
        if _le:
            for _d in _ds:
                model.Add((pins[_d][2] + ii * _kv(_d))
                          - (pins[_le[0]][2] + ii * _kv(_le[0])) <= _drain_max)
                _se_stat["drain"] += 1
'''
s = io.open(F, encoding="utf-8").read()
if MARK in s:
    print("already patched")
    sys.exit(0)
if s.count(ANCHOR) != 1:
    sys.exit("anchor not found exactly once (%d)" % s.count(ANCHOR))
io.open(F, "w", encoding="utf-8").write(s.replace(ANCHOR, BLOCK + ANCHOR, 1))
print("patched:", F)
