"""Paths for the frozen PathFinder track (evo3).

Source data and binaries are shared with evo2 (the distilled kernels and the
archived mapper/simulator); the work directory and the reference file are not,
so an evo3 run can never read a verdict produced under evo2 rules.
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

DATA = os.environ.get("EVO3_DATA", os.path.join(ROOT, "evo2", "data"))
WORK = os.environ.get("EVO3_WORK", os.path.join(HERE, "work"))
BINS = os.environ.get("EVO3_BINS", os.path.join(ROOT, "runs", "casefix", "bin_split"))
MAPPER = os.path.join(BINS, "cgra_xml_mapper")
SIM = os.path.join(BINS, "hycube_simulator")
PY = os.environ.get("EVO3_PY", os.path.join(ROOT, ".venv", "bin", "python"))
ILP = os.path.join(ROOT, "tools", "ilp", "ilp_mapper.py")
REFERENCE = os.path.join(HERE, "reference.json")


def ensure(*dirs):
    for d in dirs:
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
    return dirs[0] if dirs else None