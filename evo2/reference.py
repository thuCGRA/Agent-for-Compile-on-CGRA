"""The frozen per-kernel reference, and the anchors derived from it.

`bound` (structural lower bound) and `ii_ref` (what PathFinder achieves) come
from the archived grid run -- ``exp/2026-12-03-place-route-grid/table_wide.csv``,
columns ``ii_lower_bound_mapper`` and ``PF+PF II``.  The per-placer outcomes in
that table are kept too, so the score's two anchors can be *recomputed* instead
of typed in, and a change to the formula shows up as a mismatch.

``--verify-bin`` re-derives bound and ii_ref with the binaries in ``EVO2_BINS``
on the cases you name.  Run it after any rebuild: it is the only way to learn
that a ported mapper no longer agrees with the archive before you spend a day
evolving against it.
"""

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import paths, runner, split

TABLE = os.path.join(paths.ROOT, "exp", "2026-12-03-place-route-grid", "table_wide.csv")


def sha(path, n=16):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def build(table=TABLE, out_path=None):
    from . import fitness

    kernels = {}
    with open(table, newline="") as fh:
        for r in csv.DictReader(fh):
            kernels[r["kernel"]] = {
                "bound": int(r["ii_lower_bound_mapper"]),
                "ii_ref": int(r["PF+PF II"]),
                "nodes": int(r["nodes"]),
                "pf_s": float(r["PF+PF place_s"]),
                "cp_sat_ii": int(r["CP-SAT+PF II"]),
                "cp_sat_result": r["CP-SAT+PF result"],
            }
    missing = [k for k in split.kernels("all") if k not in kernels]
    if missing:
        sys.exit("table %s is missing %s" % (table, missing))

    meta = {
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": os.path.relpath(table, paths.ROOT),
        "note": "bound = max(ResMinII, RecMinII, UserGivenII); ii_ref = PathFinder's own II",
        "provenance": {f: sha(os.path.join(paths.BINS, f)) for f in
                       ("cgra_xml_mapper", "hycube_simulator")
                       if os.path.isfile(os.path.join(paths.BINS, f))},
        "kernels": kernels,
        "anchors": fitness.anchors({"kernels": kernels}),
    }
    with open(out_path or paths.REFERENCE, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1, sort_keys=True)
        fh.write("\n")
    return meta


def load(meta_path=None):
    with open(meta_path or paths.REFERENCE, encoding="utf-8") as fh:
        return json.load(fh)


def verify_bin(kernels, timeout=1200.0, bins=None):
    """Run PathFinder itself and compare against the frozen table."""
    meta = load()
    ref = meta["kernels"]
    bins = bins or paths.BINS
    rows = []
    for k in kernels:
        d = tempfile.mkdtemp(prefix="pfref-", dir=paths.ensure(os.path.join(paths.WORK, "tmp")))
        try:
            shutil.copy(os.path.join(paths.DATA, k, "dfg.xml"), d)
            shutil.copy(os.path.join(paths.DATA, k, "arch.json"), d)
            x, y, _, _ = runner.dims_of(k)
            t0 = time.time()
            r = subprocess.run(
                [os.path.join(bins, "cgra_xml_mapper"),
                 "-d", "dfg.xml", "-j", "arch.json",
                 "-x", str(x), "-y", str(y), "-i", "0", "-t", "HyCUBE_4REG", "-m", "0"],
                cwd=d, capture_output=True, text=True, timeout=timeout)
            log = (r.stdout or "") + (r.stderr or "")
            ini = runner.initial_ii(log)
            m = runner.RE_SUCCESS.search(log)
            got = int(m.group(1)) if m else None
            rows.append({"kernel": k, "table_bound": ref[k]["bound"],
                         "bound": ini[0] if ini else None,
                         "table_ii": ref[k]["ii_ref"], "ii": got,
                         "s": round(time.time() - t0, 2),
                         "agree": (ini is not None and ini[0] == ref[k]["bound"]
                                   and got == ref[k]["ii_ref"])})
        finally:
            shutil.rmtree(d, ignore_errors=True)
    return rows


