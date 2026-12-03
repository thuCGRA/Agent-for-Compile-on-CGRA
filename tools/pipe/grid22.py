#!/usr/bin/env python3
"""Every placer x every router on the 22 cases.

    placers   pf     PathFinder (`-m 0`, from its own lower bound, II+1 on failure)
              sa     the C++ annealer (`-m 1`)
              cpsat  tools/ilp/ilp_mapper.py, from the mapper's lower bound upwards
    routers   pf     the mapper's estimate + route + negotiation loop with every
                     node narrowed to its pin (`--pins_mode 7`), pins `node x y t`
              mrrg   tools/ilp/mrrg_router.py, then the mapper replays the port
                     chains (`--pins_mode 6 --port-path`) to emit the bitstream

The placer decides the II; the router gets that II and may not change it.  The
hand-over is the placement only (`node x y t`).  Both mapper-backed placers
also route while they place, so their own bitstream is simulated too and kept
as the reference row `router = joint`.

One process per kernel (`run`), so kernels can be spread over cores with xargs;
`report` merges the per-kernel rows into one CSV.

    grid22.py run <kernel> [--out runs/grid22] [--time-limit 900] ...
    grid22.py report [--out runs/grid22]
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path[:0] = [TOOLS, os.path.join(TOOLS, "casefix"), os.path.join(TOOLS, "ilp")]
from sol import adapt, schema                       # noqa: E402
from pipe.problem import Problem                    # noqa: E402
from pipe import routing                            # noqa: E402
import split_vs_joint as svj                        # noqa: E402

RE_OK = re.compile(r"Map Success with II = (\d+)")
RE_BOUND = re.compile(r"Initial target II = (\d+) \(ResMin II = (\d+) , RecMin II = (\d+)")
RE_PLACE = re.compile(r"^### PLACE\s+(\d+)\s+(\d+)\s+(\d+)\s+(-?\d+)\s+(-?\d+)", re.M)
RE_SAPIN = re.compile(r"^SAPIN\s+(\d+)\s+(\S+)\s+(-?\d+)\s*$", re.M)
RE_PE = re.compile(r"_X(\d+)_Y(\d+)-T(\d+)$")
RE_ITER = re.compile(r"_Iter=(\d+)\.routeInfo\.log$")
RE_TARGET = re.compile(r"Current target II = (\d+)")
RE_FAILFAST = re.compile(r"FAILFAST: infeasible at II = (\d+)")
RE_WHY = re.compile(r"(?:INJECT|PINONLY|PIN|PORTPATH|EMITCHK|MEMORD): (.+)$", re.M)
RE_ILP_II = re.compile(r"^II = (\d+)\s+(.*)$", re.M)
RE_SIM = re.compile(r"Matches::\s*(\d+)\s*,\s*Mismatches::\s*(\d+)")
RE_STATUS = re.compile(r"\b(OPTIMAL|FEASIBLE|INFEASIBLE|UNKNOWN|INVALID)\b")

COLUMNS = ["kernel", "nodes", "placer", "router", "mii_mapper", "ii",
           "place_status", "place_s", "route_status", "route_s", "emit_s",
           "map_total_s", "sim_s", "traces", "matches", "mismatches",
           "no_result", "verdict", "fail_stage", "error",
           "placement_same_as_pf", "route_rounds", "place_first_solution_s",
           "place_gap", "route_first_solution_s", "route_gap", "reused_from",
           "mapper_sha", "sim_sha"]
ORDER = [("pf", "joint"), ("pf", "pf"), ("pf", "mrrg"), ("sa", "joint"),
         ("sa", "pf"), ("sa", "mrrg"), ("cpsat", "pf"), ("cpsat", "mrrg"),
         ("pf", "pf+lat"), ("sa", "pf+lat"), ("cpsat", "pf+lat")]


def sha16(path):
    return hashlib.sha256(io.open(path, "rb").read()).hexdigest()[:16]


def fresh(path):
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    return path


def tail(text, n=160):
    return " ".join((text or "").strip().split())[-n:]


def progress(path):
    if not os.path.isfile(path):
        return {}
    try:
        p = json.load(io.open(path, encoding="utf-8"))
    except ValueError:
        return {}
    return {"status": p.get("status", ""), "first": p.get("first_solution_at"),
            "gap": p.get("gap"), "cpu_share": p.get("cpu_share")}


def key_of(pl):
    blob = json.dumps([pl["ii"], sorted((p["node"], p["x"], p["y"], p["t"], p.get("lat"))
                                         for p in pl["placement"])])
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def slots_of(pl):
    return sorted((p["node"], p["x"], p["y"], p["t"]) for p in pl["placement"])


# ------------------------------------------------------------------- simulate

def simulate(binp, kdir, dims, cwd, ntr, args):
    X, Y, NB, BS = dims
    tr = svj.traces_of(kdir, ntr)
    tm = tmm = bad = 0
    err = ""
    t0 = time.time()
    for t in tr:
        _rc, out, _w = svj.run([os.path.join(args.binaries, "hycube_simulator"),
                                "-c", binp, "-d", t,
                                "-a", os.path.join(kdir, "mem_alloc.txt"),
                                "-m", str(NB * BS), "-x", str(X), "-y", str(Y),
                                "-t", "1"], cwd, args.sim_timeout,
                               {"SIMCAP": str(args.simcap)})
        m = RE_SIM.search(out)
        if not m:
            bad += 1
            why = re.findall(r"Assertion.*failed|SIMCAP.*|[Ee]rror.*", out)
            err = (why[0] if why else tail(out, 120))[:160]
            if bad >= 3:            # a broken bitstream fails every trace alike
                break
        else:
            tm += int(m.group(1))
            tmm += int(m.group(2))
    res = {"traces": len(tr), "matches": tm, "mismatches": tmm, "no_result": bad,
           "sim_s": round(time.time() - t0, 2)}
    if not tr:
        res.update(verdict="FAIL", fail_stage="sim", error="no traces")
    elif bad:
        res.update(verdict="FAIL", fail_stage="sim", error=err)
    elif tmm or not tm:
        res.update(verdict="FAIL", fail_stage="sim",
                   error="%d wrong value(s)" % tmm)
    else:
        res.update(verdict="PASS", fail_stage="", error="")
    return res


def bin_in(d, ii=None):
    bins = sorted(f for f in os.listdir(d) if f.endswith(".bin"))
    if ii is not None:
        bins = [f for f in bins if "_II=%d_" % ii in f] or bins
    return os.path.join(d, bins[0]) if bins else None


# -------------------------------------------------------------------- placers

def place_mapper(name, method, kdir, dims, w, ntr, args):
    """PathFinder or SA.  Both also route, so their bitstream is the joint row."""
    X, Y = dims[:2]
    d = fresh(os.path.join(w, "place_" + name))
    for f in ("dfg.xml", "arch.json"):
        shutil.copy(os.path.join(kdir, f), d)
    rc, out, wall = svj.run([os.path.join(args.binaries, "cgra_xml_mapper"),
                             "-d", "dfg.xml", "-j", "arch.json",
                             "-x", str(X), "-y", str(Y), "-i", "0",
                             "-t", "HyCUBE_4REG", "-m", str(method)], d,
                            args.place_timeout,
                            {"PLACEDUMP": "1", "SA_SEED": str(args.seed)})
    io.open(os.path.join(d, "map.log"), "w", encoding="utf-8").write(out)
    res = {"placer": name, "place_s": round(wall, 2), "placement": [], "ii": None}
    mb = RE_BOUND.search(out)
    if mb:
        res["mii"] = int(mb.group(1))
    tried = RE_TARGET.findall(out)
    res["note"] = "II tried: %s" % ",".join(sorted(set(tried), key=int))
    ok = RE_OK.findall(out)
    if not ok:
        res.update(place_status="TIMEOUT" if rc == "timeout" else "FAIL",
                   error="no mapping (rc=%s): %s" % (rc, tail(out, 100)))
        return res
    ii = int(ok[-1])
    got = {}
    if name == "pf":
        for n, x, y, t, lat in RE_PLACE.findall(out):
            got[int(n)] = (int(x), int(y), int(t), int(lat))
    else:
        for n, pe, lat in RE_SAPIN.findall(out):
            m = RE_PE.search(pe.replace("|", ""))
            if m:
                got[int(n)] = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(lat))
    lat_ok = all(v[3] >= 0 and v[3] % ii == v[2] for v in got.values())
    res["placement"] = [dict({"node": n, "x": v[0], "y": v[1], "t": v[2]},
                             **({"lat": v[3]} if lat_ok else {}))
                        for n, v in sorted(got.items())]
    res.update(place_status="OK" if got else "FAIL", ii=ii,
               error="" if got else "mapped but no placement dump")
    its = [int(RE_ITER.search(f).group(1)) for f in os.listdir(d) if RE_ITER.search(f)]
    joint = {"route_status": "(joint)", "route_s": 0.0, "emit_s": 0.0,
             "route_rounds": (max(its) + 1) if its else None}
    binp = bin_in(d, ii)
    if rc != 0 or not binp:
        joint.update(verdict="FAIL", fail_stage="emit",
                     error="rc=%s, %s" % (rc, "no bitstream" if not binp else tail(out, 80)))
    else:
        joint.update(simulate(binp, kdir, dims, d, ntr, args))
    res["joint"] = joint
    return res


def place_cpsat(kdir, dims, w, start_ii, args):
    d = fresh(os.path.join(w, "place_cpsat"))
    pins = os.path.join(d, "pins.txt")
    prog = os.path.join(d, "progress.json")
    last = start_ii + args.ii_span
    rc, out, wall = svj.run([sys.executable, os.path.join(TOOLS, "ilp", "ilp_mapper.py"),
                             "--dfg", os.path.join(kdir, "dfg.xml"),
                             "--arch", os.path.join(kdir, "arch.json"),
                             "--ii", str(start_ii), "--max-ii", str(last),
                             "--hops", "4", "--time-limit", str(args.time_limit),
                             "-o", pins], d,
                            (args.ii_span + 1) * (args.time_limit + 600),
                            {"ILP_PROGRESS": prog})
    io.open(os.path.join(d, "solve.log"), "w", encoding="utf-8").write(out)
    res = {"placer": "cpsat", "place_s": round(wall, 2), "placement": [],
           "ii": None, "mii": start_ii}
    steps, ii, status = [], None, "FAIL"
    for sii, text in RE_ILP_II.findall(out):
        m = RE_STATUS.search(text)
        st = m.group(1) if m else "FAILED"
        steps.append("%s:%s" % (sii, st))
        if "FAILED" not in text and st in ("OPTIMAL", "FEASIBLE"):
            ii, status = int(sii), st
    res["note"] = "II tried: " + " ".join(steps)
    p = progress(prog)
    res["first"], res["gap"] = p.get("first"), p.get("gap")
    if ii is None or not os.path.isfile(pins):
        res.update(place_status="TIMEOUT" if rc == "timeout" else
                   ("UNKNOWN" if any(s.endswith("UNKNOWN") for s in steps) else "INFEASIBLE"),
                   error="no placement for II %d..%d (%s)" % (start_ii, last,
                                                               " ".join(steps) or tail(out, 100)))
        return res
    got = {}
    for line in io.open(pins, encoding="utf-8"):
        f = line.split("#", 1)[0].split()
        if len(f) >= 4:
            got[int(f[0])] = (int(f[1]), int(f[2]), int(f[3]),
                              int(f[4]) if len(f) > 4 else None)
    lat_ok = all(v[3] is not None and v[3] >= 0 and v[3] % ii == v[2] for v in got.values())
    res["placement"] = [dict({"node": n, "x": v[0], "y": v[1], "t": v[2]},
                             **({"lat": v[3]} if lat_ok else {}))
                        for n, v in sorted(got.items())]
    res.update(place_status=status, ii=ii, error="")
    return res


# -------------------------------------------------------------------- routers

def write_pins(pl, path, with_lat):
    lat = with_lat and all("lat" in p for p in pl["placement"])
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(u"# node x y t%s\n" % (" lat" if lat else ""))
        for p in pl["placement"]:
            f.write(u"%d %d %d %d%s\n" % (p["node"], p["x"], p["y"], p["t"],
                                          (" %d" % p["lat"]) if lat else ""))
    return lat


def route_pf(kdir, dims, w, tag, pl, with_lat, ntr, args):
    X, Y = dims[:2]
    ii = pl["ii"]
    d = fresh(os.path.join(w, tag))
    for f in ("dfg.xml", "arch.json"):
        shutil.copy(os.path.join(kdir, f), d)
    had_lat = write_pins(pl, os.path.join(d, "pins.txt"), with_lat)
    if with_lat and not had_lat:
        return {"route_status": "SKIP", "verdict": "SKIP", "fail_stage": "route",
                "error": "the placer gave no absolute times"}
    rc, out, wall = svj.run([os.path.join(args.binaries, "cgra_xml_mapper"),
                             "-d", "dfg.xml", "-j", "arch.json",
                             "-x", str(X), "-y", str(Y), "-i", str(ii),
                             "-t", "HyCUBE_4REG", "-m", "0",
                             "--pins", "pins.txt", "--pins_mode", "7"], d,
                            args.map_timeout)
    io.open(os.path.join(d, "map.log"), "w", encoding="utf-8").write(out)
    its = [int(RE_ITER.search(f).group(1)) for f in os.listdir(d) if RE_ITER.search(f)]
    res = {"route_s": round(wall, 2), "emit_s": 0.0,
           "route_rounds": (max(its) + 1) if its else None}
    ok = RE_OK.findall(out)
    why = RE_WHY.findall(out)
    if not ok:
        res.update(route_status="TIMEOUT" if rc == "timeout" else "FAIL",
                   verdict="FAIL", fail_stage="route",
                   error=(why[-1] if why else "no mapping (rc=%s): %s" % (rc, tail(out, 80)))[:200])
        return res
    if int(ok[-1]) != ii:
        res.update(route_status="FAIL", verdict="FAIL", fail_stage="route",
                   error="mapped at II = %s, not the placement's %d" % (ok[-1], ii))
        return res
    binp = bin_in(d, ii)
    if rc != 0 or not binp:
        res.update(route_status="OK", verdict="FAIL", fail_stage="emit",
                   error="rc=%s, %s" % (rc, "no bitstream" if not binp else tail(out, 100)))
        return res
    res["route_status"] = "OK"
    res.update(simulate(binp, kdir, dims, d, ntr, args))
    return res


def route_mrrg(kdir, dims, w, tag, pl, ntr, args):
    X, Y = dims[:2]
    ii = pl["ii"]
    d = fresh(os.path.join(w, tag))
    prob = Problem(kdir)
    l1 = schema.Solution(kernel=prob.kernel, arch=prob.arch, xdim=prob.xdim,
                         ydim=prob.ydim, freedom="L1", ii=ii,
                         placement=[{"node": p["node"], "x": p["x"], "y": p["y"],
                                     "t": p["t"]} for p in pl["placement"]],
                         routing=[], provenance={"solver": pl["placer"]})
    prog = os.path.join(d, "progress.json")
    os.environ["MRRG_PROGRESS"] = prog
    res = {"emit_s": 0.0}
    l2 = None
    t0 = time.time()
    try:
        l2 = routing.mrrg(prob, l1, time_limit=args.time_limit, slack=1,
                          max_wrap=2, allow_long=True)
    except Exception as exc:                                   # noqa: BLE001
        msg = "%s: %s" % (type(exc).__name__, exc)
        m = RE_STATUS.search(msg)
        res.update(route_status=m.group(1) if m else
                   ("TIMEOUT" if "Timeout" in msg else "FAIL"),
                   verdict="FAIL", fail_stage="route", error=tail(msg, 200))
    res["route_s"] = round(time.time() - t0, 2)
    p = progress(prog)
    res["first"], res["gap"] = p.get("first"), p.get("gap")
    if l2 is None:
        if res.get("route_status") == "FAIL" and p.get("status"):
            res["route_status"] = p["status"]
        return res
    res["route_status"] = l2.provenance.get("router_status", "OK")
    l2.save(os.path.join(d, "solution.json"))
    for f in ("dfg.xml", "arch.json"):
        shutil.copy(os.path.join(kdir, f), d)
    write_pins(pl, os.path.join(d, "pins.txt"), False)
    adapt.to_portpath(l2, os.path.join(d, "portpath.txt"))
    rc, out, wall = svj.run([os.path.join(args.binaries, "cgra_xml_mapper"),
                             "-d", "dfg.xml", "-j", "arch.json",
                             "-x", str(X), "-y", str(Y), "-i", str(ii),
                             "-t", "HyCUBE_4REG", "-m", "0",
                             "--pins", "pins.txt", "--pins_mode", "6",
                             "--port-path", "portpath.txt"], d, args.map_timeout)
    io.open(os.path.join(d, "map.log"), "w", encoding="utf-8").write(out)
    res["emit_s"] = round(wall, 2)
    binp = bin_in(d, ii)
    if rc != 0 or not RE_OK.search(out) or not binp:
        why = RE_WHY.findall(out)
        res.update(verdict="FAIL", fail_stage="emit",
                   error=("rc=%s; %s" % (rc, why[-1] if why else tail(out, 100)))[:200])
        return res
    res.update(simulate(binp, kdir, dims, d, ntr, args))
    return res


# ------------------------------------------------------------------ one kernel

def run_kernel(k, args):
    kdir = os.path.join(args.root, k)
    dims = [int(v) for v in io.open(os.path.join(kdir, "dims")).read().split()[:4]]
    w = os.path.join(args.out, k)
    os.makedirs(w, exist_ok=True)
    ntr = args.traces_ms if k.startswith("microspeech") else args.traces
    nodes = len(Problem(kdir).nodes)
    shas = {"mapper_sha": sha16(os.path.join(args.binaries, "cgra_xml_mapper")),
            "sim_sha": sha16(os.path.join(args.binaries, "hycube_simulator"))}

    def cached(name, fn):
        path = os.path.join(w, name + ".json")
        if os.path.isfile(path) and not args.force:
            return json.load(io.open(path, encoding="utf-8"))
        t0 = time.time()
        res = fn()
        json.dump(res, io.open(path, "w", encoding="utf-8"), indent=1)
        print("[%s] %-18s %7.1fs  %s" % (k, name, time.time() - t0,
                                         res.get("verdict") or res.get("place_status")),
              flush=True)
        return res

    rows = []

    def add(pl, router, rt, same):
        r = {"kernel": k, "nodes": nodes, "placer": pl["placer"], "router": router,
             "mii_mapper": pl.get("mii"), "ii": pl.get("ii"),
             "place_status": pl.get("place_status"), "place_s": pl.get("place_s"),
             "placement_same_as_pf": same,
             "place_first_solution_s": pl.get("first"), "place_gap": pl.get("gap")}
        if not pl.get("placement"):
            r.update(verdict="FAIL", fail_stage="place", error=pl.get("error", ""),
                     map_total_s=pl.get("place_s"))
        else:
            r.update((c, rt.get(c)) for c in ("route_status", "route_s", "emit_s",
                                              "sim_s", "traces", "matches", "mismatches",
                                              "no_result", "verdict", "fail_stage", "error",
                                              "route_rounds", "reused_from"))
            r["route_first_solution_s"], r["route_gap"] = rt.get("first"), rt.get("gap")
            r["map_total_s"] = round((pl.get("place_s") or 0) + (rt.get("route_s") or 0)
                                     + (rt.get("emit_s") or 0), 2)
        r.update(shas)
        rows.append(r)
        json.dump(rows, io.open(os.path.join(w, "rows.json"), "w", encoding="utf-8"), indent=1)

    pf = cached("place_pf", lambda: place_mapper("pf", 0, kdir, dims, w, ntr, args))
    sa = cached("place_sa", lambda: place_mapper("sa", 1, kdir, dims, w, ntr, args))
    done = {}                       # placement key -> (placer, {router: result})

    def routed(pl):
        same = (bool(pf.get("placement")) and pl["ii"] == pf["ii"]
                and slots_of(pl) == slots_of(pf)) if pl.get("placement") else None
        if pl["placer"] in ("pf", "sa") and pl.get("placement"):
            add(pl, "joint", pl["joint"], same)
        if not pl.get("placement"):
            for router in ("pf", "mrrg"):
                add(pl, router, {}, same)
            return
        key = key_of(pl)
        if key in done:
            src, res = done[key]
            for router in ("pf", "mrrg", "pf+lat"):
                add(pl, router, dict(res[router], reused_from=src), same)
            return
        tag = pl["placer"]
        res = {
            "pf": cached("route_%s_pf" % tag, lambda: route_pf(
                kdir, dims, w, "route_%s_pf" % tag, pl, False, ntr, args)),
            "pf+lat": cached("route_%s_pflat" % tag, lambda: route_pf(
                kdir, dims, w, "route_%s_pflat" % tag, pl, True, ntr, args)),
            "mrrg": cached("route_%s_mrrg" % tag, lambda: route_mrrg(
                kdir, dims, w, "route_%s_mrrg" % tag, pl, ntr, args)),
        }
        done[key] = (tag, res)
        for router in ("pf", "mrrg", "pf+lat"):
            add(pl, router, res[router], same)

    routed(pf)
    routed(sa)
    start = pf.get("mii") or sa.get("mii") or 0
    cp = cached("place_cpsat", lambda: place_cpsat(kdir, dims, w, start, args))
    routed(cp)
    io.open(os.path.join(w, "finished"), "w").write(u"%s\n" % time.strftime("%F %T"))
    print("[%s] finished, %d row(s)" % (k, len(rows)), flush=True)


def report(args):
    rows = []
    for k in sorted(os.listdir(args.out)):
        path = os.path.join(args.out, k, "rows.json")
        if os.path.isfile(path):
            rows += json.load(io.open(path, encoding="utf-8"))
    rank = dict((v, i) for i, v in enumerate(ORDER))
    rows.sort(key=lambda r: (r["nodes"], r["kernel"], rank.get((r["placer"], r["router"]), 99)))
    out = os.path.join(args.out, "table.csv")
    with io.open(out, "w", encoding="utf-8", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(COLUMNS)
        for r in rows:
            wr.writerow(["" if r.get(c) is None else r.get(c) for c in COLUMNS])
    print("%d row(s) from %d kernel(s) -> %s" % (
        len(rows), len(set(r["kernel"] for r in rows)), out))
    for r in rows:
        if r["router"] == "pf+lat":
            continue
        print("%-14s %3s %-6s %-6s II=%-3s place=%-9s %8ss route=%-10s %8ss emit=%6ss %-5s %s" % (
            r["kernel"], r["nodes"], r["placer"], r["router"], r.get("ii") or "-",
            r.get("place_status"), r.get("place_s"), r.get("route_status") or "-",
            r.get("route_s") if r.get("route_s") is not None else "-",
            r.get("emit_s") if r.get("emit_s") is not None else "-",
            r.get("verdict"),
            ("%s/%s" % (r.get("matches"), r.get("mismatches"))) if r.get("verdict") == "PASS"
            else ("[%s] %s" % (r.get("fail_stage"), (r.get("error") or "")[:70]))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("run", "report"))
    ap.add_argument("kernels", nargs="*")
    ap.add_argument("--root", default=os.path.join(ROOT, "runs/casefix/all22"))
    ap.add_argument("--binaries", default=os.path.join(ROOT, "runs/casefix/bin_split"))
    ap.add_argument("--out", default=os.path.join(ROOT, "runs/grid22"))
    ap.add_argument("--time-limit", type=float, default=900.0,
                    help="CP-SAT limit per solve (per II for the placer)")
    ap.add_argument("--ii-span", type=int, default=3,
                    help="the CP-SAT placer tries the lower bound .. lower bound + span")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--place-timeout", type=float, default=3600.0)
    ap.add_argument("--map-timeout", type=float, default=1800.0)
    ap.add_argument("--sim-timeout", type=float, default=600.0)
    ap.add_argument("--simcap", type=int, default=2000000)
    ap.add_argument("--traces", type=int, default=100000)
    ap.add_argument("--traces-ms", type=int, default=40,
                    help="trace cap for the microspeech kernels")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    args.root, args.binaries, args.out = [os.path.abspath(v) for v in
                                          (args.root, args.binaries, args.out)]
    os.environ.update(CP_SAT_THREADS=str(args.threads), CP_SAT_SEED=str(args.seed),
                      MRRG_WORKERS=str(args.threads), MRRG_INTERLEAVE="0",
                      SA_SEED=str(args.seed), OMP_NUM_THREADS="1", PIN_LAT="0")
    if args.cmd == "report":
        return report(args)
    for k in args.kernels:
        run_kernel(k, args)


if __name__ == "__main__":
    main()
