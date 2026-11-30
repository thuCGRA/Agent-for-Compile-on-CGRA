#!/usr/bin/env python3
"""Give the placement objective a congestion term (idempotent).

Two independent, dimensionless knobs, both scaled to integers so CP-SAT keeps
an integer objective:

  ILP_CONG_WEIGHT   w_col * sum_c (operators in column c)^2
                    sum of squares is minimised by a balanced column load, so a
                    positive weight stops the solver from cramming everything
                    into the two columns next to the memory banks.

  ILP_ARR_WEIGHT    w_arr * sum_{PE,cycle} max(0, arrivals(PE,cycle) - budget)
                    arrivals = cross-PE values entering that PE in that cycle;
                    each of the four input crossbars carries one value per
                    cycle, so piling arrivals onto one PE-cycle is what starves
                    the router.  Budget: ILP_ARR_BUDGET (default 2).

Both default to 0, i.e. the historical objective sum(10*hops + delay) is
reproduced byte for byte.  ILP_CONG_DEBUG=1 prints the model summary and the
solver's objective value, so it is possible to tell "the term is absent" apart
from "the term is present but the search never improves on it".
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "ilp_mapper.py")
MARK = "    # CONG_COST:"

BLOCK = '''    # CONG_COST: soft congestion terms.  The objective used to be sum(hops)
    # only, which drives every operator into the columns next to the memory
    # banks; the router then cannot find collision-free paths at the physical
    # port capacity.  These two penalties make the placement pay for crowding
    # instead of forbidding it with a blunt switch.
    _cong_w = int(round(float(os.environ.get("ILP_CONG_WEIGHT", "0")) * 10))
    _arr_w = int(round(float(os.environ.get("ILP_ARR_WEIGHT", "0")) * 10))
    _arr_budget = int(os.environ.get("ILP_ARR_BUDGET", "2"))
    _cong_cols = []
    if _cong_w > 0:
        for _c in range(xdim):
            _here = [at[(n.idx, (p, t))] for n in nodes.values()
                     for p in pes if p[0] == _c for t in range(ii)]
            if not _here:
                continue
            _cl = model.NewIntVar(0, len(nodes), "cl_%d" % _c)
            model.Add(_cl == sum(_here))
            _sq = model.NewIntVar(0, len(nodes) * len(nodes), "clsq_%d" % _c)
            model.AddMultiplicationEquality(_sq, [_cl, _cl])
            terms.append(_cong_w * _sq)
            _cong_cols.append((_c, _cl))
    if _arr_w > 0:
        for _p in pes:
            for _t in range(ii):
                _arr = []
                for _n in nodes.values():
                    for _ei, (_v, _ni, _npb, _typ) in enumerate(_n.outs):
                        if _v not in nodes:
                            continue
                        _rem = model.NewBoolVar(
                            "arem_%d_%d_%d_%d_%d_%d"
                            % (_n.idx, _v, _ei, _p[0], _p[1], _t))
                        model.Add(pe_var[_n.idx] != pe_var[_v]).OnlyEnforceIf(_rem)
                        model.Add(pe_var[_n.idx] == pe_var[_v]).OnlyEnforceIf(_rem.Not())
                        _b = model.NewBoolVar(
                            "acnt_%d_%d_%d_%d_%d_%d"
                            % (_n.idx, _v, _ei, _p[0], _p[1], _t))
                        model.AddImplication(_b, at[(_v, (_p, _t))])
                        model.AddImplication(_b, _rem)
                        model.AddBoolOr([at[(_v, (_p, _t))].Not(), _rem.Not(), _b])
                        _arr.append(_b)
                if not _arr:
                    continue
                _over = model.NewIntVar(0, len(_arr), "aov_%d_%d_%d_%d" % (_p[0], _p[1], _t, len(_arr)))
                model.Add(_over >= sum(_arr) - _arr_budget)
                terms.append(_arr_w * _over)
    if os.environ.get("ILP_CONG_DEBUG"):
        print("CONGDBG xdim=%d pes=%d terms=%d cong_w=%d arr_w=%d objective=%s"
              % (xdim, len(pes), len(terms), _cong_w, _arr_w, objective), flush=True)
'''

DBG = '''    # CONG_COST: report whether the penalties actually bind.
    if os.environ.get("ILP_CONG_DEBUG"):
        try:
            _ov = solver.ObjectiveValue() if status in (
                cp_model.OPTIMAL, cp_model.FEASIBLE) else float("nan")
            _loads = [(c, solver.Value(v)) for c, v in _cong_cols]
            print("CONGDBG solved status=%s objective=%s col_loads=%s"
                  % (status, _ov, _loads), flush=True)
        except Exception as _e:  # pragma: no cover - diagnostics only
            print("CONGDBG could not report: %r" % (_e,), flush=True)
'''


def main():
    src = open(P).read()
    if MARK in src:
        print("already patched: %s" % P)
        return 0
    old = "    terms = [10 * h for h in hop_vars] + [d for d in delay_vars]\n"
    if src.count(old) != 1:
        print("anchor not unique/found (%d)" % src.count(old), file=sys.stderr)
        return 1
    src = src.replace(old, old + BLOCK, 1)
    anchor2 = "    status = solver.Solve(model)\n"
    if src.count(anchor2) != 1:
        print("second anchor not unique/found (%d)" % src.count(anchor2), file=sys.stderr)
        return 1
    src = src.replace(anchor2, anchor2 + DBG, 1)
    open(P, "w").write(src)
    print("patched %s (+%d lines)" % (P, BLOCK.count("\n") + DBG.count("\n")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
