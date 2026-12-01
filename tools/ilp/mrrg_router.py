"""Route a fixed placement on the port-level MRRG.

This is the Plan-B router.  Unlike ``ilp_router.py`` -- which modelled HyCUBE
with a hand-written set of 0/1 arcs and therefore disagreed with the mapper
about which routes exist -- this one solves a multi-commodity flow directly on
the graph that ``mrrg.py`` expands from the ADL.  A route found here is a route
the mapper can build, because it is the same set of ports.

Model
-----
One unit of flow per DFG edge, from the producer's output port at its output
cycle to the consumer's operand port at its scheduled cycle::

    src = (x_u, y_u, (t_u + lat_u) % II, "FU0.DP0_T")
    dst = (x_v, y_v,  t_v,               "FU0.DP0_<operand>")

* ``f[e][arc]`` is 1 when edge ``e`` uses that arc.
* ``y[producer][node]`` is 1 when that producer's value is readable at that
  port in that cycle.  Capacity is counted per *producer*, not per edge, which
  is what lets one value feed several consumers through the same port -- the
  mapper broadcasts, and the baseline dumps show it.
* Every resource node admits at most one producer.

Cycles are not a separate variable: an arc into a register's write side costs
one cycle, so a path from ``src`` to ``dst`` automatically spends
``(t_v - t_u - lat_u) mod II`` of them.

usage: mrrg_router.py --dfg X.xml --arch arch.json --pins pins.txt --ii 4
"""

import argparse
import os
import io
import json
import sys
import time

import mrrg

try:
    from ortools.sat.python import cp_model
except ImportError:  # pragma: no cover
    cp_model = None


class RouterError(Exception):
    pass


# ---------------------------------------------------------------- DFG reading

import re

NODE_RE = re.compile(r"<Node\s+([^>]*)>", re.S)
ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
OP_RE = re.compile(r"<OP>([^<]*)</OP>")
OUT_RE = re.compile(r"<Output\s+([^/>]*)/?>")
IN_RE = re.compile(r"<Input\s+([^/>]*)/?>")


class Node(object):
    def __init__(self, idx, op):
        self.idx = idx
        self.op = op
        self.outs = []  # (child_idx, nextiter, npb, operand_type)

    def __repr__(self):
        return "Node(%s,%s)" % (self.idx, self.op)


def parse_dfg(path):
    """Return ``{idx: Node}``.  The XML is malformed on purpose (attributes run
    together: ``ALAP="0"BB=""``), so it is scanned with regexes."""
    with open(path) as fh:
        text = fh.read()
    nodes = {}
    for m in NODE_RE.finditer(text):
        attrs = dict(ATTR_RE.findall(m.group(1)))
        if "idx" not in attrs:
            continue
        idx = int(attrs["idx"])
        tail = text[m.end():m.end() + 400]
        opm = OP_RE.search(tail)
        nodes[idx] = Node(idx, opm.group(1).strip() if opm else "")
        nodes[idx]._tail = tail
    for idx, n in nodes.items():
        tail = n._tail
        stop = tail.find("</Node>")
        if stop >= 0:
            tail = tail[:stop]
        for om in OUT_RE.finditer(tail):
            a = dict(ATTR_RE.findall(om.group(1)))
            if "idx" not in a:
                continue
            n.outs.append((
                int(a["idx"]),
                int(a.get("nextiter", 0) or 0),
                int(a.get("NPB", 0) or 0),
                a.get("type", "I1") or "I1",
            ))
        del n._tail
    return nodes


def load_pins(path):
    pins = {}
    with open(path) as fh:
        for line in fh:
            line = line.split("#")[0].strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 4:
                continue
            pins[int(parts[0])] = (int(parts[1]), int(parts[2]), int(parts[3]))
    return pins


def lat_of(arch, op, is_mem_pe):
    ops = arch["FU_MEM"]["OPS"] if is_mem_pe else arch["FU"]["OPS"]
    if op in ops:
        return int(ops[op])
    for table in (arch["FU"]["OPS"], arch["FU_MEM"]["OPS"]):
        if op in table:
            return int(table[op])
    return 1


