#!/usr/bin/env python3
"""Add the BALANCE constraint to mrrg_router: one absolute schedule for all edges.

A statically scheduled CGRA has no handshakes.  The phases (x, y, t) only say an
operand arrives at the right cycle modulo II; they do not say it belongs to the
right loop iteration.  For that, an absolute time T(n) = t(n) + II*k(n) must
exist with, for every routed edge u -> v,

    regs(u -> v) = T(v) + nextiter*II - T(u) - L(u)

so the per-edge "wrap" is not a free variable, it is a potential difference:
w(u -> v) = k(v) - k(u) + const.  Measured: all 15 native mappings satisfy this
(517 edges, 0 exceptions) and every router output that produced wrong values
violated it.

Two companion fixes, without which the constraint can be cheated:
  * a net may not hold one physical register for a whole II (the next
    iteration's value overwrites it); in the modulo graph that is a cycle, and a
    *detached* cycle used to satisfy the register budget without being on the
    path at all;
  * after solving, the registers on the extracted path must equal the registers
    the model paid for, otherwise the result is reported INVALID.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "ilp", "mrrg_router.py")

A0 = '    _freeze = _load_freeze(os.environ.get("MRRG_FREEZE_SOL"), ii)\n'
I0 = '    _all_specs = list(specs)  # BALANCE: frozen edges still constrain k()\n' + A0

A1 = "    # flow conservation, plus the cycle budget each edge must spend\n"
I1 = '''    # BALANCE: one absolute schedule.  k[n] counts whole II periods of node n.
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

''' + A1

A2 = ('        need = (dt - st) % ii\n'
      '        _wfix = (_wrap_file.get((sp["src"], sp["dst"]))\n')
I2 = ('''        _reg_vars[ei] = regs_here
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
            for _vs in _per_reg.values():
                if len(_vs) >= ii:
                    model.Add(sum(_vs) <= ii - 1)
''' + A2)

A3 = ('''                        if all_arcs.get((a, b)) == 1),
        })
    if _freeze:
''')
I3 = ('''                        if all_arcs.get((a, b)) == 1),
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
''')


def main():
    src = io.open(P, encoding="utf-8").read()
    if "# BALANCE: one absolute schedule" in src:
        print("already patched")
        return 0
    for anchor, insert in ((A0, I0), (A1, I1), (A2, I2), (A3, I3)):
        if src.count(anchor) != 1:
            print("anchor not unique (%d): %s" % (src.count(anchor), anchor.strip()[:60]))
            return 1
        src = src.replace(anchor, insert, 1)
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
