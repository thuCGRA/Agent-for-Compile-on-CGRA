#!/usr/bin/env python3
"""Solver knobs for mrrg_router: workers, deterministic interleaving, first solution.

With balance + lap + hop bound the model is correct (the native routing is a
solution of it, see MRRG_PIN_SOL) but one CP-SAT worker cannot find a solution
for more than ~8 free edges in a minute.  Correctness comes first, cost second:
  MRRG_WORKERS=N        portfolio size (default 8)
  MRRG_INTERLEAVE=1     deterministic parallel search (default on)
  MRRG_FIRST=1          stop at the first feasible routing (default off)
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

OLD = ("    solver.parameters.num_search_workers = 1\n"
       "    solver.parameters.random_seed = 0\n")
NEW = ('''    # SOLVER_KNOBS: see tools/ilp/patch_solver_knobs.py
    _workers = int(os.environ.get("MRRG_WORKERS", "8"))
    solver.parameters.num_search_workers = _workers
    solver.parameters.random_seed = int(os.environ.get("CP_SAT_SEED", "0"))
    if _workers > 1 and os.environ.get("MRRG_INTERLEAVE", "1") != "0":
        solver.parameters.interleave_search = True
    if os.environ.get("MRRG_FIRST", "0") != "0":
        solver.parameters.stop_after_first_solution = True
''')


def main():
    src = io.open(P, encoding="utf-8").read()
    if "# SOLVER_KNOBS" in src:
        print("already patched")
        return 0
    if src.count(OLD) != 1:
        print("anchor not unique (%d)" % src.count(OLD))
        return 1
    io.open(P, "w", encoding="utf-8").write(src.replace(OLD, NEW, 1))
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