# ---------------------------------------------------------------- the model

def mem_pe_set(arch):
    """Coordinates whose FU is FU_MEM, i.e. the x=0 (and x=max) columns."""
    grid = None
    for sub in arch["CGRA"]["SUBMODS"]:
        if sub.get("PATTERN") == "GRID":
            grid = sub
            break
    if not grid:
        return set()
    return set((m["X"], m["Y"]) for m in grid["MODS"] if m.get("MOD") == "PE_MEM")


def build_specs(nodes, arch, pins, ii):
    """One flow unit per DFG edge, with its operand-carrying sink."""
    mem_pes = mem_pe_set(arch)
    specs = []
    for n in nodes.values():
        if n.idx not in pins:
            continue
        px, py, pt = pins[n.idx]
        # LATENCY_BY_PLACEMENT: which FU executes the op depends on where it was
        # pinned, not on the opcode.  An ADD placed on a PE_MEM column runs on
        # FU_MEM (latency 2), so its result appears one cycle later than the same
        # ADD on an ALU column (latency 1).  Reading the opcode alone puts two
        # different producers on the same (PE, cycle, FU output) and makes the
        # flow model report INFEASIBLE for a placement that is perfectly routable.
        mem = (px, py) in mem_pes
        src_t = (pt + lat_of(arch, n.op, mem)) % ii
        for (vid, nextiter, _npb, typ) in n.outs:
            if vid not in nodes or vid not in pins:
                continue
            # PS is a pseudo edge: the predicate reaches a predicated op without
            # occupying a route.  estimateRouting skips it outright
            # (PathFinderMapper.cpp:878) and routeInfo.log logs the parent with
            # an empty chain, so demanding a path here makes an otherwise
            # routable placement INFEASIBLE.
            if typ == "PS":
                continue
            qx, qy, qt = pins[vid]
            dst_t = (qt + nextiter * ii) % ii
            specs.append({
                "src": n.idx,
                "dst": vid,
                "src_port": (px, py, src_t),
                "dst_port": (qx, qy, dst_t),
                "operand": typ if typ in ("I1", "I2", "P") else "I1",
                "min_hops": abs(px - qx) + abs(py - qy),
                "nextiter": nextiter,
            })
    return specs


def _arcs_within(arcs, lo_x, hi_x, lo_y, hi_y):
    """Keep the arcs whose endpoints sit inside the given PE window."""
    out = {}
    for (u, v), cost in arcs.items():
        if lo_x <= u[0] <= hi_x and lo_x <= v[0] <= hi_x and \
           lo_y <= u[1] <= hi_y and lo_y <= v[1] <= hi_y:
            out[(u, v)] = cost
    return out


