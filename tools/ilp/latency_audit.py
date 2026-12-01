#!/usr/bin/env python3
"""Audit the absolute-cycle port path against the emitter's own timeline.

Port-path v2 carries ``x y phase cycle port`` for every step, so the mapper no
longer has to infer register wraps from a modulo-II sequence.  This tool still
compares the router's ``regs`` summary with the cycles the emitter reports under
``INJECTDBG=1``: the file is now explicit, and this is the regression that keeps
the writer, collapse rule and C++ replay from drifting apart.

``--check`` runs the format/collapse unit tests and then replays the five
reference solutions.  Those regression inputs are deterministic: no CP-SAT
search and no wall-time-dependent incumbent is involved.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from sol import adapt, portpath  # noqa: E402
from ilp import routeinfo_to_portpath  # noqa: E402

REG_RE = re.compile(r"(?:TREG|[NESW]R)_RO$")
MAPPER = os.path.join(ROOT, "out", "cgra_xml_mapper")
PY = os.path.join(ROOT, ".venv", "bin", "python")


def load_pins(path):
    out = {}
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = line.split()
        if len(p) == 4:
            out[int(p[0])] = (int(p[1]), int(p[2]), int(p[3]))
    return out


def regs_of(chain):
    return sum(1 for st in chain if REG_RE.search(str(st[-1])))


def delays_from_edgesteps(text, ii):
    """Extract absolute register delays from INJECTDBG's per-step witness."""
    steps = re.findall(r"^### EDGESTEP (\d+) (\d+) (-?\d+) (\S+)$", text, re.M)
    seq = {}
    for (src, dst, cyc, _port) in steps:
        seq.setdefault((int(src), int(dst)), []).append(int(cyc))
    out = {}
    for key, cycs in seq.items():
        out[key] = [sum(1 for a, b in zip(cycs, cycs[1:]) if (b - a) % ii == 1)]
    return out, len(steps)


def copy_kernel_inputs(kdir, tmp):
    for name in ("dfg.xml", "arch.json", "trace_0.txt", "mem_alloc.txt"):
        src = os.path.join(kdir, name)
        if os.path.exists(src):
            shutil.copy(src, os.path.join(tmp, name))


