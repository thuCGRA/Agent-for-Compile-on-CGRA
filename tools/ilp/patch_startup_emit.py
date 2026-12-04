#!/usr/bin/env python3
"""Router: the rules a routing must obey to be *emitted* and *started* correctly.

A balanced routing (patch_balance) is a steady-state statement.  Two more things
decide whether the bitstream computes the right values, and neither was in the
model.  Every native mapping obeys all of them (15 kernels, checked by
tools/ilp/emit_rules.py and tools/ilp/startup_check.py).

Start-up (the array starts cold, every source fires in the very first period)

  src     all source nodes (constants, LOADB loopstart) share one k.
          Otherwise a consumer is scheduled against "iteration -1" of a source
          that really fired in period 0: its first firing slips a whole
          iteration, or two iterations meet on one operand.
  gate    T(STOREB loopstart) - T(LOADB loopstart) in [1, II-1].
          LOADB loopstart reads 1 until that store lands; a gate >= II lets the
          loop be entered twice and SELECT sees both operands valid
          (CGRATile.cpp: assert(!(I1isvalid && I2isvalid))).

Emission (printHyCUBEBinary infers every mux from "which DFG node is on this
port"; a port remembers one node)

  tree    per producer, every MRRG node has at most one used input arc: the
          routes of one value form a tree (CGRA-ME's MuxExclusivity).
  bypass  a producer may not go <DIR>_I -> <DIR>_XBARI directly at phase t
          while it also sits on that direction's register read side.
          The emitter asserts on this (PathFinderMapper.cpp:4709..4745).
  hold    a producer held in a direction register at phase t may not also be
          on that direction's input at t: the emitter would set write-enable.
  thold   same for TREG against the producer's own FU output.

MRRG_SE_OFF="tree,hold" switches individual rules off (default: all on).
MRRG_SE_DEBUG=1 prints how many constraints each rule produced.
"""
import io
import re
import sys

F = "tools/ilp/mrrg_router.py"
MARK = "STARTUP_EMIT:"
ANCHOR = '    bypass_cost = int(os.environ.get("MRRG_BYPASS_COST", "1000"))'

BLOCK = '''    # STARTUP_EMIT: start-up alignment and the emitter's inference rules.
    _se_off = set(x for x in os.environ.get("MRRG_SE_OFF", "").split(",") if x)
    _se_stat = {"src": 0, "gate": 0, "tree": 0, "bypass": 0, "hold": 0, "thold": 0}
    if _bal and "src" not in _se_off:
        _has_in = set(_sp["dst"] for _sp in _all_specs)
        _srcs = sorted(set(_sp["src"] for _sp in _all_specs) - _has_in)
        for _s in _srcs[1:]:
            model.Add(_kv(_s) == _kv(_srcs[0]))
            _se_stat["src"] += 1
    if _bal and "gate" not in _se_off:
        with open(dfg) as _fh:
            _txt = _fh.read()
        _bp = {}
        _starts = list(re.finditer(r"<Node\\s+([^>]*)>", _txt))
        for _i, _m in enumerate(_starts):
            _im = re.search(r'idx="(\\d+)"', _m.group(1))
            if not _im:
                continue
            _end = _starts[_i + 1].start() if _i + 1 < len(_starts) else len(_txt)
            _bm = re.search(r"<BasePointerName[^>]*>([^<]*)<", _txt[_m.end():_end])
            _bp[int(_im.group(1))] = _bm.group(1).strip() if _bm else ""
        _ls_load = [_n for _n in sorted(pins) if _n in nodes_raw
                    and "LOAD" in nodes_raw[_n].op and _bp.get(_n) == "loopstart"]
        _ls_store = [_n for _n in sorted(pins) if _n in nodes_raw
                     and "STORE" in nodes_raw[_n].op and _bp.get(_n) == "loopstart"]
        if _ls_load and _ls_store:
            _l, _s = _ls_load[0], _ls_store[0]
            _gate = (pins[_s][2] + ii * _kv(_s)) - (pins[_l][2] + ii * _kv(_l))
            model.Add(_gate >= 1)
            model.Add(_gate <= ii - 1)
            _se_stat["gate"] += 1
    _dirs = {"NORTH": "NR", "EAST": "ER", "WEST": "WR", "SOUTH": "SR"}
    if "tree" not in _se_off:
        _by_prod = {}
        for _ei, _sp in enumerate(specs):
            _by_prod.setdefault(_sp["src"], []).append(_ei)
        for _p, _eis in sorted(_by_prod.items()):
            _arc_users = {}
            for _ei in _eis:
                for _a, _var in flow[_ei].items():
                    _arc_users.setdefault(_a, []).append(_var)
            _into = {}
            for _a in _arc_users:
                _into.setdefault(_a[1], []).append(_a)
            for _v, _arcs_in in _into.items():
                if len(_arcs_in) < 2:
                    continue
                _zs = []
                for _a in _arcs_in:
                    _us = _arc_users[_a]
                    if len(_us) == 1:
                        _zs.append(_us[0])
                    else:
                        _z = model.NewBoolVar("")
                        for _u in _us:
                            model.Add(_z >= _u)
                        _zs.append(_z)
                model.Add(sum(_zs) <= 1)
                _se_stat["tree"] += 1
    for _ei, _sp in enumerate(specs):
        _p = _sp["src"]
        for _a, _var in flow[_ei].items():
            (_ux, _uy, _ut, _up), (_vx, _vy, _vt, _vp) = _a
            if (_ux, _uy) != (_vx, _vy) or _ut != _vt:
                continue
            for _d, _r in _dirs.items():
                if "bypass" not in _se_off and _up == _d + "_I" and _vp == _d + "_XBARI":
                    _o = y.get((_p, (_ux, _uy, _ut, _r + "_RI")))
                    if _o is not None:
                        model.Add(_var + _o <= 1)
                        _se_stat["bypass"] += 1
                elif "hold" not in _se_off and _up == _r + "_RI" and _vp == _r + "_RO":
                    _o = y.get((_p, (_ux, _uy, _ut, _d + "_I")))
                    if _o is not None:
                        model.Add(_var + _o <= 1)
                        _se_stat["hold"] += 1
            if "thold" not in _se_off and _up == "TREG_RI" and _vp == "TREG_RO":
                _o = y.get((_p, (_ux, _uy, _ut, src_name)))
                if _o is not None:
                    model.Add(_var + _o <= 1)
                    _se_stat["thold"] += 1
    if os.environ.get("MRRG_SE_DEBUG"):
        print("SEDBG " + " ".join("%s=%d" % _kvp for _kvp in sorted(_se_stat.items())))
'''

s = io.open(F, encoding="utf-8").read()
if MARK in s:
    print("already patched")
    sys.exit(0)
if ANCHOR not in s:
    sys.exit("anchor not found")
# drop the earlier MIX block: it named registers NORTH_RO/NORTH_RI, which do not
# exist (they are NR/ER/WR/SR), so it never produced a single constraint.
m = re.search(r"    # MIX: .*?(?=" + re.escape(ANCHOR) + ")", s, re.S)
if m:
    s = s[:m.start()] + s[m.end():]
    print("removed the empty MIX block")
s = s.replace(ANCHOR, BLOCK + ANCHOR, 1)
io.open(F, "w", encoding="utf-8").write(s)
print("patched:", F)