def measure(kernels, bins=None, timeout=1800.0, jobs=4):
    """Measure bound and ii_ref with the binary we will actually score with.

    The archived table stays as a cross-check; the numbers a candidate is judged
    against have to come from the same binary that judges it, or a difference in
    the backend shows up as a fake improvement.
    """
    from concurrent.futures import ThreadPoolExecutor

    bins = bins or paths.BINS
    meta = load()
    todo = list(kernels)

    def one(k):
        d = tempfile.mkdtemp(prefix="meas-", dir=paths.ensure(os.path.join(paths.WORK, "tmp")))
        try:
            shutil.copy(os.path.join(paths.DATA, k, "dfg.xml"), d)
            shutil.copy(os.path.join(paths.DATA, k, "arch.json"), d)
            x, y, _, _ = runner.dims_of(k)
            t0 = time.time()
            r = subprocess.run(
                [os.path.join(bins, "cgra_xml_mapper"),
                 "-d", "dfg.xml", "-j", "arch.json",
                 "-x", str(x), "-y", str(y), "-i", "0", "-t", "HyCUBE_4REG", "-m", "0"],
                cwd=d, capture_output=True, text=True, timeout=timeout)
            log = (r.stdout or "") + (r.stderr or "")
            ini = runner.initial_ii(log)
            m = runner.RE_SUCCESS.search(log)
            return {"kernel": k, "bound": ini[0] if ini else None,
                    "ii": int(m.group(1)) if m else None, "s": round(time.time() - t0, 1)}
        finally:
            shutil.rmtree(d, ignore_errors=True)

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        rows = list(ex.map(one, todo))
    for r in rows:
        k = r["kernel"]
        old = meta["kernels"][k]
        old.setdefault("archived_ii_ref", old["ii_ref"])
        old.setdefault("archived_bound", old["bound"])
        if r["bound"] is None or r["ii"] is None:
            print("  %-14s FAILED to map, keeping archived values" % k)
            continue
        old["bound"], old["ii_ref"], old["measured_s"] = r["bound"], r["ii"], r["s"]
        print("  %-14s bound %d (archive %d)  II %d (archive %d)" % (
            k, r["bound"], old["archived_bound"], r["ii"], old["archived_ii_ref"]))
    from . import fitness
    meta["anchors"] = fitness.anchors({"kernels": meta["kernels"]})
    meta["measured"] = time.strftime("%Y-%m-%d %H:%M:%S")
    meta["provenance"] = {f: sha(os.path.join(bins, f)) for f in
                          ("cgra_xml_mapper", "hycube_simulator")
                          if os.path.isfile(os.path.join(bins, f))}
    with open(paths.REFERENCE, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1, sort_keys=True)
        fh.write("\n")
    return meta


if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv and argv[0] == "--measure":
        m = measure(argv[1:] or list(split.kernels("all")))
        print("\nanchors %s" % {k: round(v, 4) for k, v in m["anchors"].items()})
        sys.exit(0)
    if argv and argv[0] == "--verify-bin":
        rows = verify_bin(argv[1:] or list(split.FIT))
        bad = sum(0 if r["agree"] else 1 for r in rows)
        for r in rows:
            print("%-14s bound %s/%s  II %s/%s  %6.1fs  %s" % (
                r["kernel"], r["bound"], r["table_bound"], r["ii"], r["table_ii"],
                r["s"], "ok" if r["agree"] else "DISAGREES"))
        print("\n%d/%d agree with the archive" % (len(rows) - bad, len(rows)))
        sys.exit(1 if bad else 0)
    meta = build()
    print("wrote %s: %d kernels, anchors %s, binaries %s"
          % (paths.REFERENCE, len(meta["kernels"]),
             {k: round(v, 4) for k, v in meta["anchors"].items()}, meta["provenance"]))
    for k in split.kernels("fit") + split.kernels("holdout"):
        r = meta["kernels"][k]
        print("  %-14s nodes=%-3d bound=%d ii_ref=%d  d=%d" % (
            k, r["nodes"], r["bound"], r["ii_ref"], r["ii_ref"] - r["bound"]))
