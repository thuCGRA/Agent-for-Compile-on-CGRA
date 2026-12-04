#!/usr/bin/env python3
"""Does an (x, y, t) placement pin down the mapping?  Measure it.

A native route makes a value wait `delay` cycles between producer output and
consumer input.  The phases only fix that number modulo II:

    delay = (t_dst + nextiter*II) - (t_src + L_src) + b*II ,  b >= 0

Inject mode (--pins_mode 6) rebuilds every edge with the SMALLEST b that keeps
delay >= 0 (PathFinderMapper.cpp, `while (destLat < start.first) destLat += ii`).
This tool reads the native routes and reports, per edge, the b the native
mapper actually used.  Any edge with b_native > b_min is information that the
L1 IR (x, y, t) does not carry.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "sol"))
sys.path.insert(0, os.path.dirname(HERE))
from sol import adapt  # noqa: E402


def dfg_edges(path):
    txt = open(path).read()
    out = {}
    starts = [m for m in re.finditer(r"<Node\s+([^>]*)>", txt)]
    for i, m in enumerate(starts):
        idx = int(re.search(r'idx="(\d+)"', m.group(1)).group(1))
        end = starts[i + 1].start() if i + 1 < len(starts) else len(txt)
        block = txt[m.end():end]
        for o in re.finditer(r"<Output\s+([^>]*?)/?>", block):
            a = o.group(1)
            d = int(re.search(r'idx="(\d+)"', a).group(1))
            ni = re.search(r'nextiter="(\d+)"', a)
            ty = re.search(r'type="([^"]*)"', a)
            out[(idx, d)] = (int(ni.group(1)) if ni else 0, ty.group(1) if ty else "")
    return out


def mem_pes(arch_path):
    arch = json.load(open(arch_path))["ARCH"]
    subs = arch["CGRA"]["SUBMODS"]
    subs = subs if isinstance(subs, list) else [subs]
    res = set()
    for s in subs:
        for m in s.get("MODS", []):
            if m.get("MOD") == "PE_MEM":
                res.add((int(m["X"]), int(m["Y"])))
    return res


def analyse(kdir):
    sol, log = adapt.from_baseline(kdir)
    ii = sol.ii
    slots = sol.slots()
    edges = dfg_edges(os.path.join(kdir, "dfg.xml"))
    mem = mem_pes(os.path.join(kdir, "arch.json"))
    rows, bad = [], 0
    for r in sol.routing:
        s, d = r["src"], r["dst"]
        path = r["path"]
        delay = sum(1 for k in range(1, len(path))
                    if (path[k][2] - path[k - 1][2]) % ii == 1)
        sx, sy, st = slots[s]
        dx, dy, dt = slots[d]
        L = 2 if (sx, sy) in mem else 1
        ni, ty = edges.get((s, d), (0, "?"))
        base = (dt + ni * ii) - (st + L)
        b_min = 0
        while base + b_min * ii < 0:
            b_min += 1
        num = delay - base
        if num % ii != 0:
            bad += 1
            rows.append((s, d, ty, ni, delay, None, b_min))
            continue
        rows.append((s, d, ty, ni, delay, num // ii, b_min))
    return sol, rows, bad


def main():
    kernels = sys.argv[1:]
    verbose = os.environ.get("V") == "1"
    print("kernel\tII\tedges\textra_wrap_edges\tmax_extra\tunexplained\tdetail")
    for k in kernels:
        kdir = k if os.path.isdir(k) else os.path.join("out", k)
        try:
            sol, rows, bad = analyse(kdir)
        except Exception as exc:  # pragma: no cover - diagnostics
            print("%s\tERR\t%s" % (os.path.basename(kdir), exc))
            continue
        extra = [(s, d, ty, ni, dl, b, bm) for (s, d, ty, ni, dl, b, bm) in rows
                 if b is not None and b > bm]
        mx = max([b - bm for (_, _, _, _, _, b, bm) in extra] or [0])
        det = " ".join("%d>%d(d=%d,b=%d/min%d%s)" % (s, d, dl, b, bm,
                                                      ",rec" if ni else "")
                       for (s, d, ty, ni, dl, b, bm) in extra[:6])
        print("%s\t%d\t%d\t%d\t%d\t%d\t%s" % (os.path.basename(kdir), sol.ii,
                                               len(rows), len(extra), mx, bad, det))
        if verbose:
            for row in rows:
                print("   ", row)


if __name__ == "__main__":
    main()
