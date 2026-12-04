#!/usr/bin/env python3
"""A CP-SAT (OR-Tools) mapper for the HyCUBE 4x4 architecture in acc-thu.

Why this exists
---------------
`cgra_xml_mapper -m 0` (PathFinder) is a greedy heuristic: it places nodes in
topological order, routes each edge with A*, and when it fails it bumps II and
starts over.  On the three kernels in this repo it never has to backtrack, so
its answer looks authoritative -- but nothing tells us whether a better (or
even just a *different*) placement exists at the same II.

This solver answers the placement + scheduling question exactly, under a
deliberately simplified routing model.  An edge from u to v consumes
`L + d` cycles, where `L` is the operator latency and `d` is the number of
cycles the route itself takes: a combinational transfer costs 0, each register
hop costs 1, and `d` is bounded by `manhattan(u, v) + 1` (the `+1` covers a
hop through the local TREG, which costs a cycle even when both ops sit on the
same PE).  So `t_v = (t_u + L + d + nextiter * II) mod II`.

That model ignores port contention and link capacity, so its answer is a
*candidate*: it is handed to the real mapper via `--pins` and only counts as a
mapping once PathFinder routes it and the simulator reports zero mismatches.

Model
-----
Variables (one per node/slot, slot = (PE, phase)):
    at[n][s]  bool    node n occupies slot s
    pe[n], ph[n]      int, channelled from at[] by equality to a constant sum
    h[e]              int, hop count of edge e

Constraints:
    sum_s at[n][s] == 1                 every node placed exactly once
    sum_n at[n][s] <= 1                 one op per PE per cycle
    at[n][s] == 0                       op not supported by that PE / bank mismatch
    AddAllowedAssignments(pe_u,ph_u,pe_v,ph_v,h_e)   timing + distance table
    co(p1) + co(p2) == 1                SELECT: exactly one operand is local
                                        (co(p) = p and the SELECT share a PE)

Objective: minimise total hop count (i.e. total wire pressure).

Usage:
    ilp_mapper.py --dfg dfg.xml --arch arch.json --ii 4 -o pins.txt
"""
import os
import argparse
import json
import re
import sys

# A HyCUBE PartPred DFG uses O-prefixed names for the memory PE's own ops
# (OLOAD/OLOADB/OLOADH/OLOADCL/OSTORE/OSTOREB/OSTOREH) alongside the plain
# LOAD/STORE forms the pass emits for loop bookkeeping, so match on substring.
MEM_OPS = frozenset(("LOAD", "LOADB", "LOADH", "LOADCL", "STORE", "STOREB", "STOREH"))


def is_mem_op(op):
    """True for both LOAD/STORE and HyCUBE's OLOAD/OSTORE spellings."""
    return ("LOAD" in op) or ("STORE" in op)

# attributes inside <Node ...> are sometimes missing the space before the next
# key (e.g. ALAP="0"BB=""CONST="1"), so a real XML parser is not an option.
NODE_RE = re.compile(r"<Node\s+(.*?)>", re.S)
ATTR_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"([^"]*)"')
OP_RE = re.compile(r"<OP>\s*([^<\s]+)\s*</OP>")
BP_RE = re.compile(r"<BasePointerName[^>]*>\s*([^<\s]+)\s*</BasePointerName>")
# <Output> comes in two shapes: with and without the NPB attribute
#   <Output idx="12" nextiter="0" NPB="0" type="P"/>
#   <Output idx="1"  nextiter="0" type="I1"/>
OUT_RE = re.compile(r"<Output\s+([^/>]*)/?>")
DFG_COUNT_RE = re.compile(r"<DFG\s+count\s*=\s*\"(\d+)\"")


class Node(object):
    __slots__ = ("idx", "op", "const", "bp", "asap", "alap", "outs")

    def __init__(self, idx, op, const, bp, asap, alap):
        self.idx = idx
        self.op = op
        self.const = const
        self.bp = bp
        self.asap = asap
        self.alap = alap
        self.outs = []  # (child_idx, nextiter, npb, type)


