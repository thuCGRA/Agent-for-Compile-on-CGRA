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
    _all_specs = list(specs)  # BALANCE: frozen edges still constrain k()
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
    # MRRG_OUT_RESERVE: hard deletes a transit arc (the old behaviour), soft
    # penalises it, off ignores the reservation entirely.  Measured on the
    # native array_add routing, hard reservation rejects 9 of 23 edges that the
    # mapper routes and the network simulates correctly, so soft is the default.
    _out_mode = os.environ.get("MRRG_OUT_RESERVE", "soft")
    _out_pen_keys = []
    for ei, sp in enumerate(specs):
        for (u, v) in list(edge_arcs[ei]):
            if edge_arcs[ei][(u, v)]:
                continue
            _o = _owner_out.get(v)
            if _o is not None and _o != sp["src"]:
                if _out_mode == "hard":
                    del edge_arcs[ei][(u, v)]
                elif _out_mode == "soft":
                    _out_pen_keys.append((ei, (u, v)))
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

    # PIN: force a reference routing and ask whether the model accepts it.
    if os.environ.get("MRRG_PIN_SOL"):
        _pin_reference(model, os.environ["MRRG_PIN_SOL"], specs, edge_arcs, flow,
                       all_arcs, ii, src_name, meta)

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
        # FREEZE_OWNER: a frozen port is closed to other producers only; the
        # same producer may share its own fan-out trunk (multicast).
        for (p, nd), var in y.items():
            if nd in _mine:
                continue
            _own = _freeze["owner"].get(nd)
            if _own is not None and p not in _own:
                model.Add(var == 0)
    _cap = int(os.environ.get("MRRG_CAP", "1"))  # MRRG_CAP: diagnostic knob
    for nd, vs in users.items():
        if len(vs) > 1:
            model.Add(sum(vs) <= _cap)

    # EXPLAIN: compare a reference routing against the filtered model.
    if os.environ.get("MRRG_EXPLAIN_SOL"):
        _explain(os.environ["MRRG_EXPLAIN_SOL"], specs, edge_arcs, all_arcs, ii,
                 src_name, meta)

    # BALANCE: one absolute schedule.  k[n] counts whole II periods of node n.
    _bal = os.environ.get("MRRG_BALANCE", "1") != "0"
    _bal_mem = mem_pe_set(arch)
    _k = {}
    _reg_vars = {}
    _broken = []

    def _kv(n):
        if n not in _k:
            _k[n] = model.NewIntVar(0, 64, "k_%d" % n)
        return _k[n]

    def _base_of(sp):
        px, py, pt = pins[sp["src"]]
        lat = lat_of(arch, nodes_raw[sp["src"]].op, (px, py) in _bal_mem)
        return sp["dst_port"][2] - (pt + lat)

    if _bal and _freeze:
        _by_edge = {}
        for _sp in _all_specs:
            _by_edge.setdefault((_sp["src"], _sp["dst"]), _sp)
        for _r in _freeze["routes"]:
            _sp = _by_edge.get((_r["src"], _r["dst"]))
            if _sp is None:
                continue
            _p = _r["path"]
            _d = sum(1 for _i in range(1, len(_p))
                     if (_p[_i][2] - _p[_i - 1][2]) % ii == 1)
            model.Add(_base_of(_sp) + ii * (_kv(_sp["dst"]) - _kv(_sp["src"])
                                             + int(_sp.get("nextiter") or 0)) == _d)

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
        # CIRCUIT: the used arcs of an edge form one simple source -> sink path
        # (see tools/ilp/patch_circuit.py).
        if os.environ.get("MRRG_CIRCUIT", "1") != "0":
            _snk = (dx, dy, dt, meta["sinks"][sp["operand"]])
            _ids, _carcs = {}, []
            for (u, v) in edge_arcs[ei]:
                for _nd in (u, v):
                    if _nd not in _ids:
                        _ids[_nd] = len(_ids)
                _carcs.append((_ids[u], _ids[v], flow[ei][(u, v)]))
            if src_node in _ids and _snk in _ids:
                for _nd, _i in _ids.items():
                    if _nd != src_node and _nd != _snk:
                        _carcs.append((_i, _i, model.NewBoolVar(
                            "skip_%d_%d" % (ei, _i))))
                _carcs.append((_ids[_snk], _ids[src_node], True))
                model.AddCircuit(_carcs)
        # HOPS: at most MRRG_MAX_HOPS PE-to-PE hops inside one clock cycle
        # (see tools/ilp/patch_hops.py; the mapper's own bound is 4).
        _mh = int(os.environ.get("MRRG_MAX_HOPS", "4"))
        if _mh > 0:
            _h = {}
            for (u, v) in edge_arcs[ei]:
                for _nd in (u, v):
                    if _nd not in _h:
                        _h[_nd] = model.NewIntVar(0, _mh, "h_%d_%d" % (ei, len(_h)))
                _f = flow[ei][(u, v)]
                if edge_arcs[ei][(u, v)]:
                    model.Add(_h[v] == 0).OnlyEnforceIf(_f)
                elif (u[0], u[1]) != (v[0], v[1]):
                    model.Add(_h[v] == _h[u] + 1).OnlyEnforceIf(_f)
                else:
                    model.Add(_h[v] == _h[u]).OnlyEnforceIf(_f)
            if src_node in _h:
                model.Add(_h[src_node] == 0)
            # HOPS_CUT: r register steps split a path into r + 1 segments.
            _inter = [flow[ei][(u, v)] for (u, v) in edge_arcs[ei]
                      if not edge_arcs[ei][(u, v)] and (u[0], u[1]) != (v[0], v[1])]
            _rg = [flow[ei][(u, v)] for (u, v) in edge_arcs[ei]
                   if edge_arcs[ei][(u, v)]]
            if _inter:
                model.Add(sum(_inter) <= _mh * (sum(_rg) + 1))
        # LAP: forbid detached register cycles (see tools/ilp/patch_lap.py).
        if _bal and os.environ.get("MRRG_LAP", "0") != "0":
            _q = {}
            for (u, v) in edge_arcs[ei]:
                for _nd in (u, v):
                    if _nd not in _q:
                        _q[_nd] = model.NewIntVar(0, max_wrap + 2,
                                                  "q_%d_%d" % (ei, len(_q)))
                _inc = 1 if (edge_arcs[ei][(u, v)]
                             and (u[2] - st) % ii == ii - 1) else 0
                model.Add(_q[v] == _q[u] + _inc).OnlyEnforceIf(flow[ei][(u, v)])
            if src_node in _q:
                model.Add(_q[src_node] == 0)
        _reg_vars[ei] = regs_here
        if _bal:
            model.Add(_base_of(sp) + ii * (_kv(sp["dst"]) - _kv(sp["src"])
                                            + int(sp.get("nextiter") or 0))
                      == sum(regs_here))
            # REG_HOLD: a net cannot keep one physical register for a whole II.
            _per_reg = {}
            for (u, v) in edge_arcs[ei]:
                if edge_arcs[ei][(u, v)]:
                    _per_reg.setdefault((u[0], u[1], u[3]), []).append(
                        flow[ei][(u, v)])
            # REG_HOLD_OFF: native routings do hold a value for a whole II
            # (5 of 8 simple kernels); the cap is opt-in for experiments only.
            if os.environ.get("MRRG_REG_HOLD", "0") == "1":
                for _vs in _per_reg.values():
                    if len(_vs) >= ii:
                        model.Add(sum(_vs) <= ii - 1)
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
    _out_cost = int(os.environ.get("MRRG_OUT_COST", "1000"))
    out_pen = [flow[ei][(u, v)] for (ei, (u, v)) in _out_pen_keys
               if (u, v) in flow[ei]]
    _out_term = _out_cost * sum(out_pen) if out_pen else 0
    # STARTUP_EMIT: start-up alignment and the emitter's inference rules.
    _se_off = set(x for x in os.environ.get("MRRG_SE_OFF", "").split(",") if x)
    _se_stat = {"src": 0, "gate": 0, "tree": 0, "bypass": 0, "hold": 0, "thold": 0}
    if _bal and "src" not in _se_off:
        # START_PHASE: no source may start later than LOADB loopstart; phase
        # II-1 fires one period early.  See tools/ilp/patch_start_phase.py.
        _has_in = set(_sp["dst"] for _sp in _all_specs)
        _srcs = sorted(set(_sp["src"] for _sp in _all_specs) - _has_in)
        with open(dfg) as _fh:
            _txt0 = _fh.read()
        _bp0 = {}
        _st0 = list(re.finditer(r"<Node\s+([^>]*)>", _txt0))
        for _i, _m in enumerate(_st0):
            _im = re.search(r'idx="(\d+)"', _m.group(1))
            if not _im:
                continue
            _end = _st0[_i + 1].start() if _i + 1 < len(_st0) else len(_txt0)
            _bm = re.search(r"<BasePointerName[^>]*>([^<]*)<", _txt0[_m.end():_end])
            _bp0[int(_im.group(1))] = _bm.group(1).strip() if _bm else ""
        _l0 = [_n for _n in _srcs if _n in nodes_raw and "LOAD" in nodes_raw[_n].op
               and _bp0.get(_n) == "loopstart"]

        def _early(_n):
            return 1 if pins[_n][2] == ii - 1 else 0
        if _l0:
            for _s in _srcs:
                if _s != _l0[0]:
                    model.Add(_kv(_s) + _early(_s) >= _kv(_l0[0]) + _early(_l0[0]))
                    _se_stat["src"] += 1
        else:
            for _s in _srcs[1:]:
                model.Add(_kv(_s) == _kv(_srcs[0]))
                _se_stat["src"] += 1
    if _bal and "gate" not in _se_off:
        with open(dfg) as _fh:
            _txt = _fh.read()
        _bp = {}
        _starts = list(re.finditer(r"<Node\s+([^>]*)>", _txt))
        for _i, _m in enumerate(_starts):
            _im = re.search(r'idx="(\d+)"', _m.group(1))
            if not _im:
                continue
            _end = _starts[_i + 1].start() if _i + 1 < len(_starts) else len(_txt)
            _bm = re.search(r"<BasePointerName[^>]*>([^<]*)<", _txt[_m.end():_end])
            _bp[int(_im.group(1))] = _bm.group(1).strip() if _bm else ""
        _ls_load = [_n for _n in sorted(pins) if _n in nodes_raw
                    and "LOAD" in nodes_raw[_n].op and _bp.get(_n) == "loopstart"]
        _ls_store = [_n for _n in sorted(pins) if _n in nodes_raw
                     and "STORE" in nodes_raw[_n].op and _bp.get(_n) == "loopstart"]
        if _ls_load and _ls_store:
            _l, _s = _ls_load[0], _ls_store[0]
            _gate = (pins[_s][2] + ii * _kv(_s)) - (pins[_l][2] + ii * _kv(_l))
            model.Add(_gate >= 1)
            model.Add(_gate <= ii - 1)
            _se_stat["gate"] += 1
    _dirs = {"NORTH": "NR", "EAST": "ER", "WEST": "WR", "SOUTH": "SR"}
    if "tree" not in _se_off:
        _by_prod = {}
        for _ei, _sp in enumerate(specs):
            _by_prod.setdefault(_sp["src"], []).append(_ei)
        for _p, _eis in sorted(_by_prod.items()):
            _arc_users = {}
            for _ei in _eis:
                for _a, _var in flow[_ei].items():
                    _arc_users.setdefault(_a, []).append(_var)
            _into = {}
            for _a in _arc_users:
                _into.setdefault(_a[1], []).append(_a)
            for _v, _arcs_in in _into.items():
                if len(_arcs_in) < 2:
                    continue
                _zs = []
                for _a in _arcs_in:
                    _us = _arc_users[_a]
                    if len(_us) == 1:
                        _zs.append(_us[0])
                    else:
                        _z = model.NewBoolVar("")
                        for _u in _us:
                            model.Add(_z >= _u)
                        _zs.append(_z)
                model.Add(sum(_zs) <= 1)
                _se_stat["tree"] += 1
    for _ei, _sp in enumerate(specs):
        _p = _sp["src"]
        for _a, _var in flow[_ei].items():
            (_ux, _uy, _ut, _up), (_vx, _vy, _vt, _vp) = _a
            if (_ux, _uy) != (_vx, _vy) or _ut != _vt:
                continue
            for _d, _r in _dirs.items():
                if "bypass" not in _se_off and _up == _d + "_I" and _vp == _d + "_XBARI":
                    _o = y.get((_p, (_ux, _uy, _ut, _r + "_RI")))
                    if _o is not None:
                        model.Add(_var + _o <= 1)
                        _se_stat["bypass"] += 1
                elif "hold" not in _se_off and _up == _r + "_RI" and _vp == _r + "_RO":
                    _o = y.get((_p, (_ux, _uy, _ut, _d + "_I")))
                    if _o is not None:
                        model.Add(_var + _o <= 1)
                        _se_stat["hold"] += 1
            if "thold" not in _se_off and _up == "TREG_RI" and _vp == "TREG_RO":
                _o = y.get((_p, (_ux, _uy, _ut, src_name)))
                if _o is not None:
                    model.Add(_var + _o <= 1)
                    _se_stat["thold"] += 1
    # EMIT2: one crossbar input per producer per PE-cycle, and a bounded drain.
    if "xsrc" not in _se_off:
        _xin = {}
        for (_p, _nd), _yv in y.items():
            if _nd[3].endswith("_XBARI"):
                _xin.setdefault((_p, _nd[0], _nd[1], _nd[2]), []).append(_yv)
        _se_stat["xsrc"] = 0
        for _vs in _xin.values():
            if len(_vs) > 1:
                model.Add(sum(_vs) <= 1)
                _se_stat["xsrc"] += 1
    if _bal and "drain" not in _se_off:
        _drain_max = int(os.environ.get("MRRG_DRAIN_MAX", "14"))
        with open(dfg) as _fh:
            _txt2 = _fh.read()
        _bp2 = {}
        _st2 = list(re.finditer(r"<Node\s+([^>]*)>", _txt2))
        for _i, _m in enumerate(_st2):
            _im = re.search(r'idx="(\d+)"', _m.group(1))
            if not _im:
                continue
            _end = _st2[_i + 1].start() if _i + 1 < len(_st2) else len(_txt2)
            _bm = re.search(r"<BasePointerName[^>]*>([^<]*)<", _txt2[_m.end():_end])
            _bp2[int(_im.group(1))] = _bm.group(1).strip() if _bm else ""
        _le = [_n for _n in sorted(pins) if _n in nodes_raw
               and "STORE" in nodes_raw[_n].op and _bp2.get(_n) == "loopend"]
        _ds = [_n for _n in sorted(pins) if _n in nodes_raw
               and "STORE" in nodes_raw[_n].op
               and _bp2.get(_n) not in ("loopstart", "loopend")]
        _se_stat["drain"] = 0
        if _le:
            for _d in _ds:
                model.Add((pins[_d][2] + ii * _kv(_d))
                          - (pins[_le[0]][2] + ii * _kv(_le[0])) <= _drain_max)
                _se_stat["drain"] += 1
    if os.environ.get("MRRG_SE_DEBUG"):
        print("SEDBG " + " ".join("%s=%d" % _kvp for _kvp in sorted(_se_stat.items())))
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
                   + xbar_cost * sum(xbar_pen) + _out_term + sum(all_f))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(time_limit)
    # SOLVER_KNOBS: see tools/ilp/patch_solver_knobs.py
    _workers = int(os.environ.get("MRRG_WORKERS", "8"))
    solver.parameters.num_search_workers = _workers
    solver.parameters.random_seed = int(os.environ.get("CP_SAT_SEED", "0"))
    if _workers > 1 and os.environ.get("MRRG_INTERLEAVE", "1") != "0":
        solver.parameters.interleave_search = True
    if os.environ.get("MRRG_FIRST", "0") != "0":
        solver.parameters.stop_after_first_solution = True
    t0 = time.time()
    # PROGRESS: see tools/ilp/progress.py
    _prec = None
    if os.environ.get("MRRG_PROGRESS"):
        import progress as _progress
        _prec = _progress.Recorder(os.environ["MRRG_PROGRESS"], "mrrg_router II=%d" % ii,
                                   _workers, float(time_limit), model)
    status = (solver.Solve(model, _prec.callback(cp_model)) if _prec
              else solver.Solve(model))
    if _prec:
        _prec.finish(solver, solver.StatusName(status))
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
        # PATH_CHECK: the path must carry every register the model paid for.
        _paid = sum(solver.Value(_v) for _v in _reg_vars.get(ei, []))
        if result["routes"][-1]["regs"] != _paid:
            _broken.append("%d>%d path has %d register step(s), model paid %d"
                           % (sp["src"], sp["dst"],
                              result["routes"][-1]["regs"], _paid))
    if _broken:
        result["status"] = "INVALID"
        result["error"] = "detached register cycle: " + "; ".join(_broken[:4])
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
    owner = {}  # FREEZE_OWNER: port -> producers already using it
    for r in sol.get("routing", []):
        steps = []
        for st in r.get("path", []):
            x, y, t, port = st
            nodes.add((int(x), int(y), int(t) % ii, port))
            owner.setdefault((int(x), int(y), int(t) % ii, port),
                             set()).add(r["src"])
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
    return {"edges": edges, "nodes": nodes, "routes": routes,
            "owner": owner}




