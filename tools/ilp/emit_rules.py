#!/usr/bin/env python3
"""Static check of a routed solution against the rules the emitter relies on.

printHyCUBEBinary never sees a route.  It sees ports, each remembering one DFG
node, and infers every configuration bit from node identity:

  reg write   <R>_we = 1      iff  <R>_RO.node == <DIR>_I.node
  treg write  treg_we = 1     iff  TREG_RO.node == FU0.DP0_T.node
  bypass      <DIR> direct    iff  <DIR>_I.node == <DIR>_XBARI.node (same lat),
                                   and then asserts <R>_RI.node != that node

A route is only emitted faithfully if those inferences come out the way the
route meant them.  Per producer p (all times relative to p's output):

  U   one wire, one time: p reaches a (PE, phase, port) at one delay only.
      Two delays (they differ by k*II) are two loop iterations on one wire.
  H   hold vs. rewrite: p is held in a direction register at phase t
      (<R>_RI -> <R>_RO) while p is also on that direction's input <DIR>_I at
      phase t.  The emitter sets write-enable and the held value is lost.
  T   same for TREG: held at phase t while FU0.DP0_T carries p at phase t,
      i.e. a hold that spans the producer's own output phase.
  B   bypass vs. register: p goes <DIR>_I -> <DIR>_XBARI directly at phase t
      while p also sits on <R>_RI at phase t.  The emitter asserts.

usage: emit_rules.py <kernel | solution.json> ...   [-v]
"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
from sol import adapt, schema  # noqa: E402

DIRS = {"NORTH": "NR", "EAST": "ER", "WEST": "WR", "SOUTH": "SR"}


def walk(path, ii):
    """Yield (x, y, phase, port, delay) with delay = register steps so far."""
    d = 0
    prev = None
    for st in path:
        x, y, t, port = st[0], st[1], st[2] % ii, st[3]
        if prev is not None and (t - prev) % ii == 1:
            d += 1
        prev = t
        yield x, y, t, port, d


def check(sol):
    ii = sol.ii
    seen = {}    # producer -> {(x,y,t,port): set(delay)}
    arcs = {}    # producer -> set(((x,y,t,port),(x,y,t,port)))
    for r in sol.routing:
        p = r["src"]
        steps = list(walk(r["path"], ii))
        for (x, y, t, port, d) in steps:
            seen.setdefault(p, {}).setdefault((x, y, t, port), set()).add(d)
        for a, b in zip(steps, steps[1:]):
            arcs.setdefault(p, set()).add((a[:4], b[:4]))
    out = {"U": [], "H": [], "T": [], "B": []}
    for p in sorted(seen):
        ports = seen[p]
        for key, ds in sorted(ports.items()):
            if len(ds) > 1:
                out["U"].append((p, key, sorted(ds)))
        for (u, v) in sorted(arcs.get(p, ())):
            if u[:2] != v[:2]:
                continue
            x, y = u[0], u[1]
            for dname, reg in DIRS.items():
                # hold in a direction register, same phase on both ends
                if u[3] == reg + "_RI" and v[3] == reg + "_RO" and u[2] == v[2]:
                    if (x, y, u[2], dname + "_I") in ports:
                        out["H"].append((p, (x, y, u[2], reg)))
                # direct bypass into the crossbar
                if u[3] == dname + "_I" and v[3] == dname + "_XBARI" and u[2] == v[2]:
                    if (x, y, u[2], reg + "_RI") in ports:
                        out["B"].append((p, (x, y, u[2], dname)))
            if u[3] == "TREG_RI" and v[3] == "TREG_RO" and u[2] == v[2]:
                if (x, y, u[2], "FU0.DP0_T") in ports:
                    out["T"].append((p, (x, y, u[2], "TREG")))
    return out


def verdict_of(path):
    """Recorded simulation verdict for a long-run solution, if any."""
    base = path.replace(".route.solution.json", "").replace(".place.solution.json", "")
    rows = base + ".rows.json"
    if not os.path.exists(rows):
        return ""
    try:
        data = json.load(open(rows))
    except Exception:
        return ""
    for row in data if isinstance(data, list) else data.get("rows", []):
        if row.get("routing") == "MRRG":
            if row.get("ok"):
                return "PASS %s/%s" % (row.get("matches"), row.get("mismatches"))
            if row.get("matches") is not None:
                return "%s/%s" % (row.get("matches"), row.get("mismatches"))
            return (row.get("eval_stage") or "?") + " " + (row.get("error") or "")[:28]
    return ""


def main():
    verbose = "-v" in sys.argv
    args = [a for a in sys.argv[1:] if a != "-v"]
    files = []
    for a in args:
        files.extend(sorted(glob.glob(a)) if any(c in a for c in "*?") else [a])
    print("%-44s %-3s %-5s %-3s %-3s %-3s %-3s  %s" % (
        "solution", "II", "edges", "U", "H", "T", "B", "recorded verdict"))
    total_bad = 0
    for a in files:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            name = os.path.basename(a).replace(".solution.json", "")
            ver = verdict_of(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
            ver = ""
        res = check(sol)
        n = sum(len(v) for v in res.values())
        total_bad += 1 if n else 0
        print("%-44s %-3d %-5d %-3d %-3d %-3d %-3d  %s" % (
            name[:44], sol.ii, len(sol.routing), len(res["U"]), len(res["H"]),
            len(res["T"]), len(res["B"]), ver))
        if verbose:
            for rule in "UHTB":
                for item in res[rule][:4]:
                    print("      %s %s" % (rule, item))
    print("%d of %d solution(s) break at least one rule" % (total_bad, len(files)))


if __name__ == "__main__":
    main()