def run(cmd, cwd, env=None, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       env=env, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel", required=False,
                    help="kernel directory, or a comma-separated list with --check")
    ap.add_argument("--check", action="store_true",
                    help="run unit checks plus the five-kernel replay regression")
    ap.add_argument("--pins", default=None, help="placement text file; default = the reference one")
    ap.add_argument("--ii", type=int, default=0, help="0 = take the reference II")
    ap.add_argument("--max-wrap", type=int, default=2)
    ap.add_argument("--slack", type=int, default=1)
    ap.add_argument("--time-limit", type=float, default=30.0)
    ap.add_argument("--mapper-timeout", type=float, default=300.0)
    ap.add_argument("--sim", action="store_true",
                    help="also run the simulator on what the mapper emitted")
    ap.add_argument("--simcap", type=int, default=200000)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    if args.check:
        return regression(args)
    if not args.kernel:
        ap.error("--kernel is required unless --check is used")

    kdir = os.path.abspath(args.kernel)
    if not os.path.isdir(kdir):
        print("no such kernel dir: %s" % kdir)
        return 3

    if args.pins:
        place = load_pins(args.pins)
        ii = args.ii or 4
        src_desc = args.pins
    else:
        sol, log = adapt.from_baseline(kdir)
        place = {n: (x, y, t) for n, (x, y, t) in sol.slots().items()}
        ii = args.ii or sol.ii
        src_desc = os.path.basename(log or "?")

    tmp = tempfile.mkdtemp(prefix="audit_")
    copy_kernel_inputs(kdir, tmp)
    # a trace is optional for mapping but the mapper expects the file next to dfg
    pins_path = os.path.join(tmp, "pins.txt")
    with open(pins_path, "w") as f:
        for n in sorted(place):
            x, y, t = place[n]
            f.write("%d %d %d %d\n" % (n, x, y, t))
    xdim, ydim = adapt.arch_dims(os.path.join(kdir, "arch.json"))
    print("kernel=%s  ii=%d  %dx%d  placement=%s (%d nodes)"
          % (os.path.basename(kdir), ii, xdim, ydim, src_desc, len(place)))

    # ---- 1. router ------------------------------------------------------
    routes_path = os.path.join(tmp, "routes.json")
    rc, out = run([PY, "tools/ilp/mrrg_router.py",
                   "--dfg", os.path.join(tmp, "dfg.xml"),
                   "--arch", os.path.join(tmp, "arch.json"),
                   "--pins", pins_path, "--ii", str(ii),
                   "--slack", str(args.slack), "--max-wrap", str(args.max_wrap),
                   "--time-limit", str(args.time_limit),
                   "-o", routes_path],
                  cwd=ROOT, timeout=args.time_limit + 120)
    if not os.path.exists(routes_path):
        print("router failed (rc=%d):\n%s" % (rc, out.strip()[-600:]))
        return 1
    data = json.load(open(routes_path))
    print("router: status=%s wall=%.2fs edges=%s"
          % (data.get("status"), data.get("wall", 0.0), data.get("edges")))
    router_regs = {}
    for r in data.get("routes") or []:
        router_regs.setdefault((r["src"], r["dst"]), []).append(int(r.get("regs") or 0))

    # ---- 2. port path ---------------------------------------------------
    # Build the L2 solution and let adapt.to_portpath() collapse same-PE
    # same-cycle steps: the emitter asserts (PathFinderMapper.cpp:4699) when a
    # register input port ends up owning the crossbar's node, which is exactly
    # what an uncollapsed path produces.
    from sol import schema
    routing = []
    for r in data.get("routes") or []:
        routing.append({
            "src": int(r["src"]), "dst": int(r["dst"]),
            "operand": str(r.get("operand", "I1")),
            "path": [[int(p[0]), int(p[1]), int(p[2]), str(p[3])] for p in r["path"]],
            "regs": int(r.get("regs") or 0),
        })
    l2 = schema.Solution(
        kernel=os.path.basename(kdir), arch="arch.json", xdim=xdim, ydim=ydim,
        freedom="L2", ii=ii,
        placement=[{"node": n, "x": p[0], "y": p[1], "t": p[2]}
                   for n, p in sorted(place.items())],
        routing=routing, metrics={}, provenance={"audit": True})
    pp = os.path.join(tmp, "portpath.txt")
    adapt.to_portpath(l2, pp)
    print("port path: %d line(s), collapsed per edge" % len(routing))

    # ---- 3. emitter -----------------------------------------------------
    cmd = [MAPPER, "-d", "dfg.xml", "-j", "arch.json",
           "-x", str(xdim), "-y", str(ydim), "-i", str(ii), "-t", "HyCUBE_4REG",
           "-m", "0", "--pins", "pins.txt", "--pins_mode", "6",
           "--port-path", "portpath.txt"]
    rc, out = run(cmd, cwd=tmp, timeout=args.mapper_timeout,
                  env=dict(os.environ, INJECTDBG="1"))
    # The emitter never writes routeInfo when it is replaying a port path (that
    # file comes from printMappingLog2() inside the normal Map() flow), so the
    # inject path prints its own per-edge cycle counts under INJECTDBG=1.
    dbg = re.findall(r"^### EDGEDBG (\d+) (\d+) (\d+) (-?\d+) (-?\d+) (\d+)$",
                     out, re.M)
    steps = re.findall(r"^### EDGESTEP (\d+) (\d+) (-?\d+) (\S+)$", out, re.M)
    mapper_regs = {}
    if steps:
        # A register step is an adjacent pair whose phase advances by exactly
        # one cycle.  Counting ``_RO`` ports instead would overcount by one: a
        # register visit is ``_RO -> _RI``, so the port is named twice but only
        # one cycle is spent.  This metric is the same quantity the router
        # reports (number of cost-1 arcs).
        mapper_regs, nsteps = delays_from_edgesteps(out, ii)
        witness = "%d EDGESTEP line(s)" % nsteps
    elif dbg:
        for (src, dst, _n, _t0, _tN, regs) in dbg:
            mapper_regs.setdefault((int(src), int(dst)), []).append(int(regs))
        witness = "%d EDGEDBG edge(s) (raw _RO count)" % len(dbg)
    else:
        logs = sorted(glob.glob(os.path.join(tmp, "*_Iter=*.routeInfo.log")))
        if not logs:
            print("mapper produced no witness of its routes (rc=%d):\n%s"
                  % (rc, out.strip()[-1200:]))
            return 1
        for (src, dst, chain) in routeinfo_to_portpath.parse(logs[-1]):
            mapper_regs.setdefault((src, dst), []).append(regs_of(chain))
        witness = os.path.basename(logs[-1])
    print("mapper: rc=%d  witness=%s" % (rc, witness))

    # ---- 4. compare -----------------------------------------------------
    keys = sorted(set(router_regs) | set(mapper_regs))
    print("\n%-12s %-8s %-8s %-6s %s"
          % ("edge", "router", "mapper", "delta", "verdict"))
    bad = 0
    for key in keys:
        rv = router_regs.get(key)
        mv = mapper_regs.get(key)
        r = sum(rv) if rv else None
        m = sum(mv) if mv else None
        if r is None or m is None:
            verdict = "MISSING (%s)" % ("router" if r is None else "mapper")
            bad += 1
        elif r == m:
            verdict = "ok"
        else:
            verdict = "DIFF"
            bad += 1
        print("%-12s %-8s %-8s %-6s %s"
              % ("%d>%d" % key, r, m, (m - r) if (r is not None and m is not None) else "?",
                 verdict))
    print("\n%d of %d edge(s) disagree" % (bad, len(keys)))

    # ---- 5. optional: does the arrangement actually compute? -------------
    sim_code = None
    if args.sim:
        sim_code = run_sim(tmp, kdir, xdim, ydim, rc, args.simcap)

    if args.keep:
        print("kept: %s" % tmp)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    if sim_code is not None:
        return 0 if (not bad and sim_code == 0) else 2
    return 2 if bad else 0


