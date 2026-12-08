"""Route a handed-over placement with PathFinder, then simulate.

The backend is not a parameter.  Only PathFinder is invoked, and only the build
in this repository (``out/cgra_xml_mapper``), so a candidate cannot shop for a
router that flatters it: that is what makes the numbers comparable with the
reference row.  ``FORBIDDEN`` in ``harness`` rejects a candidate that tries.

Pins are *partial*.  ``--pins_mode 2`` restricts the nodes a policy names and
leaves every other node to the mapper, dropping any pin the mapper cannot honour
and counting it.  That is the ladder this track scores on: a policy is credited
for the nodes it gets right, not for handing over a finished answer, and the
kernel always routes because the mapper finishes the job.
"""

import json
import os
import re
import shutil
import subprocess
import time
import uuid

from . import paths

RE_SUCCESS = re.compile(r"Map Success with II = (\d+)(?:\s*\(lat = (\d+)\))?")
RE_LAT = re.compile(r"\(lat = (\d+)\)")
RE_INITIAL = re.compile(r"Initial target II = (\d+)\s*\(ResMin II = (\d+)\s*,\s*"
                        r"RecMin II = (\d+),\s*UserGiven II = (\d+)")
RE_SIM = re.compile(r"Matches::\s*(\d+)\s*,\s*Mismatches::\s*(\d+)")
RE_PINFAIL = re.compile(r"cannot be routed at its pin|no candidate DP|has no pin|"
                        r"route estimation failed|unrouted|not a free datapath")
RE_ASSERT = re.compile(r"Assertion.*?failed|Segmentation fault|SIGSEGV|SIGFPE")

SIMCAP = "2000000"
PINS_MODE = "2"     # partial: restrict what is named, mapper finishes the rest
METHOD = "3"        # PinnedMapper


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


def honoured(pins, placement):
    """How many of the policy's pins survived into the final placement."""
    fin = {}
    for q in placement or []:
        fin[int(q["node"])] = (int(q["x"]), int(q["y"]), int(q["t"]))
    n = 0
    for node, pin in pins.items():
        f = fin.get(int(node))
        if not f:
            continue
        x, y, t = pin[0], pin[1], pin[2]
        if f[0] == x and f[1] == y and (t is None or int(t) < 0 or f[2] == int(t)):
            n += 1
    return n


def map_and_sim(kernel, pins, ii, ntr=None, timeout_map=120.0, timeout_sim=120.0,
                keep=None, n_nodes=None):
    """Ask the mapper to route ``pins`` (possibly incomplete) at ``ii``, then simulate."""
    from . import split
    ntr = split.NTR if ntr is None else ntr
    xdim, ydim, banks, bsize = dims_of(kernel)
    d = os.path.join(paths.WORK, "tmp", uuid.uuid4().hex[:12])
    os.makedirs(d)
    pins = dict(pins or {})
    out = {"kernel": kernel, "ii": ii, "stage": "pins", "ok": False, "bin": None,
           "ii_mapper": None, "lat": None, "matches": 0, "mismatches": 0, "traces": 0,
           "map_s": 0.0, "sim_s": 0.0, "error": "", "backend": "pathfinder",
           "pins_total": len(pins), "pins_honoured": 0,
           "n_nodes": int(n_nodes or len(pins))}
    try:
        # Relative names, run from inside the temp dir: given an absolute -d the
        # mapper writes its artefacts next to that path and reads them back on the
        # next run, which changes both its II and its runtime.
        shutil.copy(os.path.join(paths.DATA, kernel, "dfg.xml"), d)
        shutil.copy(os.path.join(paths.DATA, kernel, "arch.json"), d)
        with open(os.path.join(d, "pins.json"), "w") as fh:
            json.dump({"pins": [{"node": int(n), "x": int(v[0]), "y": int(v[1]),
                                 "t": int(v[2]) if v[2] is not None else -1}
                                for n, v in sorted(pins.items())]}, fh)
        cmd = [paths.MAPPER, "-d", "dfg.xml", "-j", "arch.json",
               "-x", str(xdim), "-y", str(ydim), "-i", str(ii),
               "-t", "HyCUBE_4REG", "-m", METHOD,
               "--pins", "pins.json", "--pins_mode", PINS_MODE,
               "--report", "rep.json"]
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
        rep = {}
        rp = os.path.join(d, "rep.json")
        if os.path.isfile(rp):
            try:
                rep = json.load(open(rp))
            except ValueError:
                rep = {}
        m = RE_SUCCESS.search(log)
        if not m or not rep.get("ok"):
            out.update(stage="route",
                       error=(rep.get("error") or _why(log, r.returncode, ii))[:220])
            return out
        out["ii_mapper"] = int(rep.get("ii") or m.group(1))
        lm = RE_LAT.search(log)
        out["lat"] = int(lm.group(1)) if lm else int(len(rep.get("placement") or []) and
                                                     max([q.get("lat") or 0
                                                          for q in rep["placement"]] or [0]) or 0)
        out["pins_honoured"] = honoured(pins, rep.get("placement"))
        out["pins_applied_counter"] = rep.get("pins_applied")
        out["pins_rejected_counter"] = rep.get("pins_rejected")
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