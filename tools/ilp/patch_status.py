#!/usr/bin/env python3
"""Separate hard failures from timeouts, and add a relaxation ladder.

Two things are wrong with the current failure path in `ilp_mapper.py`:

1. `INFEASIBLE` and `UNKNOWN` (the CP-SAT time limit expiring) are collapsed
   into one message, so a timeout looks exactly like "this placement cannot
   exist" and the caller reacts by bumping II -- which is useless for a timeout.
2. Every constraint is hard, so the solver can only say "no".  Three of them are
   *heuristic* rules reverse-engineered from the mapper's own solutions (SELECT
   operand co-location, the hop cap, the route-cycle cap); when a model is
   unsatisfiable the right move is to relax those first and keep the physical
   rules (operator support, bank, slot exclusivity) intact.

This patch adds `infeasible_kind` to the returned info and a `--relax` ladder
(`none` by default, `auto` to try the heuristic relaxations in order of how
little they distort the model).  When a relaxation was needed it is recorded in
the printed line and in the pins header, so nothing silently looks like a
first-class solution.

Idempotent: marked with `# RELAX:`.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "ilp_mapper.py")
MARK = "# RELAX:"

src = open(PATH, encoding="utf-8").read()
if MARK in src:
    print("already patched: %s" % PATH)
    sys.exit(0)

# ---------------------------------------------------------------- 1. status
old_status = '''    name = solver.StatusName(status)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, "solver returned %s" % name
'''
new_status = '''    # RELAX: a timeout is not evidence that the placement cannot exist, and a
    # caller that treats it as one (bumping II) will never recover.  Keep the
    # two apart, and say which one it was.
    name = solver.StatusName(status)
    if status == cp_model.UNKNOWN:
        return None, "UNKNOWN (time limit %.1fs exhausted, not a proof)" % time_limit
    if status == cp_model.INFEASIBLE:
        return None, "INFEASIBLE"
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, "solver returned %s" % name
'''
if old_status not in src:
    sys.exit("status block not found")
src = src.replace(old_status, new_status, 1)

# ---------------------------------------------------------------- 2. CLI
old_args = '''    ap.add_argument("-o", "--out", default="pins.txt")
'''
new_args = '''    # RELAX: which heuristic constraints may be relaxed when the model is
    # unsatisfiable.  "none" keeps the old behaviour.
    ap.add_argument("--relax", choices=("none", "auto"), default="none",
                    help="auto = when INFEASIBLE, retry with the heuristic rules "
                         "relaxed in order (SELECT co-location, then the hop cap) "
                         "and report which one was needed.  Physical rules "
                         "(operator support, bank, one op per PE per cycle) are "
                         "never relaxed.")
    ap.add_argument("-o", "--out", default="pins.txt")
'''
if old_args not in src:
    sys.exit("CLI anchor not found")
src = src.replace(old_args, new_args, 1)

# ---------------------------------------------------------------- 3. ladder
old_loop = '''    for ii in range(start, args.max_ii + 1):
        pins, info = build_and_solve(nodes, arch, ii, args.hops,
                                     args.time_limit, args.objective,
                                     args.route_cycles, args.timing,
                                     select_coloc=args.select_coloc)
        if pins is None:
            print("II = %-2d  %s" % (ii, info))
            continue
        print("II = %-2d  %s" % (ii, info))
        lines = ["# node x y t   (t<0 = spatial only)"]
'''
new_loop = '''    # RELAX: the ladder.  Order matters: dropping SELECT co-location from
    # "exactly" to "atleast" only loses the guarantee that the second operand
    # arrives through the network, raising the hop cap only admits longer wires,
    # and turning co-location off altogether is the last resort.  Each step says
    # what it costs, so a solution that needed step 2 is never mistaken for one
    # that the model produced unaided.
    def relax_plan():
        base = [("base", args.hops, args.select_coloc)]
        if args.relax == "none":
            return base
        return base + [
            ("select:atleast", args.hops, "atleast"),
            ("select:off", args.hops, "off"),
            ("hops:+2", args.hops + 2, args.select_coloc),
            ("select:off+hops:+2", args.hops + 2, "off"),
        ]

    for ii in range(start, args.max_ii + 1):
        tries = []
        pins = None
        info = ""
        for label, hops, scoloc in relax_plan():
            pins, info = build_and_solve(nodes, arch, ii, hops,
                                         args.time_limit, args.objective,
                                         args.route_cycles, args.timing,
                                         select_coloc=scoloc)
            tries.append((label, info))
            if pins is not None or info.startswith("UNKNOWN"):
                break
        if pins is None:
            print("II = %-2d  FAILED  %s" % (
                ii, "  ".join("[%s] %s" % (l, i) for (l, i) in tries)))
            if info.startswith("UNKNOWN"):
                print("         the time limit ran out, so this II is unproven, "
                      "not impossible: raise --time-limit before raising --max-ii")
            continue
        extra = "" if len(tries) == 1 else "  relaxed=%s" % tries[-1][0]
        print("II = %-2d  %s%s" % (ii, info, extra))
        lines = ["# node x y t   (t<0 = spatial only)",
                 "# relaxed=%s" % tries[-1][0]]
'''
if old_loop not in src:
    sys.exit("main loop anchor not found")
src = src.replace(old_loop, new_loop, 1)

open(PATH, "w", encoding="utf-8", newline="\n").write(src)
print("patched %s" % PATH)
