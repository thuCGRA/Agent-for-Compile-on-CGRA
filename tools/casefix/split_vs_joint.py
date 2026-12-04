#!/usr/bin/env python3
"""PathFinder split into place + route vs PathFinder doing both, 22 cases.

The joint run is `scripts/cases_all.sh` -> `runs/casefix/all22/<kernel>`.  This
script takes the placement out of that run's own routeInfo log and reruns the
routing as a separate stage, in one of several ways ("variants"):

  inject mode (`--pins_mode 6`): one A* per edge, no negotiation
    phase        pins `node x y t`
    abs          pins `node x y t lat`  (lat = absolute time T = t + II*k)
    abs+busy1    the same, and the A* skips ports another value holds

  native mode (`--pins_mode 7`): the mapper's own estimate + Route + negotiation
  loop, with every node's candidate set narrowed to its pin
    n-xy         pins `node x y -1`     (place only, the mapper picks the phase)
    n-phase      pins `node x y t`
    n-abs        pins `node x y t lat`

Same dfg.xml / arch.json / II / traces as the joint run.  `bin_same` says
whether the bitstream is byte-identical to the joint run's.

    split_vs_joint.py [kernel ...] [--variants n-abs,abs] [--jobs 8] [--out DIR]
"""
import argparse
import concurrent.futures
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path[:0] = [TOOLS, os.path.join(TOOLS, "sol"), os.path.join(TOOLS, "ilp")]
from sol import adapt, schema                                    # noqa: E402

ROOT = os.path.dirname(TOOLS)
RE_OK = re.compile(r"Map Success with II = (\d+)")
RE_INJ = re.compile(r"INJECT: placed (\d+) node\(s\), routed (\d+) edge\(s\)")
RE_FAILFAST = re.compile(r"FAILFAST: infeasible at II = (\d+)")
RE_INJERR = re.compile(r"(?:INJECT|PINONLY|PIN): (.+)$", re.M)
RE_SIM = re.compile(r"Matches::\s*(\d+)\s*,\s*Mismatches::\s*(\d+)")
RE_TRACE = re.compile(r"_trace_(\d+)\.txt$")
RE_ITER = re.compile(r"_Iter=(\d+)\.routeInfo\.log$")

# name -> (pins_mode, pin columns, inject_busy)
VARIANTS = {
    "phase": (6, "phase", 0),
    "abs": (6, "abs", 0),
    "abs+busy1": (6, "abs", 1),
    "n-xy": (7, "xy", 0),
    "n-phase": (7, "phase", 0),
    "n-abs": (7, "abs", 0),
}


def run(argv, cwd, timeout, env=None):
    e = dict(os.environ)
    e.update(env or {})
    t0 = time.time()
    try:
        p = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout, env=e)
        out = p.stdout.decode("utf-8", "replace")
        rc = p.returncode
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode("utf-8", "replace")
        rc = "timeout"
    return rc, out, round(time.time() - t0, 1)


def traces_of(kdir, limit):
    d = os.path.join(kdir, "trace_build", "memtraces")
    if not os.path.isdir(d):
        return []
    fs = [f for f in os.listdir(d) if RE_TRACE.search(f)]
    fs.sort(key=lambda f: int(RE_TRACE.search(f).group(1)))
    return [os.path.join(d, f) for f in fs[:limit]]


def joint_bin(kdir):
    m0 = os.path.join(kdir, "m0")
    bins = [f for f in os.listdir(m0) if f.endswith(".bin")] if os.path.isdir(m0) else []
    return os.path.join(m0, bins[0]) if bins else None


def write_pins(sol, path, cols):
    """`node x y t [lat]`; cols = xy | phase | abs."""
    lats = sol.lats() if cols == "abs" else {}
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"# node x y t%s\n" % (" lat" if lats else ""))
        for p in sorted(sol.placement, key=lambda p: p["node"]):
            t = -1 if cols == "xy" else p["t"]
            line = "%d %d %d %d" % (p["node"], p["x"], p["y"], t)
            if lats:
                line += " %d" % lats[p["node"]]
            f.write(line + u"\n")


