"""Translate between the canonical Solution and every format already in use.

The parsers for morpher's own artefacts already exist and are known-good -- the
``--port-path`` replay of a baseline route reproduces the bitstream byte for
byte, which is the strongest evidence we have that the reading is right.  So
this module wraps them instead of writing a second parser that could drift.

Interfaces covered
------------------
read   routeInfo.log            -> L2 solution      (``baseline``)
read   ``--pins`` text          -> L0/L1 solution   (``pins``)
read   evo JSON pins            -> L0 solution      (``pins``, autodetected)
write  ``--pins`` text          (mapper hook)
write  evo JSON pins            (evo/harness.py ``_write_pins``)
write  ``--port-path`` text     (mapper hook)
write  ``{node: (x, y)}`` dict  (evo ``place()`` return value)
"""

import argparse
import importlib.util
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(HERE))
    from sol import schema, portpath         # noqa: F401
else:
    from . import schema, portpath          # noqa: F401

REPO = os.path.dirname(os.path.dirname(HERE))

# a register step is the write side of one of the five register files
REG_RE = re.compile(r"(?:TREG|[NESW]R)_RO$")


def _load(path, name):
    """Import a sibling standalone script (they are not a package)."""
    full = os.path.join(REPO, path)
    spec = importlib.util.spec_from_file_location(name, full)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ROUTEINFO = None
_EXTRACT = None


def _routeinfo():
    global _ROUTEINFO
    if _ROUTEINFO is None:
        _ROUTEINFO = _load("tools/ilp/routeinfo_to_portpath.py", "sol_routeinfo")
    return _ROUTEINFO


def _extract():
    global _EXTRACT
    if _EXTRACT is None:
        _EXTRACT = _load("tools/pins/extract_pins.py", "sol_extract_pins")
    return _EXTRACT


def arch_dims(arch_path):
    """-> (xdim, ydim) straight out of the ADL."""
    with io.open(arch_path, encoding="utf-8") as fh:
        data = json.load(fh)
    cgra = data["ARCH"]["CGRA"]
    for sub in cgra.get("SUBMODS") or []:
        if sub.get("PATTERN") == "GRID":
            dims = sub["DIMS"]
            return int(dims["X"]), int(dims["Y"])
    raise schema.SolutionError("no GRID submodule in %s" % arch_path)


def route_cost(routing):
    """-> (hops, register_steps) for an L2 wire set.

    hops counts spatial moves, register steps count the cycles a value spends
    waiting in a register file.  Both are properties of the wire alone, so they
    are recomputed rather than trusted from whoever produced the file.
    """
    hops = 0
    regs = 0
    for r in routing or []:
        steps = r.get("path") or []
        for a, b in zip(steps, steps[1:]):
            hops += abs(int(a[0]) - int(b[0])) + abs(int(a[1]) - int(b[1]))
        regs += sum(1 for st in steps if REG_RE.search(st[3] or ""))
    return hops, regs


def _is_json(text):
    for ch in text:
        if ch.isspace():
            continue
        return ch == "{"
    return False


# -- readers ----------------------------------------------------------------
def _ii_of_run(log_path):
    """Which II a run actually used.

    The routeInfo filename never carries the II, so walk the side channels in
    the same directory.  ``result.txt`` is the most reliable one: the mapper
    appends ``<arch> <dfg> method:<name> <II> <seconds>`` only on success.
    """
    name_ii = re.search(r"_II=(\d+)", os.path.basename(log_path))
    if name_ii:
        return int(name_ii.group(1))
    workdir = os.path.dirname(log_path)

    result = os.path.join(workdir, "result.txt")
    if os.path.isfile(result):
        text = io.open(result, encoding="utf-8", errors="replace").read()
        hits = re.findall(r"method:\S+\s+(\d+)\s+[\d.]+", text)
        if hits:
            return int(hits[-1])

    bins = [f for f in os.listdir(workdir) if f.endswith("_binary.bin")]
    hits = [int(m.group(1)) for m in
            (re.search(r"_II=(\d+)", f) for f in bins) if m]
    if hits:
        return max(hits)

    for cand, rx in ((os.path.join(workdir, "map.log"),
                      r"Map Success with II = (\d+)"),
                     (os.path.join(workdir, "map.log"),
                      r"Initial target II = (\d+)")):
        if not os.path.isfile(cand):
            continue
        text = io.open(cand, encoding="utf-8", errors="replace").read()
        m = re.search(rx, text)
        if m:
            return int(m.group(1))

    raise schema.SolutionError(
        "cannot tell which II %s was mapped at; pass --ii" % log_path)


