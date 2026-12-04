#!/usr/bin/env python3
"""Add a wrap policy to the MRRG router: how many whole II periods may a value wait?

Measured facts (docs/14 §11): the reference uses w = regs // II in {0,1} for both
recurrence and non-recurrence edges, and d = regs % II can reach 3 on the odd
edge -- so neither "w == nextiter" nor "d in {0,1}" is a rule we can copy.  But
two policies are cheap to test and one of them may be the missing constraint:

    MRRG_WRAP_POLICY=free   (default) any w in [0, max_wrap]
    MRRG_WRAP_POLICY=zero             w == 0   (the value never crosses an II boundary)
    MRRG_WRAP_POLICY=nxt              w == nextiter

The router already builds `wv` per edge; this only adds a one-line constraint on
it, plus the `nextiter` flag in the spec (build_specs keeps it now).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
P = os.path.join(ROOT, "tools", "ilp", "mrrg_router.py")
MARK = "# WRAP_POLICY:"

EDITS = [
    ('''                "min_hops": abs(px - qx) + abs(py - qy),''',
     '''                "min_hops": abs(px - qx) + abs(py - qy),
                "nextiter": nextiter,'''),

    ("""                wv = model.NewIntVar(0, max_wrap, "w_%d" % ei)
                model.Add(sum(regs_here) == need + wv * ii)""",
     """                wv = model.NewIntVar(0, max_wrap, "w_%d" % ei)
                model.Add(sum(regs_here) == need + wv * ii)
                # WRAP_POLICY: how many whole II periods a value may spend in
                # registers.  The reference does use w > 0 (measured), so "free"
                # is the honest default; the other two are experiments.
                _pol = os.environ.get("MRRG_WRAP_POLICY", "free")
                if _pol == "zero":
                    model.Add(wv == 0)
                elif _pol == "nxt":
                    model.Add(wv == int(sp.get("nextiter") or 0))"""),
]


def main():
    src = open(P).read()
    if MARK in src:
        print("already patched")
        return 0
    for old, new in EDITS:
        n = src.count(old)
        if n != 1:
            print("anchor not unique/found (%d): %r" % (n, old[:60]), file=sys.stderr)
            return 1
        src = src.replace(old, new, 1)
    open(P, "w").write(src)
    print("patched %s (MRRG_WRAP_POLICY)" % P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