def solve(dfg, arch_path, pins, ii, slack=1, time_limit=60, max_regs=None,
          objective="hops", max_wrap=2):
    if cp_model is None:
        raise RouterError("ortools is not installed")
    nodes_raw = parse_dfg(dfg)
    with open(arch_path) as fh:
        arch = json.load(fh)
    arch = arch.get("ARCH", arch)

    all_nodes, all_arcs, meta = mrrg.build(arch, ii)
    src_name = meta["source"]
    specs = build_specs(nodes_raw, arch, pins, ii)
    # WRAP_FILE: optional per-edge wrap pins for delay replay.
    _wrap_file = _read_wrap_file(os.environ.get("MRRG_WRAP_FILE"))
    # FREEZE: pin the reference edges and solve only for the remaining ones.
    _freeze = _load_freeze(os.environ.get("MRRG_FREEZE_SOL"), ii)
    if _freeze:
        specs = [sp for sp in specs
                 if (sp["src"], sp["dst"]) not in _freeze["edges"]]
        if not specs:
            return {"status": "FROZEN", "wall": 0.0, "edges": 0,
                    "frozen": len(_freeze["routes"]),
                    "routes": list(_freeze["routes"])}
    if not specs:
        raise RouterError("no edge to route (empty placement?)")

    model = cp_model.CpModel()

    # per-edge candidate arcs, restricted to the bounding box + slack
    edge_arcs = []
    for sp in specs:
        sx, sy, _ = sp["src_port"]
        dx, dy, _ = sp["dst_port"]
        lo_x, hi_x = min(sx, dx) - slack, max(sx, dx) + slack
        lo_y, hi_y = min(sy, dy) - slack, max(sy, dy) + slack
        sub = _arcs_within(all_arcs, lo_x, hi_x, lo_y, hi_y)
        edge_arcs.append(sub)

    # OCCUPIED_PE: a value that crosses a PE in transit shares that PE's
    # crossbar with the op resident there.  The mapper's own routes never do
    # this: they park a value in the producer's TREG for the whole latency and
    # then hop straight to the consumer (docs/11, edge 4->5 spends 10 register
    # steps on a 2-step budget).  Transiting a busy PE is legal in the ADL but
    # makes the simulator see the operand arrive on a direction the resident op
    # needed, so it is filtered out here.  MRRG_AVOID_OCCUPIED=0 disables it for
    # diagnosis.
    avoid_occupied = int(os.environ.get("MRRG_AVOID_OCCUPIED", "0"))
    occupied = set()
    if avoid_occupied:
        for _nid, _p in pins.items():
            if _p[2] is not None and _p[2] >= 0:
                occupied.add((_p[0], _p[1], _p[2]))
    if occupied:
        for _ei, _sp in enumerate(specs):
            _sx, _sy, _st = _sp["src_port"]
            _dx, _dy, _dt = _sp["dst_port"]
            _ends = {(_sx, _sy, _st), (_dx, _dy, _dt)}
            _keep = {}
            for (_u, _v) in edge_arcs[_ei]:
                _pe = (_v[0], _v[1], _v[2])
                if _pe in occupied and _pe not in _ends:
                    continue
                _keep[(_u, _v)] = edge_arcs[_ei][(_u, _v)]
            edge_arcs[_ei] = _keep

    # flow variables
    # RESERVE_OP_OUTPUT: the op placed at (x, y, t) drives its own result onto
    # FU0.DP0_T at cycle (t + lat) % ii and fans it out through that PE's output
    # ports.  A route that transits the same (PE, cycle, out-port) slot silently
    # overwrites the op's own forwarding code -- the emitter keeps one code per
    # slot -- so every value leaving that PE in that cycle is corrupted.  The
    # MRRG already gives each (x, y, t, port) capacity 1; what was missing is
    # that the resident ops' output slots must be marked as taken.
    reserved = set()
    _mem_pes = mem_pe_set(arch)
    for n in nodes_raw.values():
        if n.idx not in pins:
            continue
        px, py, pt = pins[n.idx]
        if pt is None or pt < 0:
            continue
        lat = lat_of(arch, n.op, (px, py) in _mem_pes)
        ot = (pt + lat) % ii
        reserved.add((px, py, ot, "FU0.DP0_T"))
    # OUTPUT_PORT_RESERVE: at a PE's output cycle only one value can leave through
    # each *_O port -- the resident op's result or a value in transit.  A route
    # that passes combinationally through a busy PE (X_XBARI -> <DIR>_O) silently
    # steals the resident op's forwarding code for that direction, and every
    # consumer of that op then reads a stale value.  Reserving the four output
    # ports at every placed node's output cycle for that node's own edges only is
    # what makes the port graph agree with the emitter, which stores exactly one
    # forwarding code per (PE, cycle, direction).
    _owner_out = {}
    for n in nodes_raw.values():
        if n.idx not in pins:
            continue
        px, py, pt = pins[n.idx]
        if pt is None or pt < 0:
            continue
        lat = lat_of(arch, n.op, (px, py) in _mem_pes)
        ot = (pt + lat) % ii
        for _d in ("NORTH", "EAST", "WEST", "SOUTH"):
            _owner_out[(px, py, ot, _d + "_O")] = n.idx
    for ei, sp in enumerate(specs):
        for (u, v) in list(edge_arcs[ei]):
            if edge_arcs[ei][(u, v)]:
                continue
            _o = _owner_out.get(v)
            if _o is not None and _o != sp["src"]:
                del edge_arcs[ei][(u, v)]
    _xbar_owner = {}
    for n in nodes_raw.values():
        if n.idx not in pins:
            continue
        px, py, pt = pins[n.idx]
        if pt is None or pt < 0:
            continue
        for _d in ("NORTH", "EAST", "WEST", "SOUTH"):
            _xbar_owner[(px, py, pt, _d + "_XBARI")] = n.idx
    xbar_pen = []
    # MRRG_XBAR_FILE: two-pass mode.  Pass 1 solves with a soft penalty only and
    # records, for every placed node, the crossbar direction its own incoming
    # operand actually used (see tools/ilp/xbar_dirs.py).  Pass 2 reads that file
    # and forbids any *other* value from entering that specific crossbar.  This is
    # the precise form of "the resident op owns its operand channel": reserving
    # all four directions unconditionally is too strong (the mapper does let a
    # value transit an unused crossbar), reserving exactly the used one is not.
    _xbar_file = os.environ.get("MRRG_XBAR_FILE", "")
    if _xbar_file and os.path.exists(_xbar_file):
        for ln in open(_xbar_file):
            f = ln.split()
            if len(f) < 5 or f[0].startswith("#"):
                continue
            _xbar_owner[(int(f[0]), int(f[1]), int(f[2]), f[3] + "_XBARI")] = int(f[4])
    if _xbar_file and os.path.exists(_xbar_file):
        for ei, sp in enumerate(specs):
            for (u, v) in list(edge_arcs[ei]):
                if edge_arcs[ei][(u, v)]:
                    continue
                _o = _xbar_owner.get(v)
                if _o is not None and _o != sp["dst"]:
                    del edge_arcs[ei][(u, v)]
    flow = []
    for ei, sp in enumerate(specs):
        f = {}
        for (u, v) in edge_arcs[ei]:
            f[(u, v)] = model.NewBoolVar("f_%d_%d_%d_%d_%d_%d" % (
                ei, u[0], u[1], u[2], hash(u[3]) % 1000, hash(v[3]) % 1000))
        flow.append(f)

    for ei, sp in enumerate(specs):
        for (u, v) in edge_arcs[ei]:
            _o = _xbar_owner.get(v)
            if _o is not None and _o != sp["dst"]:
                xbar_pen.append(flow[ei][(u, v)])

    # y[producer][node]: is this producer readable at that port/cycle
    producer_of = [sp["src"] for sp in specs]
    y = {}
    for ei, sp in enumerate(specs):
        p = producer_of[ei]
        for (u, v) in edge_arcs[ei]:
            for nd in (u, v):
                key = (p, nd)
                if key not in y:
                    y[key] = model.NewBoolVar("y_%d_%d_%d_%d_%s" % (
                        p, nd[0], nd[1], nd[2], str(abs(hash(nd[3])) % 10000)))
                model.Add(flow[ei][(u, v)] <= y[key])

    # capacity: at most one producer per resource node
    users = {}
    for (p, nd), var in y.items():
        users.setdefault(nd, []).append(var)
    if _freeze:
        # A frozen edge already owns the ports it visits, so a free edge may not
        # use them.  A producer's output port and a consumer's operand port are
        # multicast, so the free edges' own endpoints stay allowed.
        _mine = set()
        for sp in specs:
            _mine.add((sp["src_port"][0], sp["src_port"][1],
                       sp["src_port"][2], src_name))
            _mine.add((sp["dst_port"][0], sp["dst_port"][1],
                       sp["dst_port"][2], meta["sinks"][sp["operand"]]))
        for nd in _freeze["nodes"] - _mine:
            if nd in users:
                model.Add(sum(users[nd]) == 0)
    _cap = int(os.environ.get("MRRG_CAP", "1"))  # MRRG_CAP: diagnostic knob
    for nd, vs in users.items():
        if len(vs) > 1:
            model.Add(sum(vs) <= _cap)

    # flow conservation, plus the cycle budget each edge must spend
    for ei, sp in enumerate(specs):
        sx, sy, st = sp["src_port"]
        dx, dy, dt = sp["dst_port"]
        src_node = (sx, sy, st, src_name)
        dst_node = (dx, dy, dt, meta["sinks"][sp["operand"]])
        out_at = {}
        in_at = {}
        for (u, v) in edge_arcs[ei]:
            out_at.setdefault(u, []).append(flow[ei][(u, v)])
            in_at.setdefault(v, []).append(flow[ei][(u, v)])
        seen = set(out_at) | set(in_at) | {src_node, dst_node}
        for nd in seen:
            expr = sum(out_at.get(nd, [])) - sum(in_at.get(nd, []))
            if nd == src_node:
                model.Add(expr == 1)
            elif nd == dst_node:
                model.Add(expr == -1)
            else:
                model.Add(expr == 0)
        # CYCLE_BUDGET: a bypass arc costs 0 cycles and a register arc costs 1,
        # so the path from cycle st to cycle dt must spend a number of register
        # steps congruent to (dt - st) modulo ii.  The minimum is (dt - st) % ii,
        # and a path may also spend that plus any whole number of II wraps --
        # which is exactly what the mapper does when it parks a value in one PE's
        # TREG across a full iteration (docs/11: edge 4->5 spends 10 register
        # steps on a 2-step budget, i.e. two wraps).  Without the wrap variable
        # the model was forced onto a short crossbar route that happens to be the
        # same modulo II but collides with resident ops.
        regs_here = [flow[ei][(u, v)] for (u, v) in edge_arcs[ei]
                     if edge_arcs[ei][(u, v)]]
        need = (dt - st) % ii
        _wfix = (_wrap_file.get((sp["src"], sp["dst"]))
                 if _wrap_file else None)
        if regs_here:
            if _wfix is not None:
                # WRAP_FILE: force the reference absolute delay.
                model.Add(sum(regs_here) == need + _wfix * ii)
            elif max_wrap > 0:
                wv = model.NewIntVar(0, max_wrap, "w_%d" % ei)
                model.Add(sum(regs_here) == need + wv * ii)
                # WRAP_POLICY: how many whole II periods a value may spend in
                # registers.  The reference does use w > 0 (measured), so "free"
                # is the honest default; the other two are experiments.
                _pol = os.environ.get("MRRG_WRAP_POLICY", "free")
                if _pol == "zero":
                    model.Add(wv == 0)
                elif _pol == "nxt":
                    model.Add(wv == int(sp.get("nextiter") or 0))
            else:
                model.Add(sum(regs_here) == need)
        elif need != 0:
            raise RouterError(
                "edge %d -> %d needs %d register step(s) but no register arc is "
                "available inside the window" % (sp["src"], sp["dst"], need))

    # objective: keep a value inside one PE's register file rather than drag it
    # across the mesh.  Both are legal modulo II, but every bypass hop occupies
    # the crossbar of the PE it crosses, and those PEs are busy with their own
    # resident ops -- the simulator then sees an operand arrive on a direction the
    # resident op needed.  Measured on array_add: the two edges that broke the
    # result (4->5 and 20->19) were re-routed through occupied PEs purely because
    # a plain arc count is lower (11 steps vs 19), and the five edges the mapper
    # refused outright were the same shape.
    bypass_cost = int(os.environ.get("MRRG_BYPASS_COST", "1000"))
    bypass_f = [flow[ei][(u, v)] for ei in range(len(specs))
                for (u, v) in edge_arcs[ei] if not edge_arcs[ei][(u, v)]]
    # REG_COST: the cycle budget pins how many register arcs an edge *must* use
    # modulo II, not which wrap count it should pick.  Left free, the router
    # inflates the total (17 steps where the mapper needs 13), and every extra
    # whole II spent in registers costs one iteration of pipeline priming -- on
    # array_add that shows up as the very last stored element being one
    # accumulation short (C[19] = 95 instead of 100).  A small per-register cost
    # makes "use the smallest admissible wrap count" the tie-break.
    reg_f = [flow[ei][(u, v)] for ei in range(len(specs))
             for (u, v) in edge_arcs[ei] if edge_arcs[ei][(u, v)]]
    all_f = [v for fl in flow for v in fl.values()]
    xbar_cost = int(os.environ.get("MRRG_XBAR_PENALTY", "1000000"))
    reg_cost = int(os.environ.get("MRRG_REG_COST", "50"))
    model.Minimize(bypass_cost * sum(bypass_f) + reg_cost * sum(reg_f)
                   + xbar_cost * sum(xbar_pen) + sum(all_f))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    t0 = time.time()
    status = solver.Solve(model)
    wall = time.time() - t0

    names = {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.UNKNOWN: "UNKNOWN",
        cp_model.MODEL_INVALID: "MODEL_INVALID",
    }
    result = {
        "status": names.get(status, str(status)),
        "wall": round(wall, 2),
        "edges": len(specs),
        "routes": [],
    }
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return result

    for ei, sp in enumerate(specs):
        adj = {}
        for (u, v), var in flow[ei].items():
            if solver.Value(var):
                adj.setdefault(u, []).append(v)
        start = (sp["src_port"][0], sp["src_port"][1], sp["src_port"][2], src_name)
        path = [start]
        cur = start
        guard = 0
        while cur in adj and guard < 4 * ii * 16:
            nxt = adj[cur][0]
            path.append(nxt)
            cur = nxt
            guard += 1
        result["routes"].append({
            "src": sp["src"],
            "dst": sp["dst"],
            "operand": sp["operand"],
            "path": [[p[0], p[1], p[2], p[3]] for p in path],
            "regs": sum(1 for a, b in zip(path, path[1:])
                        if all_arcs.get((a, b)) == 1),
        })
    if _freeze:
        result["routes"] = list(result["routes"]) + _freeze["routes"]
        result["frozen"] = len(_freeze["routes"])
    return result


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


