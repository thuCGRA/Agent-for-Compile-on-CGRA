"""Run the frozen backend on one placement: route with the mapper, then simulate.

Everything here is owned by us and never edited by an evolved program.  Two
deliberate choices:

* the mapper runs in a throw-away directory holding *copies* of dfg.xml and
  arch.json.  The mapper writes its artifacts next to the dfg, so a shared
  directory would let two evaluations overwrite each other (that bug cost the
  first evo run 12 hours of contradictory verdicts).
* a route that succeeds at a different II than requested counts as a failure.
  `--pins_mode 7` uses the mapper's whole estimate/Route/congestion machinery,
  so it is free to settle elsewhere; accepting that would let a candidate claim
  II 4 by handing over a placement for II 7.
"""

import os
import re
import shutil
import subprocess
import time
import uuid

from . import paths

RE_SUCCESS = re.compile(r"Map Success with II = (\d+)")
RE_INITIAL = re.compile(r"Initial target II = (\d+)\s*\(ResMin II = (\d+)\s*,\s*"
                        r"RecMin II = (\d+),\s*UserGiven II = (\d+)")
RE_SIM = re.compile(r"Matches::\s*(\d+)\s*,\s*Mismatches::\s*(\d+)")
RE_PINFAIL = re.compile(r"cannot be routed at its pin|no candidate DP|"
                        r"route estimation failed|unrouted")
RE_ASSERT = re.compile(r"Assertion.*?failed|Segmentation fault|SIGSEGV|SIGFPE")

SIMCAP = "2000000"


def dims_of(kernel):
    """-> (x, y, banks, bank_size) from the distilled `dims` file."""
    p = os.path.join(paths.DATA, kernel, "dims")
    f = [int(q) for q in open(p).read().split()[:4]]
    while len(f) < 4:
        f.append(2048)
    return tuple(f)


def traces_of(kernel, limit):
    d = os.path.join(paths.DATA, kernel, "traces")
    if not os.path.isdir(d):
        return []
    fs = sorted(os.listdir(d))
    fs.sort(key=lambda f: int(re.search(r"_trace_(\d+)\.txt$", f).group(1))
             if re.search(r"_trace_(\d+)\.txt$", f) else 0)
    return [os.path.join(d, f) for f in fs[:limit]]


def initial_ii(log):
    """`Initial target II = 4 (ResMin II = 2 , RecMin II = 4, UserGiven II = 0 )`"""
    m = RE_INITIAL.search(log or "")
    return tuple(int(g) for g in m.groups()) if m else None


def map_and_sim(kernel, pins_path, ii, ntr=None, timeout_map=300.0, timeout_sim=300.0,
                keep=None):
    """Route `pins_path` at exactly `ii`, then simulate up to `ntr` traces.

    Returns a dict of facts; no judgement.  `stage` is one of
    ``pins`` (rejected before routing), ``route``, ``emit``, ``sim``, ``done``.
    """
    from . import split
    ntr = split.NTR if ntr is None else ntr
    xdim, ydim, banks, bsize = dims_of(kernel)
    d = os.path.join(paths.WORK, "tmp", uuid.uuid4().hex[:12])
    os.makedirs(d)
    out = {"kernel": kernel, "ii": ii, "stage": "pins", "ok": False, "bin": None,
           "ii_mapper": None, "matches": 0, "mismatches": 0, "traces": 0,
           "map_s": 0.0, "sim_s": 0.0, "error": ""}
    try:
        shutil.copy(os.path.join(paths.DATA, kernel, "dfg.xml"), d)
        shutil.copy(os.path.join(paths.DATA, kernel, "arch.json"), d)
        shutil.copy(pins_path, os.path.join(d, "pins.txt"))
        cmd = [paths.MAPPER, "-d", "dfg.xml", "-j", "arch.json",
               "-x", str(xdim), "-y", str(ydim), "-i", str(ii),
               "-t", "HyCUBE_4REG", "-m", "0",
               "--pins", "pins.txt", "--pins_mode", "7"]
        t0 = time.time()
        try:
            r = subprocess.run(cmd, cwd=d, capture_output=True, text=True,
                               timeout=timeout_map)
        except subprocess.TimeoutExpired:
            out.update(stage="route", error="map timed out after %.0fs" % timeout_map,
                       map_s=time.time() - t0)
            return out
        out["map_s"] = time.time() - t0
        log = (r.stdout or "") + (r.stderr or "")
        out["map_rc"] = r.returncode
        m = RE_SUCCESS.search(log)
        if not m:
            why = ""
            if RE_PINFAIL.search(log):
                line = [l for l in log.splitlines() if RE_PINFAIL.search(l)]
                why = line[-1][:220] if line else "placement rejected"
            elif RE_ASSERT.search(log):
                why = (RE_ASSERT.search(log).group(0))[:120]
            elif "Initial target II" in log:
                ini = initial_ii(log)
                why = ("no mapping at II=%d (mapper's initial target %s)"
                       % (ii, ini))
            else:
                why = (log.strip().splitlines() or ["rc=%s, no output" % r.returncode])[-1][:200]
            out.update(stage="route", error=why)
            return out
        out["ii_mapper"] = int(m.group(1))
        if out["ii_mapper"] != ii:
            out.update(stage="route",
                       error="mapper mapped at II %d, %d was requested"
                             % (out["ii_mapper"], ii))
            return out
        bins = sorted(f for f in os.listdir(d) if f.endswith(".bin"))
        bins = [f for f in bins if "_II=%d_" % ii in f] or bins
        if not bins:
            out.update(stage="emit", error="no bitstream")
            return out
        out["bin"] = os.path.join(d, bins[0])
        out["stage"] = "sim"
        tr = traces_of(kernel, ntr)
        if not tr:
            out.update(stage="sim", error="no traces")
            return out
        t0 = time.time()
        for t in tr:
            env = dict(os.environ, SIMCAP=SIMCAP)
            try:
                rs = subprocess.run(
                    [paths.SIM, "-c", out["bin"], "-d", t,
                     "-a", os.path.join(paths.DATA, kernel, "mem_alloc.txt"),
                     "-m", str(banks * bsize), "-x", str(xdim), "-y", str(ydim),
                     "-t", "1"],
                    capture_output=True, text=True, timeout=timeout_sim, env=env)
            except subprocess.TimeoutExpired:
                out.update(stage="sim", error="sim timed out on %s" % os.path.basename(t),
                           sim_s=time.time() - t0)
                return out
            sm = RE_SIM.search((rs.stdout or "") + (rs.stderr or ""))
            out["traces"] += 1
            if not sm:
                a = RE_ASSERT.search((rs.stdout or "") + (rs.stderr or ""))
                out.update(stage="sim",
                           error="no result line" + ((" (%s)" % a.group(0)[:90]) if a else ""),
                           sim_s=time.time() - t0)
                return out
            out["matches"] += int(sm.group(1))
            out["mismatches"] += int(sm.group(2))
        out["sim_s"] = time.time() - t0
        out["stage"] = "done"
        out["ok"] = out["mismatches"] == 0 and out["matches"] > 0
        return out
    finally:
        if keep:
            shutil.copytree(d, keep, dirs_exist_ok=True)
            shutil.rmtree(d, ignore_errors=True)
        else:
            shutil.rmtree(d, ignore_errors=True)
