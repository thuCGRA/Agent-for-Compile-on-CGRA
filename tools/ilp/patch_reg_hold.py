#!/usr/bin/env python3
"""Router: drop REG_HOLD.  It rejected the mapper's own routings.

REG_HOLD said "a net cannot keep one physical register for a whole II" and
capped the register steps a net spends in one register at II-1.  Measured on
the native mappings, the longest stay of one net in one register is

  array_add 3   sum 3   trmm 3          (II = 4)
  fir 4   conv2 4   mac 4   array_cond 4   gemm_w1 4

so five of the eight simple kernels hold a value for exactly II steps (written
at phase t, read again at phase t one period later).  With REG_HOLD on, pinning
those native routings into the model is INFEASIBLE; with BALANCE off (which
also switches REG_HOLD off) it is OPTIMAL.  The self-check that should have
caught this was only ever run on array_add.

What REG_HOLD was for -- a register cycle detached from the path -- is ruled
out by CIRCUIT (simple path).  What actually limits a hold is the emitter:
a value held at phase t must not be rewritten at phase t (rules hold / thold in
patch_startup_emit.py).  A register has exactly II step arcs, so "<= II" would
be vacuous; the cap is simply removed.  MRRG_REG_HOLD=1 restores the old cap.
"""
import io
import sys

F = "tools/ilp/mrrg_router.py"
MARK = "REG_HOLD_OFF:"
OLD = """            for _vs in _per_reg.values():
                if len(_vs) >= ii:
                    model.Add(sum(_vs) <= ii - 1)
"""
NEW = """            # REG_HOLD_OFF: native routings do hold a value for a whole II
            # (5 of 8 simple kernels); the cap is opt-in for experiments only.
            if os.environ.get("MRRG_REG_HOLD", "0") == "1":
                for _vs in _per_reg.values():
                    if len(_vs) >= ii:
                        model.Add(sum(_vs) <= ii - 1)
"""
s = io.open(F, encoding="utf-8").read()
if MARK in s:
    print("already patched")
    sys.exit(0)
if OLD not in s:
    sys.exit("anchor not found")
io.open(F, "w", encoding="utf-8").write(s.replace(OLD, NEW, 1))
print("patched:", F)
