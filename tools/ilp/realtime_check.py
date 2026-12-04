#!/usr/bin/env python3
"""When does each node really fire for the first time?

The simulator does not start a period at phase 0.  A node placed at phase t
executes at PC = (t+2) mod II (1..II), and the run starts at PC = 1, so the
first executions happen in the order  t = II-1, 0, 1, ..., II-2:

    phase t      II-1   0    1   ...  II-2
    first kII      1    2    3   ...   II

A source (no data input: constants, LOADB loopstart) placed at phase II-1 thus
starts one whole period EARLIER than the absolute schedule T(n) = t + II*k
suggests.  With k taken from the balance potentials, the first iteration a
source really fires in is

    e(source) = (-1 if t == II-1 else 0) - k(source)

and for every other node e(n) = max over its forward inputs (SELECT: min).
The loop gate is real only if measured with e:

    real gate = [T(S) + II*e(S)] - [T(L) + II*e(L)]
    L = LOADB loopstart, S = STOREB loopstart;  need 1 <= real gate <= II-1

Otherwise LOADB reads loopstart == 1 twice and the loop body is entered twice.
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


def dfg_info(path):
    s = open(path).read()
    st = list(re.finditer(r"<Node\s+([^>]*)>", s))
    ops, bps, edges = {}, {}, []
    for i, m in enumerate(st):
        idx = int(re.search(r'idx="(\d+)"', m.group(1)).group(1))
        end = st[i + 1].start() if i + 1 < len(st) else len(s)
        blk = s[m.end():end]
        op = re.search(r"<OP>\s*([^<\s]+)", blk)
        bp = re.search(r"<BasePointerName[^>]*>([^<]*)<", blk)
        ops[idx] = op.group(1) if op else "?"
        bps[idx] = bp.group(1).strip() if bp else ""
        for o in re.finditer(r'<Output\s+idx="(\d+)"\s+nextiter="(\d+)"(?:\s+NPB="\d+")?\s+type="(\w+)"', blk):
            edges.append((idx, int(o.group(1)), int(o.group(2)), o.group(3)))
    return ops, bps, edges


def analyse(sol, kdir):
    ii = sol.ii
    T, bad, pbad = balance_check.potentials(sol, kdir)
    ops, bps, edges = dfg_info(os.path.join(kdir, "dfg.xml"))
    slots = sol.slots()
    routed = set((r["src"], r["dst"]) for r in sol.routing)
    fwd = {}
    has_in = set()
    for (u, v, ni, typ) in edges:
        if (u, v) not in routed:
            continue
        has_in.add(v)
        if ni == 0:
            fwd.setdefault(v, []).append(u)
    base = (min(T.values()) // ii) * ii          # keep T congruent to the phase
    T = dict((n, v - base) for n, v in T.items())
    for n in T:
        assert (T[n] - slots[n][2]) % ii == 0, (n, T[n], slots[n])
    srcs = sorted(n for n in T if n not in has_in)
    # normalise k so that the earliest real start is iteration 0
    e = {}
    for n in srcs:
        t = slots[n][2]
        e[n] = (-1 if t == ii - 1 else 0) - (T[n] // ii)
    done = False
    order = sorted(T, key=lambda n: T[n])
    for _ in range(len(order) + 2):
        changed = False
        for n in order:
            if n in e and n in srcs:
                continue
            ins = [e[u] for u in fwd.get(n, []) if u in e]
            if not ins or len(ins) < len(fwd.get(n, [])):
                continue
            val = min(ins) if ops.get(n) == "SELECT" else max(ins)
            if e.get(n) != val:
                e[n] = val
                changed = True
        if not changed:
            break
    L = [n for n in T if bps.get(n) == "loopstart" and "LOAD" in ops.get(n, "")]
    S = [n for n in T if bps.get(n) == "loopstart" and "STORE" in ops.get(n, "")]
    out = {"ii": ii, "balanced": not bad and not pbad, "srcs": srcs,
           "src_e": dict((n, e[n]) for n in srcs), "gate": None, "real": None, "late": []}
    if L and S and S[0] in e:
        l, s_ = L[0], S[0]
        out["gate"] = T[s_] - T[l]
        out["real"] = (T[s_] + ii * e[s_]) - (T[l] + ii * e[l])
        out["late"] = sorted(n for n in e if e[n] > e[l] and n not in srcs)
    if out["real"] is None:
        out["predict"] = "?"
    elif not (1 <= out["real"] <= ii - 1):
        out["predict"] = "DOUBLE"
    elif out["late"]:
        out["predict"] = "late"
    else:
        out["predict"] = "ok"
    return out


def verdict_of(path):
    rows = path.replace(".route.solution.json", ".rows.json").replace(".place.solution.json", ".rows.json")
    if not os.path.exists(rows):
        return ""
    want = "MRRG" if ".route." in path else "PathFinder"
    try:
        for r in json.load(open(rows)):
            if r.get("routing") == want or (want == "PathFinder" and r.get("step") == "place"):
                if r.get("ok"):
                    return "PASS"
                if r.get("matches") not in (None, ""):
                    return "%s/%s" % (r.get("matches"), r.get("mismatches"))
                return (r.get("error") or r.get("eval_stage") or "")[:28]
    except Exception:
        pass
    return ""


def main():
    args = []
    for a in sys.argv[1:]:
        args.extend(sorted(glob.glob(a)) if any(c in a for c in "*?") else [a])
    print("%-44s %-3s %-4s %-5s %-5s %-7s %-22s %-10s %s" % (
        "solution", "II", "bal", "gate", "real", "predict", "source e (phase)", "late", "recorded"))
    for a in args:
        if a.endswith(".json"):
            sol = schema.Solution.load(a)
            if not sol.routing:
                continue
            kdir = os.path.join("out", sol.kernel)
            name = os.path.basename(a).replace(".solution.json", "")
            rec = verdict_of(a)
        else:
            kdir = a if os.path.isdir(a) else os.path.join("out", a)
            sol, _ = adapt.from_baseline(kdir)
            name = os.path.basename(kdir.rstrip("/")) + " (native)"
            rec = ""
        try:
            r = analyse(sol, kdir)
        except Exception as ex:  # noqa
            print("%-44s error: %s" % (name[:44], str(ex)[:60]))
            continue
        slots = sol.slots()
        se = " ".join("%d:%+d(t%d)" % (n, r["src_e"][n], slots[n][2]) for n in r["srcs"]
                      if r["src_e"][n] != 0 or slots[n][2] == sol.ii - 1) or "all 0"
        print("%-44s %-3d %-4s %-5s %-5s %-7s %-22s %-10s %s" % (
            name[:44], r["ii"], "yes" if r["balanced"] else "NO",
            "-" if r["gate"] is None else r["gate"], "-" if r["real"] is None else r["real"],
            r["predict"], se[:22], (",".join(str(n) for n in r["late"][:3]) or "-")[:10], rec))


if __name__ == "__main__":
    main()