def arch_mem(arch_path):
    try:
        arch = json.load(open(arch_path, encoding="utf-8"))["ARCH"]
    except Exception:
        return 4096
    for key, val in arch.items():
        if not key.startswith("SPM_B") or not isinstance(val, dict):
            continue
        le = (val.get("DATA_LAYOUT") or {}).get("loopend")
        if isinstance(le, int) and le >= 0:
            return 2 * (le + 1)
    return 4096


def run_sim(tmp, kdir, xdim, ydim, map_rc, simcap):
    """Run the cycle-accurate simulator on what the mapper just emitted."""
    if map_rc != 0:
        print("sim: skipped (the mapper failed)")
        return None
    bins = sorted(glob.glob(os.path.join(tmp, "*_binary.bin")))
    if not bins:
        print("sim: skipped (no binary)")
        return None
    traces = sorted(glob.glob(os.path.join(tmp, "trace_*.txt")))
    if not traces:
        print("sim: skipped (no trace next to dfg)")
        return None
    sim = os.path.join(ROOT, "out", "hycube_simulator")
    mem = arch_mem(os.path.join(kdir, "arch.json"))
    env = dict(os.environ, SIMCAP=str(simcap))
    cmd = [sim, "-x", str(xdim), "-y", str(ydim),
           "-c", os.path.basename(bins[-1]),
           "-d", os.path.basename(traces[0]),
           "-a", "mem_alloc.txt", "-m", str(mem)]
    rc, out = run(cmd, cwd=tmp, env=env, timeout=1800)
    m = re.search(r"Matches::(\d+),\s*Mismatches::(\d+)", out)
    cap = re.search(r"SIMCAP: cycle cap (\d+) reached", out)
    if m:
        good = int(m.group(2)) == 0 and int(m.group(1)) > 0
        print("sim: matches=%s mismatches=%s  %s"
              % (m.group(1), m.group(2), "PASS" if good else "FAIL"))
        return 0 if good else 2
    if cap:
        print("sim: HANG -- the loop-end sentinel was never written within %s cycles"
              % cap.group(1))
        return 2
    print("sim: no verdict (rc=%d): %s" % (rc, out.strip()[-400:]))
    return 2


def self_test():
    """Unit checks for the two invariants that v2 relies on."""
    wrap = [(0, 0, 3, "TREG_RO"), (0, 0, 0, "TREG_RI"),
            (0, 0, 0, "NORTH_O"), (0, 1, 0, "SOUTH_I")]
    timed = portpath.absolute_cycles(wrap, 4)
    assert [st[3] for st in timed] == [3, 4, 4, 4], timed

    same_slot = [(1, 2, 2, "FU0.DP0_T"), (1, 2, 2, "EAST_O"),
                 (1, 2, 2, "FU0.DP0.I1")]
    folded = portpath.collapse_single_pe(same_slot)
    # DP_STEP: a same-PE edge keeps the datapath output step, because the
    # emitter needs it to find the operand source of a loop-carried edge.
    assert folded == [(1, 2, 2, "FU0.DP0.T"), same_slot[-1]], folded
    unchanged = portpath.collapse_single_pe(wrap)
    assert unchanged == wrap

    # A buggy "deduplicate by port" collapse must be rejected, not repaired.
    try:
        portpath.validate_collapse(wrap, [wrap[0]])
    except ValueError as exc:
        assert "same-slot" in str(exc) or "PE/phase" in str(exc)
    else:
        raise AssertionError("an illegal cross-phase collapse was accepted")

    try:
        portpath.absolute_cycles([(0, 0, 0, "A"), (0, 0, 2, "B")], 4)
    except ValueError:
        pass
    else:
        raise AssertionError("a two-cycle phase jump was accepted as one arc")

    line = portpath.format_edge(1, 2, wrap, 4)
    fields = line.split()
    assert fields[:3] == ["1", "2", "4"]
    assert len(fields) == 3 + 4 * 5  # four steps, five fields per step
    print("self-test: absolute cycles, wrap, collapse guard and v2 layout PASS")