def _pin_reference(model, path, specs, edge_arcs, flow, all_arcs, ii, src_name, meta):
    with open(path) as fh:
        ref = json.load(fh)
    only = os.environ.get("MRRG_PIN_ONLY")
    only = set(only.split(",")) if only else None
    by = {}
    for r in ref.get("routing", []):
        by.setdefault((r["src"], r["dst"]), []).append(r)
    adj = {}
    for (u, v), c in all_arcs.items():
        if c == 0 and u[:3] == v[:3]:
            adj.setdefault(u, []).append(v)

    def bridge(a, b):
        # shortest zero-cost walk inside one PE slot, at most 3 arcs
        frontier = [[a]]
        for _ in range(3):
            nxt = []
            for w in frontier:
                for v in adj.get(w[-1], []):
                    if v == b:
                        return w[1:] + [b]
                    nxt.append(w + [v])
            frontier = nxt
        return None

    pinned = outside = 0
    for ei, sp in enumerate(specs):
        tag = "%d>%d" % (sp["src"], sp["dst"])
        if only is not None and tag not in only:
            continue
        sink = meta["sinks"][sp["operand"]]
        cands = by.get((sp["src"], sp["dst"]), [])
        r = None
        for c in cands:
            if c["path"] and c["path"][-1][3] == sink:
                r = c
        if r is None and cands:
            r = cands[0]
        if r is None:
            print("PIN %-14s no reference route" % tag)
            outside += 1
            continue
        nodes = [(p[0], p[1], p[2] % ii, p[3]) for p in r["path"]]
        s_node = (sp["src_port"][0], sp["src_port"][1], sp["src_port"][2], src_name)
        if nodes and nodes[0][3].endswith(".DP0.T"):
            nodes = nodes[1:]
        if not nodes or nodes[0] != s_node:
            nodes = [s_node] + nodes
        walk, why = [nodes[0]], None
        for b in nodes[1:]:
            a = walk[-1]
            if (a, b) in all_arcs:
                walk.append(b)
                continue
            mid = bridge(a, b)
            if mid is None:
                why = "no arc %s -> %s" % (a, b)
                break
            walk.extend(mid)
        on = set(zip(walk, walk[1:]))
        if why is None:
            for arc in on:
                if arc not in edge_arcs[ei]:
                    why = "arc filtered out of the model: %s -> %s" % arc
                    break
        if why is not None:
            print("PIN %-14s %s" % (tag, why))
            outside += 1
            continue
        for arc, var in flow[ei].items():
            model.Add(var == (1 if arc in on else 0))
        pinned += 1
    print("PIN summary: pinned %d edge(s), %d could not be expressed" % (pinned, outside))

