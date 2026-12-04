"""The one place a candidate gets a verdict (``cgra-report/1``).

Everything upstream may disagree about data structures; this file does not.
It takes a canonical Solution, derives the injection flags from the declared
freedom level, runs the real mapper and the real simulator, and writes a report
whose fields never change shape.

Exit codes, so a driver can branch without parsing text::

    0  mapped and simulated clean           (ok = true)
    1  the mapper refused the solution      (infeasible at the requested II)
    2  mapped, but the array computed wrong (wrong values, stage = sim)
    3  infrastructure problem               (missing input, crash, timeout)

Mutating the requested II is not part of a verdict: an L1/L2 solution pins
phases that only exist at one II, so the mapper's retry loop is disabled for
them (see tools/pins/patch_failfast.py).  L0 may retry, because there the cycle
really is the mapper's decision, and the retry is reported as ``ii_used`` !=
``ii_asked``.

Usage::

    python tools/sol/evaluate.py --kernel out/array_add --sol sol.json -o rep.json
"""

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(HERE))
    from sol import schema, adapt, fitness      # noqa: F401
else:
    from . import schema, adapt, fitness        # noqa: F401

REPORT_SCHEMA = "cgra-report/1"
REPO = os.path.dirname(os.path.dirname(HERE))

RE_SUCCESS = re.compile(r"Map Success with II = (\d+)")
RE_INITIAL = re.compile(r"Initial target II = (\d+)")
RE_FAILFAST = re.compile(r"FAILFAST: infeasible at II = (\d+)")
RE_INCREASING = re.compile(r"Increasing II to (\d+)")
RE_SIM = re.compile(r"Matches::\s*(\d+)\s*,\s*Mismatches::\s*(\d+)")
RE_PIN_LOAD = re.compile(r"PIN: loaded (\d+) pin\(s\)")
RE_PIN_GIVEN = re.compile(r"INJECT: placed (\d+) node\(s\), routed (\d+) edge\(s\)")
RE_PORTPATH = re.compile(r"PORTPATH: loaded (\d+) port-level route\(s\)")
RE_NOPIN = re.compile(r"PINONLY: (.+)$")
RE_NBIN = re.compile(r"INJECT: (.+)$")


def sha16(path):
    try:
        with io.open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()[:16]
    except (IOError, OSError):
        return ""


class Report(object):
    def __init__(self, kernel, freedom, ii_asked):
        self.data = {
            "schema": REPORT_SCHEMA,
            "kernel": kernel,
            "sol": "",
            "freedom": freedom,
            "ok": False,
            "stage": "",
            "ii_asked": ii_asked,
            "ii_used": None,
            "retried": False,
            "matches": None,
            "mismatches": None,
            "lat": None,
            "regs": None,
            "hops": None,
            "edges": None,
            "wall_map": None,
            "wall_sim": None,
            "wall_total": None,
            "mapper_sha": "",
            "sim_sha": "",
            "pins_applied": None,
            "pins_total": None,
            "error": "",
            "fitness": None,
        }

    def set(self, **kw):
        self.data.update(kw)
        return self

    def fail(self, stage, error):
        self.data["stage"] = stage
        self.data["error"] = (error or "").strip()[:400]
        return self

    def close(self, code):
        self.data["fitness"] = list(fitness.key(self.data))
        self.data["exit"] = code
        return code


def materialise(sol, scratch):
    """Write the injection files this solution needs; return extra argv."""
    pins = os.path.join(scratch, "pins.txt")
    adapt.to_pins_text(sol, pins)
    extra = ["--pins", "pins.txt"]
    if sol.freedom == "L0":
        extra += ["--pins_mode", "2"]
    elif sol.freedom == "L1":
        extra += ["--pins_mode", "6"]
        # INJECT_BUSY: occupancy check of the inject A* (0 off, 1 cycle, 2 phase)
        if os.environ.get("INJECT_BUSY", "0") not in ("", "0"):
            extra += ["--inject_busy", os.environ["INJECT_BUSY"]]
    else:
        ppp = os.path.join(scratch, "portpath.txt")
        adapt.to_portpath(sol, ppp)
        extra += ["--pins_mode", "6", "--port-path", "portpath.txt"]
    return extra


def mem_from_arch(path):
    """The post-update ADL is authoritative for the sentinel address.

    Kernels whose ``mem_alloc.txt`` still predates the memory update carry no
    ``loopend`` row, but their ``arch.json`` always does -- and the simulator
    scans for that sentinel at ``MEM_SIZE/2 - 1``.
    """
    try:
        data = json.load(io.open(path, encoding="utf-8"))
    except (IOError, OSError, ValueError):
        return None
    arch = data.get("ARCH", {})
    for name, mod in arch.items():
        if not (name.startswith("SPM_B") and name.endswith("WRAPPER")):
            continue
        layout = (mod or {}).get("DATA_LAYOUT") or {}
        if isinstance(layout.get("loopend"), int):
            return 2 * (layout["loopend"] + 1)
    return None


