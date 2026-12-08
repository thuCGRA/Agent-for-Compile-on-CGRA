"""The frozen baseline: what PathFinder does, measured with the judging binary.

Every number a candidate is scored against comes from here, and everything here
comes from running PathFinder itself -- not from the archived grid table.  Two
reasons: the archived table was produced by a slightly different tree, and the
only time a measurement is trustworthy is when it uses the same binary that will
judge the candidates.

For each kernel this records

  bound      the structural lower bound the mapper prints (max(ResMin, RecMin, User))
  ii_ref     the II PathFinder reaches on its own
  t_ref      seconds it spends placing and routing (median of ``--repeat`` runs)
  pins       its own (x, y, t) for every node, read back out of routeInfo.log
  replay     whether pinning that placement back reproduces the same II

`replay` is the load-bearing check: if handing PathFinder its own answer does
not reproduce it, then no candidate's placement is meaningful and the pipeline
is broken.  It is also how the pin format was validated -- routeInfo's ``-T`` is
the phase in ``[0, ii)``, which is exactly what ``--pins_mode 7`` compares
against.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from . import paths, runner, scoring, split, version

RE_MAP = re.compile(r"node=(\d+),mapped=PE(?:_MEM)?_X(\d+)\|?_Y(\d+)\|?-T(\d+)")
NODE_START = re.compile(r"<Node\s+([^>]*)>", re.S)
NODE_IDX = re.compile(r'idx\s*=\s*"?(\d+)"?')


def sha(path, n=16):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def n_nodes(kernel):
    text = open(os.path.join(paths.DATA, kernel, "dfg.xml"), encoding="utf-8",
                errors="replace").read()
    return len({int(m.group(1)) for m in NODE_IDX.finditer(" ".join(
        m.group(1) for m in NODE_START.finditer(text)))})


def run_pf(kernel, timeout=900.0):
    """PathFinder with no pins: (ii, bound, seconds, pins)."""
    d = tempfile.mkdtemp(prefix="pf-", dir=paths.ensure(os.path.join(paths.WORK, "tmp")))
    try:
        shutil.copy(os.path.join(paths.DATA, kernel, "dfg.xml"), d)
        shutil.copy(os.path.join(paths.DATA, kernel, "arch.json"), d)
        x, y, _, _ = runner.dims_of(kernel)
        t0 = time.time()
        # -m 0, because a pinned run does not escalate II: PathFinder's own
        # search is what discovers that mac2 needs 5 and microspeech_1 needs 6.
        r = subprocess.run([paths.MAPPER, "-d", "dfg.xml", "-j", "arch.json",
                            "-x", str(x), "-y", str(y), "-i", "0",
                            "-t", "HyCUBE_4REG", "-m", "0"],
                           cwd=d, capture_output=True, text=True, timeout=timeout)
        secs = time.time() - t0
        log = (r.stdout or "") + (r.stderr or "")
        ini = runner.initial_ii(log)
        m = runner.RE_SUCCESS.search(log)
        pins = {}
        for f in sorted(os.listdir(d)):
            if "routeInfo" in f:
                for line in open(os.path.join(d, f), errors="replace"):
                    mm = RE_MAP.search(line)
                    if mm:
                        pins[int(mm.group(1))] = [int(mm.group(2)), int(mm.group(3)),
                                                  int(mm.group(4))]
        return {"ii": int(m.group(1)) if m else None,
                "bound": ini[0] if ini else None,
                "s": round(secs, 3), "pins": pins, "rc": r.returncode}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def replay(kernel, ii, pins):
    """Pin PathFinder's own placement back and see if it reproduces."""
    d = tempfile.mkdtemp(prefix="rp-", dir=paths.ensure(os.path.join(paths.WORK, "tmp")))
    try:
        shutil.copy(os.path.join(paths.DATA, kernel, "dfg.xml"), d)
        shutil.copy(os.path.join(paths.DATA, kernel, "arch.json"), d)
        with open(os.path.join(d, "pins.json"), "w") as fh:
            json.dump({"pins": [{"node": int(n), "x": int(pins[n][0]),
                                 "y": int(pins[n][1]), "t": int(pins[n][2])}
                                for n in sorted(pins)]}, fh)
        x, y, _, _ = runner.dims_of(kernel)
        t0 = time.time()
        r = subprocess.run([paths.MAPPER, "-d", "dfg.xml", "-j", "arch.json",
                            "-x", str(x), "-y", str(y), "-i", str(ii),
                            "-t", "HyCUBE_4REG", "-m", "3",
                            "--pins", "pins.json", "--pins_mode", "1",
                            "--report", "rep.json"],
                           cwd=d, capture_output=True, text=True, timeout=600)
        secs = time.time() - t0
        log = (r.stdout or "") + (r.stderr or "")
        m = runner.RE_SUCCESS.search(log)
        honoured = 0
        rp = os.path.join(d, "rep.json")
        if os.path.isfile(rp):
            try:
                rep = json.load(open(rp))
            except ValueError:
                rep = {}
            honoured = runner.honoured({int(n): tuple(pins[n]) for n in pins},
                                       rep.get("placement"))
        return {"ii": int(m.group(1)) if m else None, "s": round(secs, 3),
                "honoured": honoured, "of": len(pins)}

    finally:
        shutil.rmtree(d, ignore_errors=True)


