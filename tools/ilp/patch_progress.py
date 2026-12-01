#!/usr/bin/env python3
"""Wire tools/ilp/progress.py into the two CP-SAT solves, and let the pipeline
placer cap the II search.

- mrrg_router.py: MRRG_PROGRESS=<file>
- ilp_mapper.py:  ILP_PROGRESS=<file>
- pipe/placing.py: ilp(..., max_ii=N) passes --max-ii, so a long solve at one
  II is not followed by another long solve at II+1.
"""
import io
import os
import sys

MARK = "# PROGRESS:"
HERE = os.path.dirname(os.path.abspath(__file__))

ANCHOR = "    status = solver.Solve(model)\n"

ROUTER = (
    "    " + MARK + " see tools/ilp/progress.py\n"
    "    _prec = None\n"
    "    if os.environ.get(\"MRRG_PROGRESS\"):\n"
    "        import progress as _progress\n"
    "        _prec = _progress.Recorder(os.environ[\"MRRG_PROGRESS\"], \"mrrg_router II=%d\" % ii,\n"
    "                                   _workers, float(time_limit), model)\n"
    "    status = (solver.Solve(model, _prec.callback(cp_model)) if _prec\n"
    "              else solver.Solve(model))\n"
    "    if _prec:\n"
    "        _prec.finish(solver, solver.StatusName(status))\n")

PLACER = (
    "    " + MARK + " see tools/ilp/progress.py\n"
    "    _prec = None\n"
    "    if os.environ.get(\"ILP_PROGRESS\"):\n"
    "        import progress as _progress\n"
    "        _prec = _progress.Recorder(os.environ[\"ILP_PROGRESS\"], \"ilp_mapper II=%d\" % ii,\n"
    "                                   solver.parameters.num_search_workers,\n"
    "                                   float(time_limit), model)\n"
    "    status = (solver.Solve(model, _prec.callback(cp_model)) if _prec\n"
    "              else solver.Solve(model))\n"
    "    if _prec:\n"
    "        _prec.finish(solver, solver.StatusName(status))\n")

PIPE_A = "    if spatial:\n        cmd.append(\"--spatial\")\n"
PIPE_B = ("    if kw.get(\"max_ii\"):  " + MARK + " one II only, for long solves\n"
          "        cmd += [\"--max-ii\", str(int(kw[\"max_ii\"]))]\n" + PIPE_A)


def patch(path, anchor, repl):
    s = io.open(path, encoding="utf-8").read()
    if MARK in s:
        print("already patched", path)
        return 0
    if s.count(anchor) != 1:
        print("anchor not found exactly once in", path)
        return 1
    io.open(path, "w", encoding="utf-8").write(s.replace(anchor, repl))
    print("patched", path)
    return 0


def main():
    rc = patch(os.path.join(HERE, "mrrg_router.py"), ANCHOR, ROUTER)
    rc |= patch(os.path.join(HERE, "ilp_mapper.py"), ANCHOR, PLACER)
    rc |= patch(os.path.join(os.path.dirname(HERE), "pipe", "placing.py"), PIPE_A, PIPE_B)
    return rc


if __name__ == "__main__":
    sys.exit(main())