def regression(args):
    """Replay five deterministic reference solutions through port-path v2."""
    self_test()
    names = (args.kernel.split(",") if args.kernel else
             ["trmm", "array_add", "fir", "mac", "conv2"])
    failed = 0
    for name in names:
        name = name.strip()
        if not name:
            continue
        kdir = os.path.abspath(name if os.path.isdir(name)
                               else os.path.join(ROOT, "out", name))
        sol, log = adapt.from_baseline(kdir)
        tmp = tempfile.mkdtemp(prefix="audit_check_")
        copy_kernel_inputs(kdir, tmp)
        adapt.to_pins_text(sol, os.path.join(tmp, "pins.txt"))
        adapt.to_portpath(sol, os.path.join(tmp, "portpath.txt"))
        xdim, ydim = sol.xdim, sol.ydim
        cmd = [MAPPER, "-d", "dfg.xml", "-j", "arch.json",
               "-x", str(xdim), "-y", str(ydim), "-i", str(sol.ii),
               "-t", "HyCUBE_4REG", "-m", "0", "--pins", "pins.txt",
               "--pins_mode", "6", "--port-path", "portpath.txt"]
        rc, out = run(cmd, cwd=tmp, env=dict(os.environ, INJECTDBG="1"),
                      timeout=args.mapper_timeout)
        actual, witness = delays_from_edgesteps(out, sol.ii)
        expected = {}
        for route in sol.routing:
            timed = portpath.absolute_cycles(route["path"], sol.ii)
            delay = timed[-1][3] - timed[0][3]
            key = (int(route["src"]), int(route["dst"]))
            expected.setdefault(key, []).append(delay)
        keys = sorted(set(expected) | set(actual))
        bad = 0
        for key in keys:
            want = sum(expected[key]) if key in expected else None
            got = sum(actual[key]) if key in actual else None
            if want != got:
                bad += 1
                print("  DIFF %s: reference=%s emitter=%s" % (key, want, got))
        ok = rc == 0 and witness > 0 and bad == 0
        if not ok:
            failed += 1
        print("%-11s %-4s %d of %d edge(s) disagree (mapper rc=%d, %d steps)"
              % (name, "PASS" if ok else "FAIL", bad, len(keys), rc, witness))
        if args.sim and rc == 0:
            sim_rc = run_sim(tmp, kdir, xdim, ydim, rc, args.simcap)
            if sim_rc not in (None, 0):
                failed += 1
        if name == names[0]:
            # Negative control: change one absolute cycle without changing its
            # phase.  A legacy modulo-II replay would ignore this corruption;
            # the v2 consumer must reject the edge.
            pp_path = os.path.join(tmp, "portpath.txt")
            lines = open(pp_path).read().splitlines()
            for i, line in enumerate(lines):
                fields = line.split()
                if len(fields) >= 8 and fields[0].isdigit():
                    fields[6] = str(int(fields[6]) + 1)
                    lines[i] = " ".join(fields)
                    break
            bad_path = os.path.join(tmp, "bad.pp")
            open(bad_path, "w").write("\n".join(lines) + "\n")
            bad_cmd = list(cmd)
            bad_cmd[bad_cmd.index("portpath.txt")] = "bad.pp"
            bad_rc, bad_out = run(bad_cmd, cwd=tmp, timeout=args.mapper_timeout)
            rejected = bad_rc != 0 and "could not replay edge" in bad_out
            print("negative-control %s (corrupted absolute cycle %s)"
                  % ("PASS" if rejected else "FAIL",
                     "rejected" if rejected else "was ignored"))
            if not rejected:
                failed += 1
        shutil.rmtree(tmp, ignore_errors=True)
    print("check summary: failed=%d kernels=%d" % (failed, len(names)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
