"""Copy the 22 usable cases out of runs/casefix/all22 into a small, self-contained
input tree, so an evaluation never touches a 1.5 GB scratch directory.

Per kernel: ``dfg.xml``, ``arch.json``, ``mem_alloc.txt``, ``dims`` and up to
``--ntr`` traces.  Traces are the bulk (microspeech ships 2688 of them, 646 MB);
one broken bitstream fails every trace alike, so a cap of 40 keeps the verdict
and costs 0.8 s instead of two minutes.
"""

import hashlib
import json
import os
import re
import shutil
import sys

from . import paths, split

RE_TRACE = re.compile(r"_trace_(\d+)\.txt$")
FILES = ("dfg.xml", "arch.json", "mem_alloc.txt", "dims")


def sha(path, n=16):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:n]


def traces(src, limit):
    d = os.path.join(src, "trace_build", "memtraces")
    if not os.path.isdir(d):
        return []
    fs = [f for f in os.listdir(d) if RE_TRACE.search(f)]
    fs.sort(key=lambda f: int(RE_TRACE.search(f).group(1)))
    return [os.path.join(d, f) for f in fs[:limit]]


def distill(kernels, ntr=split.NTR, src_root=None, dst=None, force=False, verbose=True):
    src_root = src_root or paths.ALL22
    dst = dst or paths.DATA
    paths.ensure(dst)
    manifest = {"ntr": ntr, "source": src_root, "kernels": {}}
    for k in kernels:
        src, out = os.path.join(src_root, k), os.path.join(dst, k)
        if not os.path.isdir(src):
            return {"ok": False, "error": "no such kernel dir: %s" % src}
        missing = [f for f in FILES if not os.path.isfile(os.path.join(src, f))]
        if missing:
            return {"ok": False, "error": "%s is missing %s" % (k, missing)}
        tr = traces(src, ntr)
        if not tr:
            return {"ok": False, "error": "%s has no traces" % k}
        if force or not os.path.isdir(out):
            shutil.rmtree(out, ignore_errors=True)
            os.makedirs(os.path.join(out, "traces"))
            for f in FILES:
                shutil.copy(os.path.join(src, f), out)
        os.makedirs(os.path.join(out, "traces"), exist_ok=True)
        have = set(os.listdir(os.path.join(out, "traces")))
        for t in tr:
            b = os.path.basename(t)
            if b not in have:
                shutil.copy(t, os.path.join(out, "traces", b))
        manifest["kernels"][k] = {
            "dfg": sha(os.path.join(out, "dfg.xml")),
            "arch": sha(os.path.join(out, "arch.json")),
            "mem_alloc": sha(os.path.join(out, "mem_alloc.txt")),
            "dims": open(os.path.join(out, "dims")).read().split()[:4],
            "traces": len(tr),
        }
        if verbose:
            print("  %-14s %s  traces=%d" % (k, " ".join(manifest["kernels"][k]["dims"]), len(tr)))
    with open(os.path.join(dst, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=1, sort_keys=True)
        fh.write("\n")
    return {"ok": True, "manifest": manifest}


if __name__ == "__main__":
    ks = sys.argv[1:] or list(split.kernels("all"))
    r = distill(ks, force=True)
    if not r["ok"]:
        sys.exit(r["error"])
    tot = sum(v["traces"] for v in r["manifest"]["kernels"].values())
    print("\n%d kernels, %d traces -> %s" % (len(r["manifest"]["kernels"]), tot, paths.DATA))
