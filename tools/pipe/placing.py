"""Stage 1: DFG -> which PE (and optionally which cycle).

Every placer returns the same object: a ``sol.schema.Solution`` with ``routing``
empty.  ``freedom`` says what it decided:

    L0   only (x, y)      -- phase and II are left to whoever routes
    L1   (x, y, t)        -- the phase is part of the answer, so II is an input

That is the whole contract.  A placer never talks to the mapper, never writes a
bitstream, and never knows how the value will travel.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from sol import adapt, schema      # noqa: E402

MAPPER = os.path.join(ROOT, "out", "cgra_xml_mapper")
RE_II = re.compile(r"II\s*=\s*(\d+)")
RE_SUCCESS = re.compile(r"Map Success with II = (\d+)")
RE_SAPIN_LINE = re.compile(r"^SAPIN\s+(\d+)\s+(\S+)\s+(-?\d+)\s*$", re.M)
RE_PE_T = re.compile(r"-T(\d+)$")
RE_PE_XY = re.compile(r"_X(\d+)_Y(\d+)")

METHODS = {"astar": 0, "sa": 1}


class PlacerError(Exception):
    pass


def _solution(prob, ii, posts, freedom, solver, provenance=None):
    return schema.Solution(
        kernel=prob.kernel, arch=prob.arch, xdim=prob.xdim, ydim=prob.ydim,
        freedom=freedom, ii=ii,
        placement=[dict({"node": int(q[0]), "x": int(q[1]), "y": int(q[2]), "t": int(q[3])},
                        **({"lat": int(q[4])} if len(q) > 4 and q[4] is not None else {}))
                   for q in posts],
        routing=[],
        provenance=dict({"solver": solver}, **(provenance or {})),
    )


# ---------------------------------------------------------------- mapper-backed

def _run_mapper(prob, method, ii=0, timeout=300.0):
    """Run the C++ mapper on a private copy of dfg/arch.

    The mapper writes its artifacts next to the *dfg*, not into the cwd, so the
    copy is what keeps ``out/<kernel>/`` clean and the parallel runs from
    overwriting each other.
    """
    tmp = tempfile.mkdtemp(prefix="pipe_place_m%d_" % method)
    for src, name in ((prob.dfg, "dfg.xml"), (prob.arch, "arch.json")):
        shutil.copy(src, os.path.join(tmp, name))
    cmd = [MAPPER, "-d", "dfg.xml", "-j", "arch.json",
           "-x", str(prob.xdim), "-y", str(prob.ydim),
           "-i", str(int(ii)), "-t", "HyCUBE_4REG", "-m", str(int(method))]
    proc = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                          timeout=timeout)
    log = (proc.stdout or "") + (proc.stderr or "")
    m = RE_SUCCESS.search(log)
    if not m:
        raise PlacerError("mapper -m %d found no mapping (rc=%d): %s"
                          % (method, proc.returncode,
                             log.strip().replace("\n", " ")[-200:]))
    return tmp, log, int(m.group(1)), proc.returncode


def astar(prob, ii=0, timeout=300.0, **kw):
    """Placement from PathFinder's own estimate-and-route pass (method 0)."""
    tmp, log, used, _rc = _run_mapper(prob, 0, ii=ii, timeout=timeout)
    sol, path = adapt.from_baseline(tmp, ii=used)
    out = adapt.project(sol, "L1")
    out.ii = used
    out.provenance["source"] = os.path.basename(path)
    return out