def project(sol, freedom):
    """Re-express a solution at a different freedom level.

    Downgrading is lossy on purpose: L0 keeps only (x, y), because spatial
    placement is the entire contract of an L0 seed -- the mapper owns phase
    and II from there on.
    """
    if freedom not in schema.FREEDOMS:
        raise schema.SolutionError("unknown freedom %r" % freedom)
    return schema.Solution(
        kernel=sol.kernel, arch=sol.arch, xdim=sol.xdim, ydim=sol.ydim,
        freedom=freedom, ii=sol.ii,
        placement=[dict({"node": int(p["node"]),
                         "x": int(p["x"]),
                         "y": int(p["y"]),
                         "t": -1 if freedom == "L0" else int(p["t"])},
                        **({"lat": int(p["lat"])}
                           if freedom != "L0" and p.get("lat") is not None else {}))
                   for p in sol.placement],
        routing=list(sol.routing) if freedom == "L2" else [],
        metrics=dict(sol.metrics or {}),
        provenance=dict(sol.provenance or {}, projected_from=sol.freedom))


def from_baseline(kernel_dir, log=None, ii=None):
    """A mapper run -> L2 solution.  This is the only trustworthy seed source:
    replaying it through ``--port-path`` reproduces the reference bitstream."""
    if log is None:
        cands = []
        for root, _dirs, files in os.walk(kernel_dir):
            for f in files:
                if f.endswith(".routeInfo.log"):
                    cands.append(os.path.join(root, f))
        if not cands:
            raise schema.SolutionError("no routeInfo.log under %s" % kernel_dir)
        # The reference run is the one under m0/ -- the plain PathFinder pass.
        # Other subdirectories (m1, ilp, pins-*, m0_8x8) hold experiments against
        # the same dfg, and silently seeding from one of those is how a "baseline"
        # ends up on a different architecture than the kernel it claims to solve.
        # A run can leave several logs behind: the mapper keeps the failed
        # attempt (empty) and the retried one.  Prefer m0/, then the log that
        # actually contains the most placed nodes, then the shallowest path.
        def rank(p):
            parts = p.replace(os.sep, "/").split("/")
            n = len(_extract().extract(p))
            return (0 if "m0" in parts else 1, -n, len(parts), p)
        log = sorted(cands, key=rank)[0]
    if ii is None:
        ii = _ii_of_run(log)
    arch = os.path.join(kernel_dir, "arch.json")
    xdim, ydim = arch_dims(arch)
    # extract_pins.extract() -> {node: (x, y, t, "mem"|"alu")}
    raw = _extract().extract(log)
    placement = [{"node": int(k), "x": int(v[0]), "y": int(v[1]), "t": int(v[2])}
                 for k, v in sorted(raw.items())]
    edges = _routeinfo().parse(log)
    routing = [{"src": int(s), "dst": int(d),
                "path": [[int(x), int(y), int(t), p] for (x, y, t, p) in chain]}
               for (s, d, chain) in edges]
    sol = schema.Solution(kernel=os.path.basename(os.path.normpath(kernel_dir)),
                          arch="arch.json", xdim=xdim, ydim=ydim,
                          freedom="L2", ii=ii, placement=placement,
                          routing=routing,
                          provenance={"solver": "baseline",
                                      "source": os.path.basename(log)})
    attach_lat(sol, kernel_dir)      # PIN_LAT
    return sol, log