def parse_dfg(path):
    with open(path, "r", errors="replace") as fh:
        text = fh.read()
    nodes = {}
    # split on <Node ...> so each chunk owns its own <Outputs>
    starts = [m.start() for m in NODE_RE.finditer(text)]
    if not starts:
        raise SystemExit("no <Node> found in %s" % path)
    for i, s in enumerate(starts):
        head_end = text.index(">", s) + 1
        head = text[s:head_end]
        body = text[head_end: starts[i + 1] if i + 1 < len(starts) else len(text)]
        attrs = dict(ATTR_RE.findall(head))
        idx = int(attrs.get("idx", -1))
        op_m = OP_RE.search(body)
        op = op_m.group(1) if op_m else "NOP"
        bp_m = BP_RE.search(body)
        n = Node(
            idx,
            op,
            int(attrs.get("CONST", "0") or 0),
            bp_m.group(1) if bp_m else "",
            int(attrs.get("ASAP", "0") or 0),
            int(attrs.get("ALAP", "0") or 0),
        )
        for m in OUT_RE.finditer(body):
            oa = dict(ATTR_RE.findall(m.group(1)))
            if "idx" not in oa:
                continue
            n.outs.append(
                (
                    int(oa["idx"]),
                    int(oa.get("nextiter", "0") or 0),
                    int(oa.get("NPB", "0") or 0),
                    oa.get("type", "I1"),
                )
            )
        nodes[idx] = n
    return nodes


def parse_arch(path):
    with open(path, "r") as fh:
        raw = json.load(fh)
    arch = raw.get("ARCH", raw)
    grid = None
    for sub in arch.get("CGRA", {}).get("SUBMODS", []):
        if sub.get("PATTERN") == "GRID":
            grid = sub
            break
    if grid is None:
        raise SystemExit("no GRID submodule in %s" % path)
    xdim = int(grid["DIMS"]["X"])
    ydim = int(grid["DIMS"]["Y"])
    kind = {}
    for m in grid.get("MODS", []):
        kind[(int(m["X"]), int(m["Y"]))] = m["MOD"]

    alu = dict(arch.get("FU", {}).get("OPS", {}))
    mem = dict(arch.get("FU_MEM", {}).get("OPS", {}))

    # bank wiring: PE_MEM_X0_Y1.MEMPORT -> SPM_B0_WRAPPER_INS.MEMPORT_P1
    pe_bank = {}
    for key, targets in (arch.get("CGRA", {}).get("CONNECTIONS") or {}).items():
        if not key.startswith("PE_MEM_"):
            continue
        m = re.match(r"PE_MEM_X(\d+)_Y(\d+)", key)
        if not m:
            continue
        for t in targets:
            bm = re.match(r"SPM_B(\d+)_", t)
            if bm:
                pe_bank[(int(m.group(1)), int(m.group(2)))] = int(bm.group(1))

    # variable -> bank, from each wrapper's DATA_LAYOUT
    var_bank = {}
    for name, mod in arch.items():
        bm = re.match(r"SPM_B(\d+)_WRAPPER$", name)
        if not bm:
            continue
        bank = int(bm.group(1))
        layout = mod.get("DATA_LAYOUT") or {}
        if not layout:
            for sub in (mod.get("SUBMODS") or {}).get("SPM", []):
                layout = sub.get("DATA_LAYOUT") or layout
        for var in layout:
            var_bank[var] = bank

    return {
        "xdim": xdim,
        "ydim": ydim,
        "kind": kind,
        "alu": alu,
        "mem": mem,
        "pe_bank": pe_bank,
        "var_bank": var_bank,
    }


# PIN_LAT: absolute time of every node in the last solved placement
LAST_LAT = {}


