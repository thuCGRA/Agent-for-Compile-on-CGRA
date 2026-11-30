"""Stage 2: placement -> how the values travel.

A router turns an L1/L2 ``Solution`` into an L2 one (a port-level chain per
edge), or returns ``None`` for ``delegate``: the mapper's own A* then does the
routing (and, for an L0 placement, the phases too).

The rule the pipeline rests on: **a router cannot invent a phase.**  If the
placement left ``t`` open (L0), there is nothing to route yet.
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from sol import adapt, schema      # noqa: E402

DELEGATE = "delegate"


class RouteError(Exception):
    pass


def delegate(prob, sol, **kw):
    """Route nothing: hand the solution to the mapper as is."""
    return None


def mrrg(prob, sol, time_limit=60.0, slack=1, max_wrap=2, allow_long=False, **kw):
    """CP-SAT routing on the port-level MRRG (``tools/ilp/mrrg_router.py``).

    ``max_wrap`` lets a value wait a whole extra II inside a register file.
    ``allow_long`` keeps edges whose register count exceeds ``ii-1`` instead of
    refusing them: ``routes_to_portpath`` only warns about those, and the mapper
    itself is the final judge.
    """
    if sol.freedom == "L0":
        raise RouteError("a router cannot invent the phase a placement left open "
                         "(got L0: every t is -1)")
    if not int(sol.ii or 0):
        raise RouteError("routing needs the II the placement was solved for")
    tmp = tempfile.mkdtemp(prefix="pipe_route_")
    pins = os.path.join(tmp, "pins.txt")
    routes = os.path.join(tmp, "routes.json")
    adapt.to_pins_text(sol, pins)
    cmd = [sys.executable, os.path.join(TOOLS, "ilp", "mrrg_router.py"),
           "--dfg", prob.dfg, "--arch", prob.arch, "--pins", pins,
           "--ii", str(int(sol.ii)), "--slack", str(int(slack)),
           "--max-wrap", str(int(max_wrap)),
           "--time-limit", str(float(time_limit)), "-o", routes]
    proc = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                          timeout=time_limit + 120)
    log = (proc.stdout or "") + (proc.stderr or "")
    if not os.path.isfile(routes):
        raise RouteError("mrrg_router wrote no routes (rc=%d): %s"
                         % (proc.returncode, log.strip().replace("\n", " ")[-240:]))
    try:
        data = json.load(open(routes, encoding="utf-8"))
    except ValueError as exc:
        raise RouteError("mrrg_router wrote unreadable routes.json: %s" % exc)
    if data.get("status") not in ("OPTIMAL", "FEASIBLE"):
        raise RouteError("mrrg_router %s: %s"
                         % (data.get("status"),
                            log.strip().replace("\n", " ")[-240:]))

    from ilp.routes_to_portpath import _collapse_single_pe
    worst = 0
    routing = []
    for r in data.get("routes", []):
        path = [[int(p[0]), int(p[1]), int(p[2]), str(p[3])] for p in r["path"]]
        regs = int(r.get("regs", 0))
        worst = max(worst, regs)
        if regs > int(sol.ii) - 1 and not allow_long:
            raise RouteError(
                "edge %s -> %s uses %d register step(s) > II-1 = %d "
                "(try --allow-long)" % (r.get("src"), r.get("dst"), regs,
                                        int(sol.ii) - 1))
        routing.append({"src": int(r["src"]), "dst": int(r["dst"]),
                        "operand": r.get("operand", ""),
                        "path": _collapse_single_pe(path)})

    out = schema.Solution(
        kernel=sol.kernel, arch=sol.arch, xdim=sol.xdim, ydim=sol.ydim,
        freedom="L2", ii=sol.ii, placement=list(sol.placement), routing=routing,
        metrics={"hops": data.get("hops"), "regs": data.get("regs"),
                 "worst_edge_regs": worst, "edges": len(routing)},
        provenance=dict(sol.provenance, router="mrrg",
                        router_status=data.get("status"),
                        router_wall=data.get("wall")),
    )
    out.validate()
    return out


ROUTERS = {
    DELEGATE: delegate,
    "mrrg": mrrg,
}
