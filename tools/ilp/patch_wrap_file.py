#!/usr/bin/env python3
"""Add MRRG_WRAP_FILE: pin per-edge whole-II wraps to a reference solution.

Without this the model always minimises wraps (or trades them against hops),
so it cannot express "this value waits one extra iteration in a register file",
which is exactly the information a (x, y, t) placement cannot carry.  With a
wrap file we can ask: given the reference placement, is reproducing the
reference *delay* enough to reproduce the reference behaviour?
"""
import io
import os
import re
import sys

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "ilp", "mrrg_router.py")

LOAD_ANCHOR = "    specs = build_specs(nodes_raw, arch, pins, ii)\n"
LOAD_INSERT = ("    # WRAP_FILE: optional per-edge wrap pins for delay replay.\n"
               "    _wrap_file = _read_wrap_file(os.environ.get(\"MRRG_WRAP_FILE\"))\n")

BUDGET_ANCHOR = ("        need = (dt - st) % ii\n"
                 "        if regs_here:\n"
                 "            if max_wrap > 0:\n")
BUDGET_INSERT = ("        need = (dt - st) % ii\n"
                 "        _wfix = (_wrap_file.get((sp[\"src\"], sp[\"dst\"]))\n"
                 "                 if _wrap_file else None)\n"
                 "        if regs_here:\n"
                 "            if _wfix is not None:\n"
                 "                # WRAP_FILE: force the reference absolute delay.\n"
                 "                model.Add(sum(regs_here) == need + _wfix * ii)\n"
                 "            elif max_wrap > 0:\n")

HELPER = '''

def _read_wrap_file(path):
    """Read `src dst wrap` lines into {(src, dst): wrap}."""
    if not path:
        return {}
    out = {}
    with io.open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 3:
                continue
            out[(int(parts[0]), int(parts[1]))] = int(parts[2])
    return out
'''


def main():
    src = io.open(P, encoding="utf-8").read()
    if "_read_wrap_file" in src and "WRAP_FILE" in src:
        print("already patched")
        return 0
    if LOAD_ANCHOR not in src:
        print("anchor for the wrap file load not found")
        return 1
    src = src.replace(LOAD_ANCHOR, LOAD_ANCHOR + LOAD_INSERT, 1)
    if BUDGET_ANCHOR not in src:
        print("anchor for the cycle budget not found")
        return 1
    src = src.replace(BUDGET_ANCHOR, BUDGET_INSERT, 1)
    if "\nimport io\n" not in src:
        src = src.replace("\nimport json\n", "\nimport io\nimport json\n", 1)
    if not hasattr(re, "escape"):
        return 1
    src = src.rstrip("\n") + "\n" + HELPER
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
