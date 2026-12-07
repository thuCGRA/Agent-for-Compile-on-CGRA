"""Route a handed-over placement with PathFinder, then simulate.

This is the only backend the track is allowed to use, so the command line is
built in exactly one place and ``--pins_mode 7`` is not a parameter.  Anything
that would let a candidate pick a different router (MRRG, a mixed backend, a
privately written router) would make the numbers incomparable with the grid run
and is rejected before scoring instead.

``--pins_mode 7`` (PINONLY) narrows the mapper's own candidate set to the
pinned (x, y, t) and then lets its estimate/Route/congestion machinery run.  A
placement it cannot route is a failure, full stop: that is the honest signal,
because the same placement handed to a different router is not evidence about
PathFinder.
"""

import os
import re
import shutil
import subprocess
import time
import uuid

from . import paths

RE_SUCCESS = re.compile(r"Map Success with II = (\d+)\s*\(lat = (\d+)\)")
RE_INITIAL = re.compile(r"Initial target II = (\d+)\s*\(ResMin II = (\d+)\s*,\s*"
                        r"RecMin II = (\d+),\s*UserGiven II = (\d+)")
RE_SIM = re.compile(r"Matches::\s*(\d+)\s*,\s*Mismatches::\s*(\d+)")
RE_PINFAIL = re.compile(r"cannot be routed at its pin|no candidate DP|has no pin|"
                        r"route estimation failed|unrouted|not a free datapath")
RE_ASSERT = re.compile(r"Assertion.*?failed|Segmentation fault|SIGSEGV|SIGFPE")

SIMCAP = "2000000"
MODE = "7"


def dims_of(kernel):
    p = os.path.join(paths.DATA, kernel, "dims")
    f = [int(q) for q in open(p).read().split()[:4]]
    while len(f) < 4:
        f.append(2048)
    return tuple(f)


def traces_of(kernel, limit):
    d = os.path.join(paths.DATA, kernel, "traces")
    if not os.path.isdir(d):
        return []
    fs = [f for f in os.listdir(d) if re.search(r"_trace_(\d+)\.txt$", f)]
    fs.sort(key=lambda f: int(re.search(r"_trace_(\d+)\.txt$", f).group(1)))
    return [os.path.join(d, f) for f in fs[:limit]]


def initial_ii(log):
    m = RE_INITIAL.search(log or "")
    return tuple(int(g) for g in m.groups()) if m else None


def _why(log, rc, ii):
    if RE_PINFAIL.search(log):
        line = [l for l in log.splitlines() if RE_PINFAIL.search(l)]
        return line[-1][:220] if line else "placement rejected"
    if RE_ASSERT.search(log):
        return RE_ASSERT.search(log).group(0)[:120]
    if "Initial target II" in log:
        ini = initial_ii(log)
        return "no mapping at II=%d (mapper's initial target %s)" % (ii, ini)
    tail = log.strip().splitlines()
    return tail[-1][:200] if tail else "rc=%s, no output" % rc


def map_and_sim(kernel, pins_path, ii, ntr=None, timeout_map=120.0, timeout_sim=120.0,
                keep=None):
    from . import split
    ntr = split.NTR if ntr is None else ntr
    xdim, ydim, banks, bsize = dims_of(kernel)
    d = os.path.join(paths.WORK, "tmp", uuid.uuid4().hex[:12])
    os.makedirs(d)
    out = {"kernel": kernel, "ii": ii, "stage": "pins", "ok": False, "bin": None,
           "ii_mapper": None, "lat": None, "matches": 0, "mismatches": 0, "traces": 0,
           "map_s": 0.0, "sim_s": 0.0, "error": "", "backend": "pathfinder"}
    try:
        # Relative names, run from inside the temp dir.  Given an absolute -d the
        # mapper picks a different II on microspeech_1 and mac2 (5 vs 6), because
        # its own artifact naming feeds back into the search.
        shutil.copy(os.path.join(paths.DATA, kernel, "dfg.xml"), d)
        shutil.copy(os.path.join(paths.DATA, kernel, "arch.json"), d)
        shutil.copy(pins_path, os.path.join(d, "pins.txt"))
        cmd = [paths.MAPPER, "-d", "dfg.xml", "-j", "arch.json",
               "-x", str(xdim), "-y", str(ydim), "-i", str(ii),
               "-t", "HyCUBE_4REG", "-m", "0",
               "--pins", "pins.txt", "--pins_mode", MODE]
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
            out.update(stage="route", error=_why(log, r.returncode, ii))
            return out
        out["ii_mapper"] = int(m.group(1))
        out["lat"] = int(m.group(2))
        if out["ii_mapper"] != ii:
            out.update(stage="route",
                       error="mapper mapped at II %d, %d was requested"
                             % (out["ii_mapper"], ii))
            return out
        bins = [f for f in sorted(os.listdir(d)) if f.endswith(".bin")]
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