#!/usr/bin/env python3
r"""Start-up rule, corrected: the simulator's first period starts at phase II-1.

A node placed at phase t executes at PC = (t+2) mod II (1..II) and the run
starts at PC = 1, so first executions come in the order t = II-1, 0, 1, ...:
a source at phase II-1 fires one whole period earlier than T = t + II*k says.
Measured on conv2 (CP-SAT placement, LOADB loopstart at t3):

    kII=1  LOADB loopstart -> 1          (phase 3 fires first)
    kII=3  STOREB loopstart: P=1, I1=INV (its constant, phase 2, fires at kII=4)
    kII=5  LOADB loopstart -> 1 again    <- the loop is entered twice
    kII=7  STOREB loopstart writes 0
    kII=9  SELECT gets I1 (second entry) and I2 (back edge) -> assertion

With e(s) = -k(s) - [t(s) == II-1] the first iteration source s fires in, the
loop gate closes on time only if no source starts later than LOADB loopstart:

    k(s) + [t(s) == II-1]  >=  k(L) + [t(L) == II-1]      for every source s

A source that starts earlier is harmless (it has no inputs, so it repeats the
same value).  The previous rule "all sources share one k" is wrong in both
directions: it rejected fir's passing routing (a constant three periods
early) and accepted the three placements above.

Every recorded routing agrees with the corrected rule (tools/ilp/
realtime_check.py), except trmm, whose 5 compared values pass regardless.

Router: MRRG_SE_OFF=src switches it off.  Placer: ILP_STARTUP=0.
"""
import io
import sys

R = "tools/ilp/mrrg_router.py"
P = "tools/ilp/ilp_mapper.py"
MARK = "START_PHASE:"

R_OLD = '''        _has_in = set(_sp["dst"] for _sp in _all_specs)
        _srcs = sorted(set(_sp["src"] for _sp in _all_specs) - _has_in)
        for _s in _srcs[1:]:
            model.Add(_kv(_s) == _kv(_srcs[0]))
            _se_stat["src"] += 1
'''
R_NEW = r'''        # START_PHASE: no source may start later than LOADB loopstart; phase
        # II-1 fires one period early.  See tools/ilp/patch_start_phase.py.
        _has_in = set(_sp["dst"] for _sp in _all_specs)
        _srcs = sorted(set(_sp["src"] for _sp in _all_specs) - _has_in)
        with open(dfg) as _fh:
            _txt0 = _fh.read()
        _bp0 = {}
        _st0 = list(re.finditer(r"<Node\s+([^>]*)>", _txt0))
        for _i, _m in enumerate(_st0):
            _im = re.search(r'idx="(\d+)"', _m.group(1))
            if not _im:
                continue
            _end = _st0[_i + 1].start() if _i + 1 < len(_st0) else len(_txt0)
            _bm = re.search(r"<BasePointerName[^>]*>([^<]*)<", _txt0[_m.end():_end])
            _bp0[int(_im.group(1))] = _bm.group(1).strip() if _bm else ""
        _l0 = [_n for _n in _srcs if _n in nodes_raw and "LOAD" in nodes_raw[_n].op
               and _bp0.get(_n) == "loopstart"]

        def _early(_n):
            return 1 if pins[_n][2] == ii - 1 else 0
        if _l0:
            for _s in _srcs:
                if _s != _l0[0]:
                    model.Add(_kv(_s) + _early(_s) >= _kv(_l0[0]) + _early(_l0[0]))
                    _se_stat["src"] += 1
        else:
            for _s in _srcs[1:]:
                model.Add(_kv(_s) == _kv(_srcs[0]))
                _se_stat["src"] += 1
'''

P_OLD = '''        for _s in _srcs:
            model.Add(k_var[_s] == 0)
'''
P_NEW = '''        # START_PHASE: no source may start later than LOADB loopstart; phase
        # II-1 fires one period early.  See tools/ilp/patch_start_phase.py.
        _ld0 = [_i for _i in _srcs if (nodes[_i].bp or "") == "loopstart"
                and "LOAD" in nodes[_i].op]
        if _ld0:
            _early = {}
            for _s in _srcs:
                _b = model.NewBoolVar("early_%d" % _s)
                model.Add(ph_var[_s] == ii - 1).OnlyEnforceIf(_b)
                model.Add(ph_var[_s] != ii - 1).OnlyEnforceIf(_b.Not())
                _early[_s] = _b
            model.Add(k_var[_ld0[0]] == 1)
            for _s in _srcs:
                if _s != _ld0[0]:
                    model.Add(k_var[_s] + _early[_s] >= 1 + _early[_ld0[0]])
        else:
            for _s in _srcs:
                model.Add(k_var[_s] == 0)
'''

for path, old, new in ((R, R_OLD, R_NEW), (P, P_OLD, P_NEW)):
    s = io.open(path, encoding="utf-8").read()
    if MARK in s:
        print("already patched:", path)
        continue
    if s.count(old) != 1:
        sys.exit("%s: anchor found %d time(s)" % (path, s.count(old)))
    io.open(path, "w", encoding="utf-8").write(s.replace(old, new, 1))
    print("patched:", path)
