#!/usr/bin/env python3
"""Does the loop start exactly once?  (start-up validity of a balanced mapping)

balance_check gives an absolute time T(n) = t(n) + II*k(n) per node.  That is a
steady-state statement.  The hardware starts cold: every source node (constant,
LOADB loopstart) fires in the very first period, whatever k the schedule gave
it.  Let e(n) be the first schedule-iteration in which n produces a valid value:

  source            e = -k(n)                 (it really fires in period 0)
  SELECT            e = min over data inputs  (either operand is enough)
  anything else     e = max over inputs of e(u) + nextiter(u->v)

The loop is opened by LOADB loopstart (L) and closed by STOREB loopstart (S).
L reads 1 in every period until the first valid S lands, so

  real gate = T(S) + II*e(S) - T(L) - II*e(L)      must be < II

otherwise the loop is entered twice and SELECT sees both operands valid
(CGRATile.cpp: assert(!(I1isvalid && I2isvalid))).  And every body node must be
valid in the opening iteration e(L); a node that starts later drops the first
iteration (wrong values) or starves the recurrence (the simulation hangs).

usage: startup_check.py <kernel | solution.json | glob> ...
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
sys.path.insert(0, HERE)
from sol import adapt, schema  # noqa: E402
import balance_check  # noqa: E402

INF = 10 ** 6


def read_dfg(path):
    s = open(path).read()
    ops, bps, edges = {}, {}, []
    starts = [m for m in re.finditer(r"<Node\s+([^>]*)>", s)]
    for i, m in enumerate(starts):
        idx = int(re.search(r'idx="(\d+)"', m.group(1)).group(1))
        end = starts[i + 1].start() if i + 1 < len(starts) else len(s)
        blk = s[m.end():end]
        op = re.search(r"<OP>\s*([^<\s]+)", blk)
        bp = re.search(r"<BasePointerName[^>]*>([^<]*)", blk)
        ops[idx] = op.group(1) if op else "?"
        bps[idx] = bp.group(1).strip() if bp else ""
        outs = re.search(r"<Outputs>(.*?)</Outputs>", blk, re.S)
        for o in re.finditer(r"<Output\s+([^>]*?)/?>", outs.group(1) if outs else ""):
            a = o.group(1)
            d = int(re.search(r'idx="(\d+)"', a).group(1))
            ni = re.search(r'nextiter="(\d+)"', a)
            ty = re.search(r'type="([^"]*)"', a)
            edges.append((idx, d, ty.group(1) if ty else "", int(ni.group(1)) if ni else 0))
    return ops, bps, edges


def analyse(sol, kdir):
    ii = sol.ii
    T, bad, pbad = balance_check.potentials(sol, kdir)
    ops, bps, edges = read_dfg(os.path.join(kdir, "dfg.xml"))
    ins = {}
    for (u, v, ty, ni) in edges:
        if ty == "PS" or u not in T or v not in T:
            continue
        ins.setdefault(v, []).append((u, ni))
    srcs = [n for n in T if n not in ins]
    e = dict((n, INF) for n in T)
    for n in srcs:
        e[n] = -(T[n] // ii)
    for _ in range(4 * len(T) + 8):
        changed = False
        for v, lst in ins.items():
            vals = [e[u] + ni if e[u] < INF else INF for (u, ni) in lst]
            new = min(vals) if ops.get(v) == "SELECT" else max(vals)
            if new != e[v]:
                e[v] = new
                changed = True
        if not changed:
            break
    L = [n for n in T if bps.get(n) == "loopstart" and "LOAD" in ops.get(n, "")]
    S = [n for n in T if bps.get(n) == "loopstart" and "STORE" in ops.get(n, "")]
    res = {"ii": ii, "balanced": not bad and not pbad, "gate": None, "real_gate": None,
           "late": [], "never": [], "src_k": {}}
    if not L or not S:
        return res
    l, st = L[0], S[0]
    base = min(T[n] // ii for n in srcs)
    res["src_k"] = dict((n, T[n] // ii - base) for n in srcs)
    res["L"] = l
    res["gate"] = T[st] - T[l]
    if e[st] < INF:
        res["real_gate"] = T[st] + ii * e[st] - T[l] - ii * e[l]
    j0 = e[l]
    for n in sorted(T):
        if e[n] >= INF:
            res["never"].append(n)
        elif e[n] > j0 and n not in srcs:
            res["late"].append((n, e[n] - j0))
    return res


def verdict_of(path):
    rows = re.sub(r"\.(route|place)\.solution\.json$", ".rows.json", path)
    if not os.path.exists(rows):
        return ""
    for row in json.load(open(rows)):
        if row.get("routing") == "MRRG":
            if row.get("ok"):
                return "PASS"
            if row.get("matches") is not None:
                return "%s/%s" % (row.get("matches"), row.get("mismatches"))
            err = row.get("error") or ""
            if "I1isvalid" in err or "Assertion" in err or "hycube_simulator" in err:
                return "sim assert"
            return (row.get("eval_stage") or "?") + " " + err[:22]
    return ""


def main():
    files = []
    for a in sys.argv[1:]:
        files.extend(sorted(glob.glob(a)) if any(c in a for c in "*?") else [a])
    print("%-36s %-3s %-4s %-5s %-5s %-9s %-22s %-14s %s" % (
        "solution", "II", "bal", "gate", "real", "predict", "late nodes (+iters)", "L:k / src k", "recorded"))
    for a in files:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            kdir = os.path.join("out", sol.kernel)
            name = os.path.basename(a).replace(".solution.json", "")
            ver = verdict_of(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
            ver = ""
        r = analyse(sol, kdir)
        pred = "ok"
        if r["real_gate"] is None:
            pred = "?"
        elif r["real_gate"] >= r["ii"]:
            pred = "2x entry"
        elif r["late"] or r["never"]:
            pred = "late"
        late = " ".join("%d:+%d" % x for x in r["late"][:4]) or "-"
        sk = "%s:%s | %s" % (r.get("L", "-"), r["src_k"].get(r.get("L"), "-"),
                             " ".join("%d:%d" % (n, k) for n, k in sorted(r["src_k"].items()) if k)[:20])
        print("%-36s %-3d %-4s %-5s %-5s %-9s %-22s %-14s %s" % (
            name[:36], r["ii"], "yes" if r["balanced"] else "NO", r["gate"], r["real_gate"],
            pred, late[:22], sk[:30], ver))


if __name__ == "__main__":
    main()
