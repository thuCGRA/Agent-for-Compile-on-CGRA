#!/usr/bin/env python3
"""Where does the absolute schedule start?  (start-up and drain of a balanced mapping)

balance_check proves an absolute time T(n) = t(n) + II*k(n) exists.  That fixes
k only up to what the edges say, and the edges say nothing about three things
the hardware does care about:

  sources   a node without data inputs (constant, LOADB loopstart) starts
            producing at cycle t(n) of the very first period: k = 0, always.
            If the router makes a consumer wait for "iteration -1" of a source,
            the consumer's first firing slips by a whole iteration.
  gate      STOREB loopstart of iteration i must land before LOADB loopstart
            of iteration i+1 reads it.
  drain     the simulator stops when STOREB loopend lands; data stores that
            are scheduled after it never happen.

This tool prints those quantities so they can be compared between mappings
that simulate correctly and mappings that do not.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
sys.path.insert(0, HERE)
from sol import adapt, schema  # noqa: E402
from ilp import wrap_info  # noqa: E402
import balance_check  # noqa: E402


def node_info(dfg_path):
    s = open(dfg_path).read()
    info = {}
    for m in re.finditer(r"<Node\s+([^>]*)>(.*?)(?=<Node|</DFG)", s, re.S):
        idx = int(re.search(r'idx="(\d+)"', m.group(1)).group(1))
        op = re.search(r"<OP>\s*([^<\s]+)", m.group(2))
        bp = re.search(r"<BasePointerName[^>]*>([^<]*)", m.group(2))
        info[idx] = (op.group(1) if op else "?", bp.group(1).strip() if bp else "")
    return info


def analyse(sol, kdir):
    ii = sol.ii
    T, bad, pbad = balance_check.potentials(sol, kdir)
    slots = sol.slots()
    info = node_info(os.path.join(kdir, "dfg.xml"))
    has_in = set(r["dst"] for r in sol.routing)
    srcs = sorted(n for n in T if n not in has_in)
    base = min(T[n] // ii for n in srcs) if srcs else 0
    ksrc = dict((n, T[n] // ii - base) for n in srcs)
    ls_load = [n for n in T if info.get(n, ("", ""))[1] == "loopstart" and "LOAD" in info[n][0]]
    ls_store = [n for n in T if info.get(n, ("", ""))[1] == "loopstart" and "STORE" in info[n][0]]
    le_store = [n for n in T if info.get(n, ("", ""))[1] == "loopend" and "STORE" in info[n][0]]
    data_store = [n for n in T if "STORE" in info.get(n, ("", ""))[0]
                  and info[n][1] not in ("loopstart", "loopend")]
    gate = (T[ls_store[0]] - T[ls_load[0]]) if ls_load and ls_store else None
    drain = [T[le_store[0]] - T[n] for n in data_store] if le_store else []
    return {"balanced": not bad and not pbad, "ksrc": ksrc, "gate": gate,
            "drain": drain, "ii": ii}


def main():
    print("%-26s %-3s %-4s %-30s %-6s %s" % (
        "solution", "II", "bal", "k of sources (rel. to earliest)", "gate", "drain = T(loopend) - T(data store)"))
    for a in sys.argv[1:]:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            kdir = os.path.join("out", sol.kernel)
            name = os.path.basename(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
        r = analyse(sol, kdir)
        ks = " ".join("%d:%d" % (n, k) for n, k in sorted(r["ksrc"].items()) if k) or "all 0"
        print("%-26s %-3d %-4s %-30s %-6s %s" % (
            name[:26], r["ii"], "yes" if r["balanced"] else "NO",
            ("%d src, " % len(r["ksrc"])) + ks[:20],
            "-" if r["gate"] is None else r["gate"],
            " ".join(str(d) for d in r["drain"][:6]) or "-"))


if __name__ == "__main__":
    main()
