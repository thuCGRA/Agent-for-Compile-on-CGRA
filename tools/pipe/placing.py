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
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from sol import adapt, schema      # noqa: E402

RE_II = re.compile(r"II\s*=\s*(\d+)")


class PlacerError(Exception):
    pass


def _solution(prob, ii, posts, freedom, solver, provenance=None):
    return schema.Solution(
        kernel=prob.kernel, arch=prob.arch, xdim=prob.xdim, ydim=prob.ydim,
        freedom=freedom, ii=ii,
        placement=[{"node": int(n), "x": int(x), "y": int(y), "t": int(t)}
                   for (n, x, y, t) in posts],
        routing=[],
        provenance=dict({"solver": solver}, **(provenance or {})),
    )


def baseline(prob, ii=None, **kw):
    """The mapper's own result, lifted into the IR.  L2 in, L1 out."""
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


def ilp(prob, ii=0, spatial=False, time_limit=60.0, hops=4, **kw):
    """CP-SAT placement (tools/ilp/ilp_mapper.py).

    ``ii=0`` lets the solver start from RecMinII.  ``spatial`` drops the phase
    column, which turns the answer into an L0 seed.
    """
    tmp = tempfile.mkdtemp(prefix="pipe_place_")
    pins = os.path.join(tmp, "pins.txt")
    cmd = [sys.executable, os.path.join(TOOLS, "ilp", "ilp_mapper.py"),
           "--dfg", prob.dfg, "--arch", prob.arch,
           "--ii", str(int(ii)), "--hops", str(int(hops)),
           "--time-limit", str(float(time_limit)), "-o", pins]
    if spatial:
        cmd.append("--spatial")
    proc = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                          timeout=time_limit + 120)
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
        posts.append((int(f[0]), int(f[1]), int(f[2]), int(f[3]) if len(f) > 3 else -1))
    if not posts:
        raise PlacerError("ilp_mapper produced no pins")
    used = int(ii) or int((RE_II.findall(log) or ["0"])[-1])
    freedom = "L0" if spatial else "L1"
    return _solution(prob, used, posts, freedom, "ilp",
                     {"log_tail": log.strip().splitlines()[-1] if log.strip() else ""})


def spread(prob, **kw):
    """A trivial deterministic placer: memory ops in the x=0 column, arithmetic
    round-robin over the rest of the grid, no phase.

    It exists to keep the pipeline honest -- if a stage cannot survive an input
    this dumb, the interface is hiding a dependency.
    """
    posts = []
    mem = prob.mem_ops()
    alu = prob.alu_ops()
    for i, n in enumerate(mem):
        posts.append((n, 0, i % prob.ydim, -1))
    ymem = 1 if mem else 0
    spots = [(x, y) for y in range(prob.ydim) for x in range(prob.xdim)]
    if ymem:
        spots = [s for s in spots if s[0] != 0] or spots
    for i, n in enumerate(alu):
        x, y = spots[i % len(spots)]
        posts.append((n, x, y, -1))
    return _solution(prob, 0, posts, "L0", "spread")


PLACERS = {
    "baseline": baseline,
    "ilp": ilp,
    "spread": spread,
    "file": from_file,
}