def stage(k, kdir, dims, ii, sol, name, args):
    """Route `sol` as variant `name` and simulate; one row."""
    X, Y, NB, BS = dims
    mode, cols, busy = VARIANTS[name]
    w = os.path.join(args.out, k, name)
    shutil.rmtree(w, ignore_errors=True)
    os.makedirs(w)
    for f in ("dfg.xml", "arch.json", "mem_alloc.txt"):
        src = os.path.join(kdir, f)
        if os.path.isfile(src):
            shutil.copy(src, w)
    write_pins(sol, os.path.join(w, "pins.txt"), cols)
    row = {"kernel": k, "pins": name, "ii": ii}
    env = dict(e.split("=", 1) for e in args.env)
    rc, out, wall = run([os.path.join(args.binaries, "cgra_xml_mapper"),
                         "-d", "dfg.xml", "-j", "arch.json",
                         "-x", str(X), "-y", str(Y), "-i", str(ii),
                         "-t", "HyCUBE_4REG", "-m", "0",
                         "--pins", "pins.txt", "--pins_mode", str(mode)]
                        + (["--inject_busy", str(busy)] if busy else []), w,
                        args.map_timeout, env)
    io.open(os.path.join(w, "map.log"), "w", encoding="utf-8").write(out)
    row["wall_map"] = wall
    m = RE_OK.search(out)
    row["ii_used"] = int(m.group(1)) if m else None
    m = RE_INJ.search(out)
    row["edges"] = int(m.group(2)) if m else None
    its = [int(RE_ITER.search(f).group(1)) for f in os.listdir(w) if RE_ITER.search(f)]
    row["rounds"] = (max(its) + 1) if its else None
    m = RE_FAILFAST.search(out)
    if m:
        err = RE_INJERR.findall(out)
        row.update(stage="inject", error=("infeasible at II = %s; %s" % (
            m.group(1), err[-1] if err else ""))[:200])
    elif not row["ii_used"]:
        err = RE_INJERR.findall(out)
        row.update(stage="map", error=(err[-1] if err else "no Map Success (rc=%s)" % rc)[:200])
    elif row["ii_used"] != ii:
        row.update(stage="map", error="mapped at II = %d, not the asked %d" % (row["ii_used"], ii))
    else:
        bins = [f for f in os.listdir(w) if f.endswith(".bin")]
        if not bins:
            row.update(stage="map", error="no bitstream")
            return row
        jb = joint_bin(kdir)
        if jb:
            row["bin_same"] = (io.open(jb, "rb").read() ==
                               io.open(os.path.join(w, bins[0]), "rb").read())
        tr = traces_of(kdir, args.traces)
        tm = tmm = bad = 0
        t0 = time.time()
        for t in tr:
            rc2, o2, _ = run([os.path.join(args.binaries, "hycube_simulator"),
                              "-c", os.path.join(w, bins[0]), "-d", t,
                              "-a", os.path.join(w, "mem_alloc.txt"),
                              "-m", str(NB * BS), "-x", str(X), "-y", str(Y),
                              "-t", "1"], w, 600, {"SIMCAP": "2000000"})
            m2 = RE_SIM.search(o2)
            if not m2:
                bad += 1
                why = re.findall(r"Assertion.*failed|SIMCAP.*|[Ee]rror.*", o2)
                row["sim_error"] = (why[0] if why else o2.strip()[-120:])[:160]
            else:
                tm += int(m2.group(1))
                tmm += int(m2.group(2))
        row.update(stage="done", run=len(tr), matches=tm, mismatches=tmm,
                   no_result=bad, wall_sim=round(time.time() - t0, 1))
        row["ok"] = (bad == 0 and tmm == 0 and tm > 0)
    return row


def one(k, args):
    kdir = os.path.join(args.root, k)
    if not os.path.isdir(kdir):
        return []
    dims = [int(v) for v in io.open(os.path.join(kdir, "dims")).read().split()[:4]]
    ref, log = adapt.from_baseline(kdir)
    l1 = adapt.project(ref, "L1")
    rows = []
    row0 = {"kernel": k, "nodes": len(ref.placement), "edges_ref": len(ref.routing),
            "has_lat": bool(ref.lats())}
    for name in args.variants:
        r = stage(k, kdir, dims, ref.ii, l1, name, args)
        r.update(row0)
        rows.append(r)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kernels", nargs="*")
    ap.add_argument("--root", default=os.path.join(ROOT, "runs/casefix/all22"))
    ap.add_argument("--binaries", default=os.path.join(ROOT, "runs/casefix/bin_up"))
    ap.add_argument("--out", default=os.path.join(ROOT, "runs/casefix/split_vs_joint"))
    ap.add_argument("--variants", default="phase,abs,abs+busy1")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--traces", type=int, default=100000)
    ap.add_argument("--map-timeout", type=float, default=1800)
    ap.add_argument("--env", action="append", default=[],
                    help="NAME=VALUE for the mapper (repeatable)")
    args = ap.parse_args()
    args.variants = [v for v in args.variants.split(",") if v]
    for v in args.variants:
        if v not in VARIANTS:
            sys.exit("unknown variant %s (have: %s)" % (v, ", ".join(sorted(VARIANTS))))
    # every stage runs in its own directory, so nothing may stay relative
    args.root, args.binaries, args.out = [os.path.abspath(v) for v in
                                          (args.root, args.binaries, args.out)]
    ks = args.kernels or sorted(d for d in os.listdir(args.root)
                                if os.path.isdir(os.path.join(args.root, d)))
    os.makedirs(args.out, exist_ok=True)
    log = io.open(os.path.join(args.out, "rows.jsonl"), "a", buffering=1,
                  encoding="utf-8")
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for rs in ex.map(lambda k: one(k, args), ks):
            for r in rs:
                log.write(json.dumps(r) + "\n")
                rows.append(r)
                print("%-14s %-9s rounds=%-4s %-5s %s" % (
                    r["kernel"], r["pins"], r.get("rounds"),
                    "same" if r.get("bin_same") else "diff" if "bin_same" in r else "-",
                    ("PASS %s/%s" % (r.get("matches"), r.get("mismatches"))) if r.get("ok")
                    else ("%s/%s %s" % (r.get("matches"), r.get("mismatches"),
                                        r.get("sim_error", "")) if r.get("stage") == "done"
                          else r.get("error", "FAIL")[:90])), flush=True)
    print("done, %d row(s)" % len(rows))


if __name__ == "__main__":
    main()