def mem_from_mem_alloc(path):
    """The simulator must be told the exact memory size: it scans for the
    ``loopend`` sentinel at ``MEM_SIZE/2 - 1``, so a guessed size either
    deadlocks or truncates the data set."""
    try:
        text = io.open(path, encoding="utf-8", errors="replace").read()
    except (IOError, OSError):
        return None
    m = re.search(r"loopend[^\d]*(\d+)", text)
    if m:
        return 2 * (int(m.group(1)) + 1)
    m = re.search(r"loopstart[^\d]*(\d+)", text)
    if m:
        return int(m.group(1)) + 2
    return None


def run(argv, cwd, timeout, env=None):  # SIMCAP: env for the child
    t0 = time.time()
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=env)
        out = proc.communicate(timeout=timeout)[0]
        rc = proc.returncode
        log = out.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return None, "timeout after %gs" % timeout, time.time() - t0
    except OSError as exc:
        return None, "cannot run %s: %s" % (argv[0], exc), time.time() - t0
    return rc, log, time.time() - t0


def evaluate(sol, kernel_dir, binaries, mem=None, timeout_map=300.0,
             timeout_sim=300.0, trace=None, mem_alloc=None, label="",
             keep=False, simcap=200000):
    # SIMCAP: 0 = no cap (old behaviour: a hang looks like a slow simulation).
    rep = Report(sol.kernel or label, sol.freedom, sol.ii)
    mapper = os.path.join(binaries, "cgra_xml_mapper")
    sim = os.path.join(binaries, "hycube_simulator")
    rep.set(mapper_sha=sha16(mapper), sim_sha=sha16(sim))
    if not os.path.isfile(mapper) or not os.path.isfile(sim):
        return rep.fail("setup", "missing binaries under %s" % binaries)

    scratch = tempfile.mkdtemp(prefix="sol_eval_%s_" % (label or "k"))
    t_start = time.time()
    try:
        dfg = os.path.join(kernel_dir, "dfg.xml")
        arch = os.path.join(kernel_dir, "arch.json")
        if not os.path.isfile(dfg) or not os.path.isfile(arch):
            return rep.fail("setup", "no dfg.xml/arch.json in %s" % kernel_dir)
        shutil.copy(dfg, scratch)
        shutil.copy(arch, scratch)
        trace = trace or os.path.join(kernel_dir, "trace_0.txt")
        mem_alloc = mem_alloc or os.path.join(kernel_dir, "mem_alloc.txt")
        if os.path.isfile(trace):
            shutil.copy(trace, scratch)
        if os.path.isfile(mem_alloc):
            shutil.copy(mem_alloc, scratch)
        if mem is None:
            mem = (mem_from_arch(arch) or mem_from_mem_alloc(mem_alloc)
                   or 4096)

        try:
            extra = materialise(sol, scratch)
        except schema.SolutionError as exc:
            return rep.fail("materialise", str(exc))

        argv = [mapper, "-d", "dfg.xml", "-j", "arch.json",
                "-x", str(sol.xdim), "-y", str(sol.ydim), "-i", str(sol.ii),
                "-t", "HyCUBE_4REG", "-m", "0"]
        argv += extra
        rc, log, wall = run(argv, scratch, timeout_map)
        rep.set(wall_map=round(wall, 2))
        if log is None:
            return rep.fail("map", "mapper " + rc if rc else "mapper did not run")
        io.open(os.path.join(scratch, "map.log"), "w", encoding="utf-8").write(log)

        m = RE_SUCCESS.search(log)
        m_initial = RE_INITIAL.search(log)
        if m_initial:
            rep.set(ii_asked=int(m_initial.group(1)))
        rep.set(retried=bool(RE_INCREASING.search(log)))
        m_pin = RE_PIN_LOAD.search(log)
        if m_pin:
            rep.set(pins_total=int(m_pin.group(1)))
        m_given = RE_PIN_GIVEN.search(log)
        if m_given:
            rep.set(pins_applied=int(m_given.group(1)))
            rep.set(edges=int(m_given.group(2)))
        m_pp = RE_PORTPATH.search(log)
        if m_pp:
            rep.set(edges=int(m_pp.group(1)))

        if not m:
            why = ""
            mm = RE_FAILFAST.search(log)
            if mm:
                why = "infeasible at II = %s (no retry)" % mm.group(1)
            else:
                for rx in (RE_NBIN, RE_NOPIN):
                    hit = rx.search(log)
                    if hit:
                        why = hit.group(1)
                        break
            return rep.fail("inject" if sol.freedom != "L0" else "route",
                            why or "mapper refused the placement")
        rep.set(ii_used=int(m.group(1)), stage="mapped")

        # ``lat`` stays None: the mapper prints it only under LOG(ROUTE), and
        # routeInfo.log carries phases, not absolute latencies.

        bins = [f for f in os.listdir(scratch) if f.endswith("_binary.bin")]
        if not bins:
            return rep.fail("emit", "mapper reported success but wrote no binary")
        binpath = os.path.join(scratch, bins[0])

        if sol.freedom == "L2" and sol.routing:
            hops, regs = adapt.route_cost(sol.routing)
            rep.set(hops=hops, regs=regs)

        if not os.path.isfile(os.path.join(scratch, "trace_0.txt")):
            rep.set(stage="nosim")
            rep.set(ok=False)
            rep.set(error="no trace_0.txt; cannot verify values")
            rep.set(wall_total=round(time.time() - t_start, 2))
            return rep.close(3)

        argv = [sim, "-c", bins[0], "-d", "trace_0.txt", "-a", "mem_alloc.txt",
                "-m", str(mem), "-x", str(sol.xdim), "-y", str(sol.ydim), "-t", "1"]
        # SIMCAP: a configuration that never writes the loop-end sentinel spins
        # forever inside the simulator; cap it so "hang" is a verdict, not a timeout.
        sim_env = dict(os.environ)
        if simcap:
            sim_env["SIMCAP"] = str(int(simcap))
        rc, log, wall = run(argv, scratch, timeout_sim, env=sim_env)
        rep.set(wall_sim=round(wall, 2))
        if log is None:
            return rep.fail("sim", "simulator " + rc if rc else "simulator did not run")
        io.open(os.path.join(scratch, "sim.log"), "w", encoding="utf-8").write(log)
        m = RE_SIM.search(log)
        if not m and "SIMCAP:" in log:
            # SIMCAP: the kernel ran off the cycle cap instead of writing the
            # loop-end sentinel, i.e. the emitted program never terminates.
            rep.set(stage="hang")
            rep.set(ok=False)
            rep.set(error="simulation never terminated within %d cycles: %s"
                     % (int(simcap), log.strip().splitlines()[-1][:160]))
            rep.set(wall_total=round(time.time() - t_start, 2))
            return rep
        if not m:
            return rep.fail("sim", "no Matches/Mismatches line: %s" % log.strip()[:200])
        matches, mismatches = int(m.group(1)), int(m.group(2))
        rep.set(matches=matches, mismatches=mismatches)
        ok = mismatches == 0 and matches > 0
        rep.set(ok=ok, stage="done")
        if not ok:
            rep.set(error="%d wrong value(s)" % mismatches)
        rep.set(wall_total=round(time.time() - t_start, 2))
        return rep
    finally:
        if keep:
            rep.set(scratch=scratch)
        else:
            shutil.rmtree(scratch, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--kernel", required=True, help="dir with dfg.xml + arch.json")
    ap.add_argument("--sol", required=True, help="canonical solution JSON")
    ap.add_argument("-o", "--out", default=None, help="report JSON path")
    ap.add_argument("--binaries", default=os.path.join(REPO, "out"))
    ap.add_argument("--trace", default=None)
    ap.add_argument("--mem-alloc", default=None)
    ap.add_argument("--mem", type=int, default=None,
                    help="simulator memory size (default: from mem_alloc.txt)")
    ap.add_argument("--timeout-map", type=float, default=300.0)
    ap.add_argument("--timeout-sim", type=float, default=300.0)
    ap.add_argument("--simcap", type=int, default=200000,
                    help="simulator cycle cap; 0 disables it.  A capped run fails "
                         "in seconds with stage=hang instead of timing out")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    try:
        sol = schema.Solution.load(args.sol)
        sol.validate()
    except (schema.SolutionError, IOError, ValueError) as exc:
        print("solution error: %s" % exc, file=sys.stderr)
        return 3

    label = sol.kernel or os.path.basename(os.path.normpath(args.kernel))
    rep = evaluate(sol, args.kernel, args.binaries, mem=args.mem,
                   timeout_map=args.timeout_map, timeout_sim=args.timeout_sim,
                   trace=args.trace, mem_alloc=args.mem_alloc, label=label,
                   keep=args.keep, simcap=args.simcap)
    code = rep.close(0 if rep.data["ok"] else
                     (2 if rep.data["stage"] in ("done", "hang") else
                      (1 if rep.data["stage"] in ("inject", "route", "placement")
                       else 3)))
    rep.set(sol=args.sol)
    if args.out:
        io.open(args.out, "w", encoding="utf-8").write(
            json.dumps(rep.data, indent=1, sort_keys=True) + "\n")
    if not args.quiet:
        got = "-"
        if rep.data["matches"] is not None:
            got = "%s/%s" % (rep.data["matches"], rep.data["mismatches"])
        verdict = "PASS" if rep.data["ok"] else "FAIL"
        print("%-12s %-3s II=%-2s %-9s %s  %s"
              % (label, sol.freedom,
                 rep.data["ii_used"] if rep.data["ii_used"] is not None
                 else rep.data["ii_asked"], got, verdict,
                 "" if rep.data["ok"] else rep.data["error"]))
    return code


if __name__ == "__main__":
    sys.exit(main())
