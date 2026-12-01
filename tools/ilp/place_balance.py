#!/usr/bin/env python3
"""Does a placement admit an absolute schedule at all?  (before any routing)

A placement fixes, for every node, a PE and a phase t(n) in [0, II).  A static
schedule needs absolute times T(n) = t(n) + II*k(n) such that every edge has a
non-negative number of register steps:

    T(v) + nextiter*II - T(u) - L(u) >= 0          L(u) = 2 in a PE_MEM column, else 1

Phases alone only say this holds modulo II.  Around a recurrence cycle the sum
of the left-hand sides is  II*(number of back edges) - sum of L - sum of regs,
so the cycle is implementable only if the periods its edges span, each
ceil((t(u) + L(u) - t(v)) / II), do not exceed its recurrence distance.  A
placer that reasons modulo II can satisfy every edge and still stretch a
distance-1 recurrence over two periods; the mapping then runs two interleaved
copies of the loop.

This is a system of difference constraints on k; a positive cycle means the
placement is not schedulable at this II.  PS edges are skipped (never routed).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402

OUT_RE = re.compile(r"<Output\s+([^>]*?)/?>")


def dfg_edges(path):
    s = open(path).read()
    edges = []
    for m in re.finditer(r"<Node\s+([^>]*)>(.*?)(?=<Node|</DFG)", s, re.S):
        u = int(re.search(r'idx="(\d+)"', m.group(1)).group(1))
        for o in OUT_RE.finditer(m.group(2)):
            a = o.group(1)
            v = int(re.search(r'idx="(\d+)"', a).group(1))
            ni = re.search(r'nextiter="(\d+)"', a)
            ty = re.search(r'type="(\w+)"', a)
            edges.append((u, v, int(ni.group(1)) if ni else 0, ty.group(1) if ty else ""))
    return edges


def mem_pes(arch_path):
    a = json.load(open(arch_path))["ARCH"]
    out = set()
    for sm in a["CGRA"]["SUBMODS"]:
        if isinstance(sm, dict) and sm.get("PATTERN") == "GRID":
            for m in sm["MODS"]:
                if m.get("MOD") == "PE_MEM":
                    out.add((int(m["X"]), int(m["Y"])))
    return out


def check(slots, ii, edges, mems):
    """slots {node: (x,y,t)} -> (ok, k, worst_cycle)"""
    cons = []  # k[v] - k[u] >= w
    for u, v, ni, ty in edges:
        if ty == "PS" or u not in slots or v not in slots:
            continue
        xu, yu, tu = slots[u]
        tv = slots[v][2]
        lat = 2 if (xu, yu) in mems else 1
        need = tu + lat - ni * ii - tv            # II*(k[v]-k[u]) >= need
        w = -((-need) // ii)                      # ceil(need / ii)
        cons.append((u, v, w, w + ni, ni))        # w + ni = periods this edge spans
    k = dict((n, 0) for n in slots)
    pred = {}
    last = None
    for _ in range(len(slots) + 1):
        last = None
        for u, v, w, lat, ni in cons:
            if k[u] + w > k[v]:
                k[v] = k[u] + w
                pred[v] = (u, lat, ni)
                last = v
        if last is None:
            return True, k, None
    n = last
    for _ in range(len(slots)):
        n = pred[n][0]
    cyc, lat_sum, back = [n], 0, 0
    c = n
    while True:
        u, lat, ni = pred[c]
        lat_sum += lat
        back += ni
        cyc.append(u)
        c = u
        if c == n:
            break
    cyc.reverse()
    return False, k, (cyc, lat_sum, back)


def main():
    print("%-34s %-3s %-12s %s" % ("placement", "II", "schedulable", "offending recurrence"))
    bad = 0
    for a in sys.argv[1:]:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            kdir = os.path.join("out", sol.kernel)
            name = a[-34:]
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
        slots = sol.slots()
        if any(t < 0 for (_, _, t) in slots.values()):
            print("%-34s %-3d %-12s" % (name, sol.ii, "L0: no phase"))
            continue
        ok, k, cyc = check(slots, sol.ii, dfg_edges(os.path.join(kdir, "dfg.xml")),
                           mem_pes(os.path.join(kdir, "arch.json")))
        det = ""
        if not ok:
            bad += 1
            nodes, lat_sum, back = cyc
            det = "%s  spans %d period(s), recurrence distance %d" % (
                ">".join(str(n) for n in nodes), lat_sum, back)
        print("%-34s %-3d %-12s %s" % (name, sol.ii, "yes" if ok else "NO", det[:110]))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