def _explain(path, specs, edge_arcs, all_arcs, ii, src_name, meta):
    with open(path) as fh:
        ref = json.load(fh)
    by = {}
    for r in ref.get("routing", []):
        by.setdefault((r["src"], r["dst"]), []).append(r)
    bad = 0
    owner = {}
    for ei, sp in enumerate(specs):
        cands = by.get((sp["src"], sp["dst"]), [])
        sink = meta["sinks"][sp["operand"]]
        r = None
        for c in cands:
            if c["path"] and c["path"][-1][3].replace(".", "_") == sink.replace(".", "_"):
                r = c
        if r is None and cands:
            r = cands[0]
        tag = "%d>%d[%s]" % (sp["src"], sp["dst"], sp["operand"])
        if r is None:
            print("EXPLAIN %-16s no reference route" % tag)
            bad += 1
            continue
        nodes = [(p[0], p[1], p[2] % ii, p[3]) for p in r["path"]]
        s_node = (sp["src_port"][0], sp["src_port"][1], sp["src_port"][2], src_name)
        d_node = (sp["dst_port"][0], sp["dst_port"][1], sp["dst_port"][2], sink)
        notes = []
        if nodes[0] != s_node:
            notes.append("starts at %s, model source is %s" % (nodes[0], s_node))
            nodes = [s_node] + nodes
        if nodes[-1] != d_node:
            notes.append("ends at %s, model sink is %s" % (nodes[-1], d_node))
        regs = 0
        _fix = []
        for a, b in zip(nodes, nodes[1:]):
            if (a, b) in all_arcs or a == b:
                _fix.append(a)
                continue
            # the route names FU ports (`FU0.DP0_I1`) but may print the datapath
            # port (`FU0.DP0.I1`); the MRRG always holds the FU-level name.
            _mid = (a[0], a[1], a[2], a[3].replace(".DP0.", ".DP0_"))
            _farb = (b[0], b[1], b[2], b[3].replace(".DP0.", ".DP0_"))
            if (_mid, _farb) in all_arcs:
                _fix.append(_mid)
            else:
                _fix.append(a)
        _fix.append(nodes[-1])
        nodes = _fix
        for a, b in zip(nodes, nodes[1:]):
            if (a, b) in edge_arcs[ei]:
                regs += 1 if edge_arcs[ei][(a, b)] else 0
            elif (a, b) in all_arcs:
                notes.append("arc filtered out: %s -> %s" % (a, b))
            else:
                notes.append("arc not in MRRG: %s -> %s" % (a, b))
        for nd in nodes[1:-1]:
            o = owner.setdefault(nd, sp["src"])
            if o != sp["src"]:
                notes.append("node %s also used by producer %d" % (nd, o))
        if notes:
            bad += 1
            print("EXPLAIN %-16s %s" % (tag, notes[0]))
            for n in notes[1:4]:
                print("EXPLAIN %-16s %s" % ("", n))
    print("EXPLAIN summary: %d of %d reference edge(s) are outside the model"
          % (bad, len(specs)))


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
