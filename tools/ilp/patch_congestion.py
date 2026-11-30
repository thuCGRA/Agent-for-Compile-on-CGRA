#!/usr/bin/env python3
"""Add placement-side congestion constraints to `ilp_mapper.py` (idempotent).

The placer's objective is `10*hops + delay`, which is minimised by squeezing
every operator into the two columns next to the memory column -- exactly where
the crossbars are busiest.  This patch adds hard limits that are cheap to
express on the (PE, phase) grid and that stand in for the resources the real
port-level router runs out of:

  ILP_MIN_COLUMNS   at least one node must sit at column >= k
  ILP_MAX_PER_PE    at most k operators may share a PE (all phases together)
  ILP_OUT_EXCL      at most one operator may drive a PE's output in a cycle
                    (two ops whose `(phase + latency) % II` coincide on the same
                    PE would both emit through FU0.DP0_T in that cycle)
  ILP_ARRIVAL_CAP   at most k cross-PE values may arrive at a PE in a cycle

All four default to 0 (off), so every earlier result reproduces unchanged.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "ilp_mapper.py")
MARK = "# CONGESTION:"

src = open(PATH, encoding="utf-8").read()
if MARK in src:
    print("already patched: %s" % PATH)
    sys.exit(0)

anchor = "\n    hop_vars = []\n"
if anchor not in src:
    sys.exit("anchor 'hop_vars = []' not found -- wrong file?")

block = '''
    # CONGESTION: placement-side proxies for the resources the real router runs
    # out of.  Every knob defaults to 0 (off) so earlier results reproduce.
    min_cols = int(os.environ.get("ILP_MIN_COLUMNS", "0"))
    max_per_pe = int(os.environ.get("ILP_MAX_PER_PE", "0"))
    out_excl = int(os.environ.get("ILP_OUT_EXCL", "0"))
    arrival_cap = int(os.environ.get("ILP_ARRIVAL_CAP", "0"))

    if min_cols > 0:
        # Force the placement off the memory column: the objective alone parks
        # everything at x in {0,1} because that is where the hops are cheapest.
        # (CP-SAT has no `%` on IntVar, so the column is a real variable.)
        col_ge = []
        for n in nodes.values():
            col = model.NewIntVar(0, xdim - 1, "col_%d" % n.idx)
            model.AddModuloEquality(col, pe_var[n.idx], xdim)
            b = model.NewBoolVar("colge_%d" % n.idx)
            model.Add(col >= min_cols).OnlyEnforceIf(b)
            model.Add(col <= min_cols - 1).OnlyEnforceIf(b.Not())
            col_ge.append(b)
        model.Add(sum(col_ge) >= 1)

    if max_per_pe > 0:
        for p in pes:
            here = [at[(n.idx, (p, t))] for n in nodes.values() for t in range(ii)]
            model.Add(sum(here) <= max_per_pe)

    if out_excl:
        # OUTPUT_PORT_EXCL: the emitter stores one forwarding code per
        # (PE, cycle, direction), and a resident op's result leaves through
        # FU0.DP0_T exactly at (phase + latency) % II.  Two operators on the
        # same PE whose output cycles coincide would share that port.
        for p in pes:
            for ot in range(ii):
                lits = [at[(n.idx, (p, (ot - op_latency(p, n.op)) % ii))]
                        for n in nodes.values()]
                model.AddAtMostOne(lits)

    if arrival_cap > 0:
        # ARRIVAL_CAP: a cross-PE value enters through one of the four input
        # crossbars, each carrying one value per cycle.  Same-PE edges use the
        # local ALU path and never touch them.
        for p in pes:
            for t in range(ii):
                arr = []
                for n in nodes.values():
                    for e_i, (v, _ni, _npb, _typ) in enumerate(n.outs):
                        if v not in nodes:
                            continue
                        rem = model.NewBoolVar("rem_%d_%d_%d" % (n.idx, v, e_i))
                        model.Add(pe_var[n.idx] != pe_var[v]).OnlyEnforceIf(rem)
                        model.Add(pe_var[n.idx] == pe_var[v]).OnlyEnforceIf(rem.Not())
                        b = model.NewBoolVar(
                            "arr_%d_%d_%d_%d_%d_%d" % (n.idx, v, e_i, p[0], p[1], t))
                        model.AddImplication(b, at[(v, (p, t))])
                        model.AddImplication(b, rem)
                        model.AddBoolOr(
                            [at[(v, (p, t))].Not(), rem.Not(), b])
                        arr.append(b)
                if arr:
                    model.Add(sum(arr) <= arrival_cap)

'''
src = src.replace(anchor, block + "    hop_vars = []\n", 1)
open(PATH, "w", encoding="utf-8", newline="\n").write(src)
print("patched %s (+%d lines)" % (PATH, block.count("\n")))