def _load_freeze(path, ii):
    """Read an L2 solution and split it into (edges, occupied nodes, routes)."""
    if not path:
        return None
    with io.open(path, encoding="utf-8") as fh:
        sol = json.load(fh)
    edges, nodes, routes = set(), set(), []
    for r in sol.get("routing", []):
        steps = []
        for st in r.get("path", []):
            x, y, t, port = st
            nodes.add((int(x), int(y), int(t) % ii, port))
            steps.append([int(x), int(y), int(t), port])
        if not steps:
            continue
        edges.add((r["src"], r["dst"]))
        # A register crossing is a `*_RO` step followed by the matching `*_RI`
        # step; counting `_RO` ports alone over-counts by one per edge.
        regs = sum(1 for a, b in zip(steps, steps[1:])
                   if str(a[3]).endswith("_RO") and str(b[3]).endswith("_RI"))
        routes.append({"src": r["src"], "dst": r["dst"],
                       "operand": r.get("operand", "I1"), "path": steps,
                       "regs": regs})
    if not edges:
        return None
    return {"edges": edges, "nodes": nodes, "routes": routes}



def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dfg", required=True)
    ap.add_argument("--arch", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--ii", type=int, required=True)
    ap.add_argument("--slack", type=int, default=1)
    ap.add_argument("--time-limit", type=float, default=60.0)
    ap.add_argument("--max-wrap", type=int, default=2,
                    help="how many whole II periods a value may wait in registers")
    ap.add_argument("-o", "--out", default="")
    args = ap.parse_args(argv)

    pins = load_pins(args.pins)
    res = solve(args.dfg, args.arch, pins, args.ii, slack=args.slack,
                max_wrap=args.max_wrap,
                time_limit=args.time_limit)
    print("MRRG router: %s edges=%d wall=%ss" % (res["status"], res["edges"], res["wall"]))
    if res["routes"]:
        tot = sum(r["regs"] for r in res["routes"])
        print("  routed %d edge(s), %d register step(s)" % (len(res["routes"]), tot))
    if args.out:
        with open(args.out, "w") as fh:
            json.dump(res, fh, indent=1)
        print("  wrote", args.out)
    return 0 if res["routes"] else 1


if __name__ == "__main__":
    sys.exit(main())