def from_pins(path, freedom="L0", ii=4, kernel="", arch="arch.json",
              xdim=None, ydim=None):
    """``--pins`` file (text ``idx x y t`` or evo JSON) -> L0/L1 solution."""
    text = io.open(path, encoding="utf-8").read()
    if _is_json(text):
        data = json.loads(text)
        items = data.get("pins") or []
    else:
        items = []
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            f = line.split()
            if len(f) < 4:
                raise schema.SolutionError("pin line needs 4 fields: %r" % line)
            items.append({"node": int(f[0]), "x": int(f[1]),
                          "y": int(f[2]), "t": int(f[3])})
            if len(f) > 4 and int(f[4]) >= 0:      # PIN_LAT: optional fifth column
                items[-1]["lat"] = int(f[4])
    if not items:
        raise schema.SolutionError("no pins in %s" % path)
    if xdim is None or ydim is None:
        xdim, ydim = arch_dims(os.path.join(os.path.dirname(path) or ".", arch))
    if freedom == "L0":
        for it in items:
            it.pop("lat", None)
    return schema.Solution(kernel=kernel, arch=arch, xdim=xdim, ydim=ydim,
                           freedom=freedom, ii=ii, placement=items,
                           provenance={"solver": "pins", "source": path})


def attach_lat(sol, kernel_dir):
    """Give every node the absolute time its own routes imply.  -> True if done.

    A routed mapping fixes T(n) = t(n) + II*k(n) up to one shift per connected
    component (balance_check.potentials).  Unbalanced routes define no schedule,
    and then nothing is attached.
    """
    if not sol.routing:
        return False
    tools = os.path.dirname(HERE)
    for d in (tools, os.path.join(tools, "ilp")):
        if d not in sys.path:
            sys.path.insert(0, d)
    try:
        from ilp import balance_check
        T, bad, pbad = balance_check.potentials(sol, kernel_dir)
    except Exception:
        return False
    if bad or pbad or any(int(p["node"]) not in T for p in sol.placement):
        return False
    for p in sol.placement:
        p["lat"] = int(T[int(p["node"])])
    return True


# -- writers ----------------------------------------------------------------
def to_pins_text(sol, path):
    """``node x y t [lat]``.

    The fifth column is the node's absolute time (lat % II == t).  It is written
    only when every node has one: a mix would put the nodes in two different
    time frames.  PIN_LAT=0 in the environment suppresses it (phase-only pins,
    the format every result before 2026-12-02 used).
    """
    lats = sol.lats() if hasattr(sol, "lats") else {}
    if os.environ.get("PIN_LAT", "1") == "0":
        lats = {}
    lines = ["# node x y t%s   (t<0 = spatial only)" % (" lat" if lats else "")]
    for p in sorted(sol.placement, key=lambda v: int(v["node"])):
        t = int(p.get("t", -1))
        row = "%d %d %d %d" % (int(p["node"]), int(p["x"]), int(p["y"]), t)
        if lats and t >= 0:
            row += " %d" % lats[int(p["node"])]
        lines.append(row)
    io.open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    return path


def to_pins_json(sol, path):
    """evo/harness.py ``_write_pins`` shape: {"pins": [{node, x, y, t}]}."""
    items = [{"node": int(p["node"]), "x": int(p["x"]), "y": int(p["y"]),
              "t": int(p.get("t", -1))}
             for p in sorted(sol.placement, key=lambda v: int(v["node"]))]
    io.open(path, "w", encoding="utf-8").write(json.dumps({"pins": items}, indent=1))
    return path


def _collapse_single_pe(steps):
    """Optionally fold a same-PE same-cycle walk, with a hard invariant.

    Off by default (``PORTPATH_COLLAPSE=1`` turns it on), preserving the
    expanded form used by the five verified kernels.  Whether enabled or not,
    the shared validator forbids deleting a step across a PE/phase boundary.
    """
    if os.environ.get("PORTPATH_COLLAPSE", "0") not in ("1", "true", "yes"):
        return portpath.validate_collapse(steps, steps)
    return portpath.collapse_single_pe(steps)


