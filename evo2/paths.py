"""Every path evo2 uses, in one place.  All of them can be overridden by an
environment variable so the same code runs in a worktree without editing it."""

import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                      # the acc-thu checkout

# Distilled inputs: dfg.xml / arch.json / mem_alloc.txt / dims / traces/ per
# kernel.  Built by ``python -m evo2.distill`` from runs/casefix/all22.
DATA = os.environ.get("EVO2_DATA", os.path.join(HERE, "data"))
# Scratch: per-evaluation temp dirs and the result cache.
WORK = os.environ.get("EVO2_WORK", os.path.join(HERE, "work"))

# The mapper that can route a handed-over placement (``--pins_mode 7``), plus
# the simulator.  Built by scripts/port_upstream.sh + scripts/build_split.sh.
BINS = os.environ.get("EVO2_BINS", os.path.join(ROOT, "runs", "casefix", "bin_split"))
MAPPER = os.path.join(BINS, "cgra_xml_mapper")
SIM = os.path.join(BINS, "hycube_simulator")

# Where distill.py reads its sources from.
ALL22 = os.environ.get("EVO2_ALL22", os.path.join(ROOT, "runs", "casefix", "all22"))

# Python that has ortools (the evolved program shells out to the CP-SAT model).
PY = os.environ.get("EVO2_PY", os.path.join(ROOT, ".venv", "bin", "python"))
ILP = os.path.join(ROOT, "tools", "ilp", "ilp_mapper.py")

REFERENCE = os.path.join(HERE, "reference.json")


def ensure(*dirs):
    for d in dirs:
        if d and not os.path.isdir(d):
            os.makedirs(d)
    return dirs[0] if dirs else None