def build(kernels=None, repeat=3, jobs=4, out_path=None):
    from concurrent.futures import ThreadPoolExecutor

    kernels = list(kernels or split.kernels("all"))

    def one(k):
        runs = [run_pf(k) for _ in range(max(1, repeat))]
        good = [r for r in runs if r["ii"]]
        if not good:
            print("  %-14s PATHFINDER FAILED TO MAP" % k)
            return k, None
        ii = good[0]["ii"]
        times = sorted(r["s"] for r in good)
        pins = good[0]["pins"]
        rp = replay(k, ii, pins)
        return k, {"bound": good[0]["bound"], "ii_ref": ii,
                   "t_ref": times[len(times) // 2],
                   "t_ref_all": times,
                   "nodes": n_nodes(k), "n_pins": len(pins),
                   "pins": {str(n): pins[n] for n in sorted(pins)},
                   "replay_ii": rp["ii"], "t_replay": rp["s"],
                   "replay_ok": rp["ii"] == ii}

    out = {}
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for k, v in ex.map(one, kernels):
            if v is None:
                continue
            out[k] = v
            print("  %-14s bound=%d ii=%d t_pf=%.2fs replay=%-4s %.2fs nodes=%d pins=%d"
                  % (k, v["bound"], v["ii_ref"], v["t_ref"],
                     v["replay_ok"], v["t_replay"], v["nodes"], v["n_pins"]))

    meta = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "kind": "pathfinder-native",
        "stamp": version.stamp(),
        "provenance": {f: sha(os.path.join(paths.BINS, f))
                       for f in ("cgra_xml_mapper", "hycube_simulator")
                       if os.path.isfile(os.path.join(paths.BINS, f))},
        "kernels": out,
        "anchors": scoring.anchors(out),
    }
    path = out_path or paths.REFERENCE
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1, sort_keys=True)
        fh.write("\n")
    return meta


def load(path=None):
    with open(path or paths.REFERENCE, encoding="utf-8") as fh:
        return json.load(fh)


if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv and argv[0] == "--build":
        rep = int(argv[1]) if len(argv) > 1 and argv[1].isdigit() else 3
        rest = [a for a in argv[1:] if not a.isdigit()]
        m = build(rest or None, repeat=rep)
        bad = [k for k, v in m["kernels"].items() if not v["replay_ok"]]
        print("\nwrote %s: %d kernels, anchor %.4f" % (paths.REFERENCE,
                                                       len(m["kernels"]),
                                                       m["anchors"].get("pathfinder", "-")))
        if bad:
            print("REPLAY MISMATCH: %s" % bad)
        raise SystemExit(1 if bad else 0)
    m = load()
    for k in split.kernels("all"):
        r = m["kernels"].get(k)
        if not r:
            print("  %-14s MISSING" % k)
            continue
        print("  %-14s nodes=%-3d bound=%d ii_ref=%d t_ref=%.2fs replay=%s"
              % (k, r["nodes"], r["bound"], r["ii_ref"], r["t_ref"], r["replay_ok"]))
    print("stamp %s" % m["stamp"])