def to_portpath(sol, path):
    if sol.freedom != "L2" or not sol.routing:
        raise schema.SolutionError("--port-path needs an L2 solution")
    out = [portpath.HEADER.rstrip("\n")]
    for r in sol.routing:
        steps = _collapse_single_pe(r["path"])
        out.append(portpath.format_edge(r["src"], r["dst"], steps,
                                        sol.ii, collapse=False))
    io.open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
    return path


def to_evo_place(sol, path):
    """What ``evo/harness.py`` calls ``place()``: {node: (x, y)}."""
    place = {}
    for p in sol.placement:
        place[str(int(p["node"]))] = [int(p["x"]), int(p["y"])]
    io.open(path, "w", encoding="utf-8").write(json.dumps(place, indent=1))
    return path


# -- CLI --------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("baseline", help="routeInfo.log -> L2 solution")
    b.add_argument("--kernel", required=True, help="directory with arch.json")
    b.add_argument("--log", default=None)
    b.add_argument("--ii", type=int, default=None)
    b.add_argument("-o", "--out", required=True)

    p = sub.add_parser("pins", help="--pins file -> L0/L1 solution")
    p.add_argument("--pins", required=True)
    p.add_argument("--freedom", choices=("L0", "L1"), default="L0")
    p.add_argument("--ii", type=int, default=4)
    p.add_argument("--kernel", default="")
    p.add_argument("--arch", default="arch.json")
    p.add_argument("--xdim", type=int, default=None)
    p.add_argument("--ydim", type=int, default=None)
    p.add_argument("-o", "--out", required=True)

    for name, helptext in (("portpath", "L2 -> --port-path"),
                           ("evoplace", "-> evo place() dict"),
                           ("pins-text", "-> --pins text"),
                           ("pins-json", "-> evo pins JSON")):
        e = sub.add_parser(name, help=helptext)
        e.add_argument("sol")
        e.add_argument("-o", "--out", required=True)

    pr = sub.add_parser("project", help="change a solution's freedom level")
    pr.add_argument("sol")
    pr.add_argument("--freedom", choices=schema.FREEDOMS, required=True)
    pr.add_argument("-o", "--out", required=True)

    s = sub.add_parser("show", help="print a solution summary")
    s.add_argument("sol")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "baseline":
            sol, log = from_baseline(args.kernel, args.log, args.ii)
            hops, regs = route_cost(sol.routing)
            sol.metrics = {"edges": len(sol.routing), "hops": hops, "regs": regs}
            sol.validate()
            sol.save(args.out)
            print("baseline: %s -> %s  (%d node(s), %d edge(s), "
                  "hops=%d regs=%d, II=%d)"
                  % (os.path.basename(log), args.out, len(sol.placement),
                     len(sol.routing), hops, regs, sol.ii))
        elif args.cmd == "pins":
            sol = from_pins(args.pins, args.freedom, args.ii, args.kernel,
                            args.arch, args.xdim, args.ydim)
            sol.validate()
            sol.save(args.out)
            print("pins: %d node(s) -> %s (%s)"
                  % (len(sol.placement), args.out, sol.freedom))
        elif args.cmd == "project":
            sol = schema.Solution.load(args.sol).validate()
            sol = project(sol, args.freedom)
            sol.validate()
            sol.save(args.out)
            print("project: %s (%s) -> %s (%s)"
                  % (args.sol, schema.Solution.load(args.sol).freedom,
                     args.out, args.freedom))
        elif args.cmd == "show":
            sol = schema.Solution.load(args.sol).validate()
            print("%s %s %dx%d II=%d nodes=%d edges=%s"
                  % (sol.kernel or "?", sol.freedom, sol.xdim, sol.ydim, sol.ii,
                     len(sol.placement), sol.edges_routed() or "none"))
        else:
            sol = schema.Solution.load(args.sol).validate()
            fn = {"portpath": to_portpath, "evoplace": to_evo_place,
                  "pins-text": to_pins_text, "pins-json": to_pins_json}[args.cmd]
            fn(sol, args.out)
            print("%s: %s -> %s" % (args.cmd, args.sol, args.out))
        return 0
    except schema.SolutionError as exc:
        print("solution error: %s" % exc, file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
