#!/usr/bin/env python3
"""Is a routed mapping consistent with ONE absolute schedule?

A statically scheduled CGRA has no handshakes: a consumer fires every II cycles
and takes whatever is on its operand ports.  The phases (x, y, t) only say that
each operand arrives at the right cycle *modulo II*.  For the operands to belong
to the same loop iteration there must exist an absolute time T(n) per node with

    T(n) = t(n)  (mod II)
    delay(u -> v) = T(v) + nextiter*II - (T(u) + L(u))      for every routed edge

where delay is the number of register steps on the route and L(u) is the op
latency of u on the PE it sits on.  This tool tries to build such a T by walking
the edges; every edge that contradicts the potentials already fixed is an edge
whose value arrives a whole number of iterations early or late.
"""
import json
import os
import sys
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402
from ilp import wrap_info  # noqa: E402


def edge_delay(path, ii):
    return sum(1 for k in range(1, len(path))
               if (path[k][2] - path[k - 1][2]) % ii == 1)


def potentials(sol, kdir):
    """Return (T, bad) where bad lists edges off by a non-zero number of II."""
    ii = sol.ii
    slots = sol.slots()
    edges = wrap_info.dfg_edges(os.path.join(kdir, "dfg.xml"))
    mem = wrap_info.mem_pes(os.path.join(kdir, "arch.json"))
    cons = []           # (u, v, T_v - T_u)
    for r in sol.routing:
        u, v = r["src"], r["dst"]
        ni = edges.get((u, v), (0, ""))[0]
        lat = 2 if (slots[u][0], slots[u][1]) in mem else 1
        cons.append((u, v, edge_delay(r["path"], ii) + lat - ni * ii))
    adj = {}
    for i, (u, v, w) in enumerate(cons):
        adj.setdefault(u, []).append((v, w, i))
        adj.setdefault(v, []).append((u, -w, i))
    T, bad, used = {}, [], set()
    for root in sorted(adj):
        if root in T:
            continue
        T[root] = slots[root][2]
        dq = deque([root])
        while dq:
            a = dq.popleft()
            for (b, w, i) in adj[a]:
                if i in used:
                    continue
                used.add(i)
                if b not in T:
                    T[b] = T[a] + w
                    dq.append(b)
                elif T[b] != T[a] + w:
                    u, v, w0 = cons[i]
                    # how many cycles later than the schedule the value arrives
                    bad.append((u, v, T[u] + w0 - T[v], ii))
    # shift every component so the smallest T is non-negative and keeps its phase
    lo = min(T.values()) if T else 0
    if lo < 0:
        k = (-lo + ii - 1) // ii
        for n in T:
            T[n] += k * ii
    phase_bad = [n for n in T if T[n] % ii != slots[n][2] % ii]
    return T, bad, phase_bad


def main():
    args = sys.argv[1:]
    print("%-28s %-3s %-5s %-10s %s" % ("solution", "II", "edges", "balanced", "edges off by k*II"))
    rc = 0
    for a in args:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            kdir = os.path.join("out", sol.kernel)
            name = os.path.basename(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
        T, bad, pbad = potentials(sol, kdir)
        det = " ".join("%d>%d(%+d iter)" % (u, v, off // ii if off % ii == 0 else 0)
                       if off % ii == 0 else "%d>%d(%+d cyc!)" % (u, v, off)
                       for (u, v, off, ii) in bad[:8])
        ok = not bad and not pbad
        if not ok:
            rc = 1
        print("%-28s %-3d %-5d %-10s %s" % (name[:28], sol.ii, len(sol.routing),
                                            "yes" if ok else "NO", det))
    return rc


if __name__ == "__main__":
    sys.exit(main())