def sa(prob, ii=0, timeout=300.0, **kw):
    """Placement from the C++ simulated annealer (method 1).

    ``SAMap`` exits as soon as its initial mapping is valid and writes no
    routeInfo at all, so the placement is parsed from the ``SAPIN`` dump this
    tree adds to ``SimulatedAnnealingMapper.cpp``.

    The PE names are the mapper's, ``PE_MEM_X0_Y1-T3`` for a memory PE and
    ``PE_X2|_Y0|-T1`` for an ALU one -- the bars are part of the name, so they
    have to come out before x/y can be read (dropping them is what silently
    loses every ALU node and keeps only the memory ones).
    """
    tmp, log, used, _rc = _run_mapper(prob, 1, ii=ii, timeout=timeout)
    posts = []
    for node, pe, lat in RE_SAPIN_LINE.findall(log):
        name = pe.replace("|", "")
        mt = RE_PE_T.search(name)
        t = int(mt.group(1)) if mt else (int(lat) % used if used else 0)
        xy = RE_PE_XY.search(name[:mt.start()] if mt else name)
        if not xy:
            continue
        posts.append((int(node), int(xy.group(1)), int(xy.group(2)), int(t)))
    if not posts:
        raise PlacerError("sa: no SAPIN placement in the mapper log")
    return _solution(prob, used, posts, "L1", "sa",
                     {"log_tail": log.strip().splitlines()[-1]})


# ------------------------------------------------------------------ our solvers

def baseline(prob, ii=None, **kw):
    """The mapper's own recorded result, lifted into the IR.  L2 in, L1 out."""
    sol, log = adapt.from_baseline(prob.dir, ii=ii)
    out = adapt.project(sol, "L1")
    out.ii = sol.ii
    out.provenance["source"] = os.path.basename(log)
    return out


def from_file(prob, path, **kw):
    sol = schema.Solution.load(path)
    if sol.kernel and sol.kernel != prob.kernel:
        raise PlacerError("solution is for %r, not %r" % (sol.kernel, prob.kernel))
    if (sol.xdim, sol.ydim) != (prob.xdim, prob.ydim):
        raise PlacerError("solution is %dx%d, problem is %dx%d"
                          % (sol.xdim, sol.ydim, prob.xdim, prob.ydim))
    return sol


def ilp(prob, ii=0, spatial=False, time_limit=60.0, hops=4, timeout=300.0, **kw):
    """CP-SAT placement (tools/ilp/ilp_mapper.py)."""
    tmp = tempfile.mkdtemp(prefix="pipe_place_ilp_")
    pins = os.path.join(tmp, "pins.txt")
    cmd = [sys.executable, os.path.join(TOOLS, "ilp", "ilp_mapper.py"),
           "--dfg", prob.dfg, "--arch", prob.arch,
           "--ii", str(int(ii)), "--hops", str(int(hops)),
           "--time-limit", str(float(time_limit)), "-o", pins]
    if kw.get("max_ii"):  # PROGRESS: one II only, for long solves
        cmd += ["--max-ii", str(int(kw["max_ii"]))]
    if spatial:
        cmd.append("--spatial")
    proc = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                          timeout=timeout)
    log = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 or not os.path.isfile(pins):
        raise PlacerError("ilp_mapper failed (rc=%d): %s"
                          % (proc.returncode, log.strip().replace("\n", " ")[-260:]))
    posts = []
    for line in open(pins, encoding="utf-8"):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        f = line.split()
        posts.append((int(f[0]), int(f[1]), int(f[2]),
                      int(f[3]) if len(f) > 3 else -1,
                      int(f[4]) if len(f) > 4 and not spatial else None))   # PIN_LAT
    if not posts:
        raise PlacerError("ilp_mapper produced no pins")
    used = int(ii) or int((RE_II.findall(log) or ["0"])[-1])
    freedom = "L0" if spatial else "L1"
    return _solution(prob, used, posts, freedom, "ilp",
                     {"log_tail": log.strip().splitlines()[-1] if log.strip() else ""})


def spread(prob, **kw):
    """A trivial deterministic placer, to prove the interface is input-agnostic."""
    posts = []
    mem = prob.mem_ops()
    alu = prob.alu_ops()
    for i, n in enumerate(mem):
        posts.append((n, 0, i % prob.ydim, -1))
    spots = [(x, y) for y in range(prob.ydim) for x in range(prob.xdim)]
    if mem:
        spots = [s for s in spots if s[0] != 0] or spots
    for i, n in enumerate(alu):
        x, y = spots[i % len(spots)]
        posts.append((n, x, y, -1))
    return _solution(prob, 0, posts, "L0", "spread")


PLACERS = {
    "astar": astar,
    "sa": sa,
    "baseline": baseline,
    "ilp": ilp,
    "spread": spread,
    "file": from_file,
}