def rec_min_ii(nodes, arch):
    """RecMinII: the tightest II any schedule could reach.

    A recurrence cycle with total latency `delay` and `dist` loop-carried
    iterations needs II >= ceil(delay / dist); a cycle with no loop-carried
    edge (dist == 0) needs II >= delay, because every hop round the cycle costs
    a cycle inside the same iteration.  Enumerating simple cycles is fine here:
    the DFGs in this repo have at most ~25 edges.
    """
    lat = {}
    for n in nodes.values():
        table = arch["mem"] if is_mem_op(n.op) else arch["alu"]
        lat[n.idx] = table.get(n.op, 1)

    best = 1
    stack = []
    onstack = set()

    def dfs(u):
        nonlocal best
        stack.append(u)
        onstack.add(u)
        for (v, nextiter, _npb, _t) in nodes[u].outs:
            if v not in nodes:
                continue
            if v in onstack:
                i = stack.index(v)
                cyc = stack[i:]
                delay = sum(lat[x] for x in cyc)
                dist = 0
                for a, b in zip(cyc, cyc[1:] + cyc[:1]):
                    for (w, ni, _p, _ty) in nodes[a].outs:
                        if w == b:
                            dist += ni
                            break
                need = delay if dist == 0 else -(-delay // dist)
                if need > best:
                    best = need
            else:
                dfs(v)
        stack.pop()
        onstack.discard(u)

    for u in nodes:
        dfs(u)
    return best


def build_and_solve(nodes, arch, ii, max_hops, time_limit, objective,
                    route_cycles_max=1, timing="bypass", forbidden=None,
                    select_coloc="exactly", det_time=0.0):
    """Solve placement + scheduling for one II.

    An edge u->v costs `L + d` cycles, where `L` is the operator latency and `d`
    is the number of cycles the route itself consumes.  `d` is 0 for a
    combinational transfer through the crossbars and 1 when the value has to
    pass a register.  `route_cycles_max` caps it; the default of 1 is what the
    mapper's own solutions use (measured over all 23 edges of array_add: the
    residual `(t_v - t_u - L) mod II` is always 0 or 1, regardless of distance).

    `timing` decides who owns the route latency:

    * ``"bypass"`` (HyCUBE, the default) -- a PE output reaches another PE
      through the crossbars without crossing a register, so ``d`` is free in
      ``{0, 1}`` and is *independent* of the hop count.  Measured on array_add:
      ``(hops, d)`` = ``{(0,0):7, (0,1):1, (1,0):5, (1,1):1, (2,0):4, (2,1):3,
      (3,0):2}`` -- three-hop edges do reach their consumer in the same cycle.
    * ``"register"`` -- the conventional CGRA where every PE output is
      registered once, so a route of ``h`` hops costs ``h`` cycles and a
      same-PE transfer still costs one: ``d == max(h, 1)``.
    """
    from ortools.sat.python import cp_model

    xdim, ydim = arch["xdim"], arch["ydim"]
    pes = [(x, y) for y in range(ydim) for x in range(xdim)]
    pe_index = {p: i for i, p in enumerate(pes)}
    n_pe = len(pes)

    # Admissible extra route delays, computed **per edge** because the bound
    # depends on the hop count:
    #   route_cycles_max < 0 (auto) -> d <= min(manhattan+1, II-1), plus the II-1
    #       wrap seen on multi-cycle memory ops (trmm).  This is the bound the
    #       module docstring always claimed; capping every edge at 1 made long
    #       edges (3..8 hops) infeasible on the bigger benchmarks.
    #   == 0 -> {0}   (combinational only)
    #   == 1 -> {0,1} (what the mapper's own solutions use on small kernels)
    #   >= 2 -> {0,1,II-1}
    #   timing == "register" -> exactly max(h,1)
    def delay_options(hh):
        # A zero-hop edge stays inside one PE.  HyCUBE has no combinational
        # path from FU0.DP0_T back to FU0.DP0_I1, so it must spend a cycle in
        # TREG; offering d == 0 there produced routes the mapper cannot build.
        if hh == 0 and timing != "register":
            opts = [d for d in _delay_options_raw(hh) if d != 0]
            return opts or [1]
        return _delay_options_raw(hh)

    def _delay_options_raw(hh):
        if timing == "register":
            return [max(hh, 1)]
        if route_cycles_max < 0:
            hi = min(hh + 1, ii - 1)
            d = list(range(0, hi + 1))
            if ii > 2 and (ii - 1) not in d:
                d.append(ii - 1)
            return d
        if route_cycles_max <= 0:
            return [0]
        if route_cycles_max == 1:
            return [0, 1]
        return sorted({0, 1, ii - 1})

    def supported(pe, op):
        kind = arch["kind"].get(pe, "PE")
        table = arch["mem"] if kind == "PE_MEM" else arch["alu"]
        return op in table

    def op_latency(pe, op):
        kind = arch["kind"].get(pe, "PE")
        table = arch["mem"] if kind == "PE_MEM" else arch["alu"]
        return table.get(op, 1)

    def hops(p, q):
        return abs(p[0] - q[0]) + abs(p[1] - q[1])

    def bank_ok(pe, node):
        if not is_mem_op(node.op):
            return True
        if arch["kind"].get(pe) != "PE_MEM":
            return False
        if not node.bp or not arch["var_bank"] or not arch["pe_bank"]:
            return True
        want = arch["var_bank"].get(node.bp)
        have = arch["pe_bank"].get(pe)
        if want is None or have is None:
            return True
        return want == have

    model = cp_model.CpModel()
    slots = [(p, t) for p in pes for t in range(ii)]
    slot_index = {s: i for i, s in enumerate(slots)}

    at = {}
    for n in nodes.values():
        for s in slots:
            v = model.NewBoolVar("a_%d_%d_%d_%d" % (n.idx, s[0][0], s[0][1], s[1]))
            at[(n.idx, s)] = v

    # placement legality is decided before solving, by fixing variables to 0
    for n in nodes.values():
        allowed = []
        for s in slots:
            if not supported(s[0], n.op) or not bank_ok(s[0], n):
                model.Add(at[(n.idx, s)] == 0)
            else:
                allowed.append(s)
        if not allowed:
            return None, "node %d (%s) has no legal PE" % (n.idx, n.op)
        model.Add(sum(at[(n.idx, s)] for s in allowed) == 1)

    for s in slots:
        model.Add(sum(at[(n.idx, s)] for n in nodes.values()) <= 1)

    # CEGIS: forbid placements that the routing model has already proven
    # unroutable.  Each entry is {node_idx: (x, y, t)} covering every node, and
    # the clause removes exactly that one point from the search space.
    for fb in forbidden or []:
        lits = []
        for n in nodes.values():
            if n.idx not in fb:
                continue
            x, y, t = fb[n.idx]
            # CEGIS_KEY: `at` is keyed by ((x, y), t); the old 3-tuple lookup
            # never matched, so every nogood clause was dropped and the CEGIS
            # loop in tools/ilp/cegis.py could never learn anything.
            if ((x, y), t) in slot_index:
                lits.append(at[(n.idx, ((x, y), t))].Not())
        if lits:
            model.AddBoolOr(lits)

    # channel placement into (pe, phase) integers
    pe_var, ph_var = {}, {}
    for n in nodes.values():
        pe_var[n.idx] = model.NewIntVar(0, n_pe - 1, "pe_%d" % n.idx)
        ph_var[n.idx] = model.NewIntVar(0, ii - 1, "ph_%d" % n.idx)
        model.Add(pe_var[n.idx] == sum(pe_index[s[0]] * at[(n.idx, s)] for s in slots))
        model.Add(ph_var[n.idx] == sum(s[1] * at[(n.idx, s)] for s in slots))

    # SELECTCOLOC: a SELECT reads two operands in one cycle, and the PE has one
    # local (ALU) path plus one network input register per direction.  If both
    # operands arrived through the network they would contend for the same
    # register, so the mapper always places exactly one data parent on the same
    # PE as the SELECT (measured on array_add/mac/fir/conv2/trmm: 6 SELECTs, all
    # of them with one local and one remote parent).  The predicate operand
    # (type "PS") is a separate channel and is excluded.
    #
    # This is a *placement* constraint, not a routing one: `d` (the route delay)
    # cannot distinguish "last hop inside the PE" from "last hop crossed a PE
    # boundary" -- mac's two SELECTs both use d in {0,1} with opposite layouts.
    rev_in = {}
    for _n in nodes.values():
        for (_v, _ni, _npb, _typ) in _n.outs:
            if _v in nodes:
                rev_in.setdefault(_v, []).append((_n.idx, _typ))
    n_selcoloc = 0
    if select_coloc != "off":
        for _n in nodes.values():
            if _n.op != "SELECT":
                continue
            _data = [(p, typ) for (p, typ) in rev_in.get(_n.idx, []) if typ != "PS"]
            if len(_data) != 2:
                continue
            _p1, _p2 = _data[0][0], _data[1][0]
            if _p1 == _p2:
                continue
            _co = []
            for _p in (_p1, _p2):
                _b = model.NewBoolVar("co_%d_%d" % (_n.idx, _p))
                model.Add(pe_var[_p] == pe_var[_n.idx]).OnlyEnforceIf(_b)
                model.Add(pe_var[_p] != pe_var[_n.idx]).OnlyEnforceIf(_b.Not())
                _co.append(_b)
            if select_coloc == "exactly":
                model.Add(_co[0] + _co[1] == 1)
            elif select_coloc == "atmost":
                model.Add(_co[0] + _co[1] <= 1)
            elif select_coloc == "atleast":
                model.Add(_co[0] + _co[1] >= 1)
            else:
                sys.exit("unknown select_coloc: %s" % select_coloc)
            n_selcoloc += 1

    # CONGESTION: placement-side proxies for the resources the real router runs
    # out of.  Every knob defaults to 0 (off) so earlier results reproduce.
    min_cols = int(os.environ.get("ILP_MIN_COLUMNS", "0"))
    max_per_pe = int(os.environ.get("ILP_MAX_PER_PE", "0"))
    out_excl = int(os.environ.get("ILP_OUT_EXCL", "0"))
    arrival_cap = int(os.environ.get("ILP_ARRIVAL_CAP", "0"))

    if min_cols > 0:
        # Force the placement off the memory column: the objective alone parks
        # everything at x in {0,1} because that is where the hops are cheapest.
        # (CP-SAT has no `%` on IntVar, so the column is a real variable.)
        col_ge = []
        for n in nodes.values():
            col = model.NewIntVar(0, xdim - 1, "col_%d" % n.idx)
            model.AddModuloEquality(col, pe_var[n.idx], xdim)
            b = model.NewBoolVar("colge_%d" % n.idx)
            model.Add(col >= min_cols).OnlyEnforceIf(b)
            model.Add(col <= min_cols - 1).OnlyEnforceIf(b.Not())
            col_ge.append(b)
        model.Add(sum(col_ge) >= 1)

    if max_per_pe > 0:
        for p in pes:
            here = [at[(n.idx, (p, t))] for n in nodes.values() for t in range(ii)]
            model.Add(sum(here) <= max_per_pe)

    if out_excl:
        # OUTPUT_PORT_EXCL: the emitter stores one forwarding code per
        # (PE, cycle, direction), and a resident op's result leaves through
        # FU0.DP0_T exactly at (phase + latency) % II.  Two operators on the
        # same PE whose output cycles coincide would share that port.
        for p in pes:
            for ot in range(ii):
                lits = [at[(n.idx, (p, (ot - op_latency(p, n.op)) % ii))]
                        for n in nodes.values()]
                model.AddAtMostOne(lits)

    if arrival_cap > 0:
        # ARRIVAL_CAP: a cross-PE value enters through one of the four input
        # crossbars, each carrying one value per cycle.  Same-PE edges use the
        # local ALU path and never touch them.
        for p in pes:
            for t in range(ii):
                arr = []
                for n in nodes.values():
                    for e_i, (v, _ni, _npb, _typ) in enumerate(n.outs):
                        if v not in nodes:
                            continue
                        rem = model.NewBoolVar("rem_%d_%d_%d" % (n.idx, v, e_i))
                        model.Add(pe_var[n.idx] != pe_var[v]).OnlyEnforceIf(rem)
                        model.Add(pe_var[n.idx] == pe_var[v]).OnlyEnforceIf(rem.Not())
                        b = model.NewBoolVar(
                            "arr_%d_%d_%d_%d_%d_%d" % (n.idx, v, e_i, p[0], p[1], t))
                        model.AddImplication(b, at[(v, (p, t))])
                        model.AddImplication(b, rem)
                        model.AddBoolOr(
                            [at[(v, (p, t))].Not(), rem.Not(), b])
                        arr.append(b)
                if arr:
                    model.Add(sum(arr) <= arrival_cap)

    # PLACE_BALANCE: absolute iteration index of every node, T = phase + II*k
    _bal = __import__("os").environ.get("ILP_BALANCE", "1") != "0"
    _bal_wrap = int(__import__("os").environ.get("ILP_MAX_WRAP", "2"))
    k_var = {}
    if _bal:
        for _n in nodes.values():
            k_var[_n.idx] = model.NewIntVar(0, 4 * len(nodes) + 4, "k_%d" % _n.idx)
    hop_vars = []
    delay_vars = []
    for n in nodes.values():
        for (v, nextiter, _npb, _t) in n.outs:
            if v not in nodes:
                continue
            child = nodes[v]
            h = model.NewIntVar(0, max_hops, "h_%d_%d" % (n.idx, v))
            hop_vars.append(h)
            # `d` is how many cycles the route itself consumes: a purely
            # combinational transfer costs 0, a transfer through a register
            # costs 1.  `route_cycles_max` == 1 restricts it to {0, 1}, which is
            # what the mapper's own solutions use; a value of 2 additionally
            # admits the `-1` wrap (II-1) that multi-cycle memory ops show on
            # trmm, where the consumer starts one phase before the producer's
            # declared latency.
            d = model.NewIntVar(0, ii - 1, "d_%d_%d" % (n.idx, v))
            delay_vars.append(d)
            tuples = []
            for pu in pes:
                if not supported(pu, n.op) or not bank_ok(pu, n):
                    continue
                for pv in pes:
                    if not supported(pv, child.op) or not bank_ok(pv, child):
                        continue
                    # The edge latency is the *source* operator's latency: the
                    # mapper advances the phase by the producer's latency
                    # (`int latency = parentFU->supportedOPs[node->op]` in
                    # PathFinderMapper::estimateRouting, where `dest` is the
                    # producer's datapath).  Measured against the mapper's own
                    # solutions this reading is exact on 23/23 array_add and
                    # 28/28 mac edges; the destination-latency reading misses.
                    lat = op_latency(pu, n.op)
                    hh = hops(pu, pv)
                    if hh > max_hops:
                        continue
                    for tu in range(ii):
                        # dd = extra cycles the route consumes: 0 for a purely
                        # combinational path, 1 when a register is crossed.
                        for dd in delay_options(hh):
                            # register-timed fabric: the route latency is
                            # fully determined by the hop count.
                            if timing == "register" and dd != max(hh, 1):
                                continue
                            tv = (tu + lat + dd + nextiter * ii) % ii
                            tuples.append(
                                (pe_index[pu], tu, pe_index[pv], tv, hh, dd, lat)
                            )
            if not tuples:
                return None, "edge %d->%d has no feasible (pe,phase) pair" % (n.idx, v)
            # PLACE_BALANCE: the producer latency is part of the tuple (it depends on the column)
            _lv = model.NewIntVar(0, 16, "l_%d_%d" % (n.idx, v))
            model.AddAllowedAssignments(
                [pe_var[n.idx], ph_var[n.idx], pe_var[v], ph_var[v], h, d, _lv],
                tuples,
            )
            if _bal and _t != "PS":
                _wv = model.NewIntVar(0, _bal_wrap, "w_%d_%d" % (n.idx, v))
                model.Add(ph_var[v] - ph_var[n.idx] - _lv - d
                          + ii * (k_var[v] - k_var[n.idx] + nextiter - _wv) == 0)

    # PLACE_STARTUP: sources fire in the first period; the loop gate closes
    # within one II.  See tools/ilp/patch_place_startup.py.
    if _bal and __import__("os").environ.get("ILP_STARTUP", "1") != "0":
        _has_in = set()
        for _n in nodes.values():
            for (_v, _ni, _npb, _ty) in _n.outs:
                if _v in nodes and _ty != "PS":
                    _has_in.add(_v)
        _srcs = sorted(_i for _i in nodes if _i not in _has_in)
        # START_PHASE: no source may start later than LOADB loopstart; phase
        # II-1 fires one period early.  See tools/ilp/patch_start_phase.py.
        _ld0 = [_i for _i in _srcs if (nodes[_i].bp or "") == "loopstart"
                and "LOAD" in nodes[_i].op]
        if _ld0:
            _early = {}
            for _s in _srcs:
                _b = model.NewBoolVar("early_%d" % _s)
                model.Add(ph_var[_s] == ii - 1).OnlyEnforceIf(_b)
                model.Add(ph_var[_s] != ii - 1).OnlyEnforceIf(_b.Not())
                _early[_s] = _b
            model.Add(k_var[_ld0[0]] == 1)
            for _s in _srcs:
                if _s != _ld0[0]:
                    model.Add(k_var[_s] + _early[_s] >= 1 + _early[_ld0[0]])
        else:
            for _s in _srcs:
                model.Add(k_var[_s] == 0)
        _ld = [_i for _i in sorted(nodes) if (nodes[_i].bp or "") == "loopstart"
               and "LOAD" in nodes[_i].op]
        _st = [_i for _i in sorted(nodes) if (nodes[_i].bp or "") == "loopstart"
               and "STORE" in nodes[_i].op]
        if _ld and _st:
            _gate = (ph_var[_st[0]] + ii * k_var[_st[0]]) - (ph_var[_ld[0]] + ii * k_var[_ld[0]])
            model.Add(_gate >= 1)
            model.Add(_gate <= ii - 1)

    # Wire pressure first (hops), then route cycles -- both are proxies for how
    # hard this placement will be for the real router.
    terms = [10 * h for h in hop_vars] + [d for d in delay_vars]
    # CONG_COST: soft congestion terms.  The objective used to be sum(hops)
    # only, which drives every operator into the columns next to the memory
    # banks; the router then cannot find collision-free paths at the physical
    # port capacity.  These two penalties make the placement pay for crowding
    # instead of forbidding it with a blunt switch.
    _cong_w = int(round(float(os.environ.get("ILP_CONG_WEIGHT", "0")) * 10))
    _arr_w = int(round(float(os.environ.get("ILP_ARR_WEIGHT", "0")) * 10))
    _arr_budget = int(os.environ.get("ILP_ARR_BUDGET", "2"))
    _cong_cols = []
    if _cong_w > 0:
        for _c in range(xdim):
            _here = [at[(n.idx, (p, t))] for n in nodes.values()
                     for p in pes if p[0] == _c for t in range(ii)]
            if not _here:
                continue
            _cl = model.NewIntVar(0, len(nodes), "cl_%d" % _c)
            model.Add(_cl == sum(_here))
            _sq = model.NewIntVar(0, len(nodes) * len(nodes), "clsq_%d" % _c)
            model.AddMultiplicationEquality(_sq, [_cl, _cl])
            terms.append(_cong_w * _sq)
            _cong_cols.append((_c, _cl))
    if _arr_w > 0:
        for _p in pes:
            for _t in range(ii):
                _arr = []
                for _n in nodes.values():
                    for _ei, (_v, _ni, _npb, _typ) in enumerate(_n.outs):
                        if _v not in nodes:
                            continue
                        _rem = model.NewBoolVar(
                            "arem_%d_%d_%d_%d_%d_%d"
                            % (_n.idx, _v, _ei, _p[0], _p[1], _t))
                        model.Add(pe_var[_n.idx] != pe_var[_v]).OnlyEnforceIf(_rem)
                        model.Add(pe_var[_n.idx] == pe_var[_v]).OnlyEnforceIf(_rem.Not())
                        _b = model.NewBoolVar(
                            "acnt_%d_%d_%d_%d_%d_%d"
                            % (_n.idx, _v, _ei, _p[0], _p[1], _t))
                        model.AddImplication(_b, at[(_v, (_p, _t))])
                        model.AddImplication(_b, _rem)
                        model.AddBoolOr([at[(_v, (_p, _t))].Not(), _rem.Not(), _b])
                        _arr.append(_b)
                if not _arr:
                    continue
                _over = model.NewIntVar(0, len(_arr), "aov_%d_%d_%d_%d" % (_p[0], _p[1], _t, len(_arr)))
                model.Add(_over >= sum(_arr) - _arr_budget)
                terms.append(_arr_w * _over)
    if os.environ.get("ILP_CONG_DEBUG"):
        print("CONGDBG xdim=%d pes=%d terms=%d cong_w=%d arr_w=%d objective=%s"
              % (xdim, len(pes), len(terms), _cong_w, _arr_w, objective), flush=True)
    if objective == "hops" and terms:
        model.Minimize(sum(terms))
    elif objective == "balance":
        pass  # pure feasibility

    solver = cp_model.CpSolver()
    # Only one stop condition may be in effect.  With both a wall limit and a
    # deterministic budget, whichever fires first wins, and under load the wall
    # one does -- two identical runs then return different placements, which
    # makes the evolutionary search compare noise.  Any wall limit must come
    # from outside (harness kills the child); here det_time decides alone.
    if not (det_time and det_time > 0):
        solver.parameters.max_time_in_seconds = time_limit
    # DETTIME: a reproducible stop condition.  or-tools needs BOTH the
    # interleaving flag and a fixed worker count for this to hold.
    if det_time and det_time > 0:
        solver.parameters.max_deterministic_time = float(det_time)
        solver.parameters.interleave_search = os.environ.get("CP_SAT_INTERLEAVE", "1") != "0"
    # CDETERM: reproducible runs (see tools/patches/patch_deterministic.py)
    solver.parameters.num_search_workers = int(os.environ.get("CP_SAT_THREADS", "8"))
    solver.parameters.random_seed = int(os.environ.get("CP_SAT_SEED", "0"))
    # PROGRESS: see tools/ilp/progress.py
    _prec = None
    if os.environ.get("ILP_PROGRESS"):
        import progress as _progress
        _prec = _progress.Recorder(os.environ["ILP_PROGRESS"], "ilp_mapper II=%d" % ii,
                                   solver.parameters.num_search_workers,
                                   float(time_limit), model)
    status = (solver.Solve(model, _prec.callback(cp_model)) if _prec
              else solver.Solve(model))
    if _prec:
        _prec.finish(solver, solver.StatusName(status))
    # CONG_COST: report whether the penalties actually bind.
    if os.environ.get("ILP_CONG_DEBUG"):
        try:
            _ov = solver.ObjectiveValue() if status in (
                cp_model.OPTIMAL, cp_model.FEASIBLE) else float("nan")
            _loads = [(c, solver.Value(v)) for c, v in _cong_cols]
            print("CONGDBG solved status=%s objective=%s col_loads=%s"
                  % (status, _ov, _loads), flush=True)
        except Exception as _e:  # pragma: no cover - diagnostics only
            print("CONGDBG could not report: %r" % (_e,), flush=True)

    # RELAX: a timeout is not evidence that the placement cannot exist, and a
    # caller that treats it as one (bumping II) will never recover.  Keep the
    # two apart, and say which one it was.
    name = solver.StatusName(status)
    if status == cp_model.UNKNOWN:
        return None, "UNKNOWN (time limit %.1fs exhausted, not a proof)" % time_limit
    if status == cp_model.INFEASIBLE:
        return None, "INFEASIBLE"
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, "solver returned %s" % name

    pins = {}
    for n in nodes.values():
        pe = pes[solver.Value(pe_var[n.idx])]
        pins[n.idx] = (pe[0], pe[1], solver.Value(ph_var[n.idx]))
    # PIN_LAT: the absolute time the balance constraints solved for, T = t + II*k
    LAST_LAT.clear()
    if k_var:
        for n in nodes.values():
            LAST_LAT[n.idx] = pins[n.idx][2] + ii * solver.Value(k_var[n.idx])
    total_hops = sum(solver.Value(h) for h in hop_vars)
    total_delay = sum(solver.Value(d) for d in delay_vars)
    return pins, "%s %-9s hops=%-3d route_cycles=%-3d selcoloc=%d wall=%.2fs" % (
        timing,
        name,
        total_hops,
        total_delay,
        n_selcoloc,
        solver.WallTime(),
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dfg", required=True)
    ap.add_argument("--arch", required=True)
    ap.add_argument("--ii", type=int, default=0, help="0 = start from RecMinII")
    ap.add_argument("--max-ii", type=int, default=32)
    ap.add_argument("--hops", type=int, default=4)
    ap.add_argument("--route-cycles", type=int, default=-1,
                    help="max cycles the route itself may consume; -1 (default) = "
                         "auto, d <= min(manhattan+1, II-1); 0 = combinational only")
    ap.add_argument("--time-limit", type=float, default=60.0)
    ap.add_argument("--det-time", type=float, default=0.0,
                    help="deterministic time budget per solve (0 = use --time-limit);"
                         " with a fixed thread count the result is reproducible")
    ap.add_argument("--objective", choices=("hops", "balance"), default="hops")
    ap.add_argument("--timing", choices=("bypass", "register"), default="bypass",
                    help="bypass = combinational PE output (HyCUBE); "
                         "register = one register per hop (conventional CGRA)")
    ap.add_argument("--select-coloc",
                    choices=("exactly", "atmost", "atleast", "off"),
                    default="exactly",
                    help="SELECT operand co-location: 'exactly' (default) forces "
                         "one data parent onto the SELECT's own PE, which is what "
                         "the HyCUBE PE can feed through its local ALU path")
    ap.add_argument("--spatial", action="store_true",
                    help="write t=-1 so the mapper keeps phase ownership")
    # RELAX: which heuristic constraints may be relaxed when the model is
    # unsatisfiable.  "none" keeps the old behaviour.
    ap.add_argument("--relax", choices=("none", "auto"), default="none",
                    help="auto = when INFEASIBLE, retry with the heuristic rules "
                         "relaxed in order (SELECT co-location, then the hop cap) "
                         "and report which one was needed.  Physical rules "
                         "(operator support, bank, one op per PE per cycle) are "
                         "never relaxed.")
    ap.add_argument("-o", "--out", default="pins.txt")
    args = ap.parse_args(argv)

    nodes = parse_dfg(args.dfg)
    arch = parse_arch(args.arch)
    rmin = rec_min_ii(nodes, arch)
    start = args.ii if args.ii > 0 else rmin
    print("dfg: %d node(s), RecMinII = %d, start II = %d" % (len(nodes), rmin, start))

    # RELAX: the ladder.  Order matters: dropping SELECT co-location from
    # "exactly" to "atleast" only loses the guarantee that the second operand
    # arrives through the network, raising the hop cap only admits longer wires,
    # and turning co-location off altogether is the last resort.  Each step says
    # what it costs, so a solution that needed step 2 is never mistaken for one
    # that the model produced unaided.
    def relax_plan():
        base = [("base", args.hops, args.select_coloc)]
        if args.relax == "none":
            return base
        return base + [
            ("select:atleast", args.hops, "atleast"),
            ("select:off", args.hops, "off"),
            ("hops:+2", args.hops + 2, args.select_coloc),
            ("select:off+hops:+2", args.hops + 2, "off"),
        ]

    for ii in range(start, args.max_ii + 1):
        tries = []
        pins = None
        info = ""
        for label, hops, scoloc in relax_plan():
            pins, info = build_and_solve(nodes, arch, ii, hops,
                                         args.time_limit, args.objective,
                                         args.route_cycles, args.timing,
                                         select_coloc=scoloc,
                                         det_time=args.det_time)
            tries.append((label, info))
            if pins is not None or info.startswith("UNKNOWN"):
                break
        if pins is None:
            print("II = %-2d  FAILED  %s" % (
                ii, "  ".join("[%s] %s" % (l, i) for (l, i) in tries)))
            if info.startswith("UNKNOWN"):
                print("         the time limit ran out, so this II is unproven, "
                      "not impossible: raise --time-limit before raising --max-ii")
            continue
        extra = "" if len(tries) == 1 else "  relaxed=%s" % tries[-1][0]
        print("II = %-2d  %s%s" % (ii, info, extra))
        with_lat = (not args.spatial) and all(idx in LAST_LAT for idx in pins)
        lines = ["# node x y t%s   (t<0 = spatial only)" % (" lat" if with_lat else ""),
                 "# relaxed=%s" % tries[-1][0]]
        for idx in sorted(pins):
            x, y, t = pins[idx]
            row = "%d %d %d %d" % (idx, x, y, -1 if args.spatial else t)
            if with_lat:
                row += " %d" % LAST_LAT[idx]
            lines.append(row)
        with open(args.out, "w") as fh:
            fh.write("\n".join(lines) + "\n")
        print("wrote %d pin(s) to %s" % (len(pins), args.out))
        return 0

    print("no feasible placement up to II = %d" % args.max_ii)
    return 1


if __name__ == "__main__":
    sys.exit(main())
