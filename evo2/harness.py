"""Evaluate one candidate: ask it for placements, route them, simulate, score.

The frozen half.  A candidate supplies ``place(prob)``; everything here is ours.

Budget model: each kernel gets a *deterministic* CP-SAT budget (`det_budget`),
which is reproducible whatever else is running on the machine, plus a wall-clock
hard stop at ``wall_scale * det_budget`` so a pathological program cannot hold
the queue.  ``calibrate.py`` measures the ratio between the two.

Caching is keyed on the candidate's source bytes, the kernel, the budget and the
backend binaries, so the same program always gets the same score -- without it,
the search's own selections stop being meaningful.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

from . import fitness, paths, pins, reference, runner, split

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "_run_program.py")
CALIB = os.path.join(HERE, "calibration.json")

# Every child gets the same reproducibility knobs as the evaluator itself; a
# candidate that shells out to the CP-SAT model must not see a different seed
# than the one the reference values were measured with.
CHILD_ENV = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0",
             "CP_SAT_THREADS": "1", "CP_SAT_INTERLEAVE": "0"}

NODE_START = re.compile(r"<Node\s+([^>]*)>", re.S)
NODE_IDX = re.compile(r'idx\s*=\s*"?(\d+)"?')
NODE_OP = re.compile(r"<OP>\s*([^<\s]+)\s*</OP>")


def wall_scale():
    try:
        return float(json.load(open(CALIB))["wall_scale"])
    except Exception:
        return split.WALL_SCALE


def _sha_bytes(b):
    return hashlib.sha256(b).hexdigest()[:16]


def _dfg_ops(path):
    """node id -> operator.  The DFG "XML" is malformed, so this is regex work."""
    text = open(path, encoding="utf-8", errors="replace").read()
    starts = list(NODE_START.finditer(text))
    ops = {}
    for i, m in enumerate(starts):
        a = NODE_IDX.search(m.group(1))
        if not a:
            continue
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        o = NODE_OP.search(text, m.end(), end)
        ops[int(a.group(1))] = o.group(1) if o else ""
    return ops


def problem_for(kernel, meta, det, wall, workdir):
    kdir = os.path.join(paths.DATA, kernel)
    x, y, banks, bsize = runner.dims_of(kernel)
    ref = meta["kernels"][kernel]
    prob = {
        "kernel": kernel,
        "dfg": os.path.join(kdir, "dfg.xml"),
        "arch": os.path.join(kdir, "arch.json"),
        "dims": [x, y],
        "bound": ref["bound"],
        "incumbent_ii": ref["ii_ref"],
        "det_budget": det,
        "wall_budget": wall,
        "workdir": workdir,
        "python": paths.PY,
        "ilp_mapper": paths.ILP,
    }
    ops = _dfg_ops(prob["dfg"])
    prob["nodes"] = sorted(ops)
    prob["ops"] = {str(k): v for k, v in sorted(ops.items())}
    return prob


def _cache_key(src_bytes, kernel, det, ntr, meta):
    return "|".join([_sha_bytes(src_bytes), kernel, "%.3f" % det, str(ntr),
                     meta["provenance"].get("cgra_xml_mapper", "?"),
                     meta["provenance"].get("hycube_simulator", "?")])


def evaluate(program_path, kernels=None, meta=None, det=None, ntr=None,
             wall=None, use_cache=True, verbose=True, keep_work=False):
    meta = meta or reference.load()
    kernels = list(kernels or split.kernels("fit"))
    det = split.DET_FIT if det is None else det
    ntr = split.NTR if ntr is None else ntr
    scale = wall_scale()
    wall = (det * scale) if wall is None else wall

    # the per-kernel subprocesses run with cwd=<their own dir>; a relative
    # program path would resolve against it and every kernel would fail to import
    program_path = os.path.abspath(program_path)
    src = open(program_path, "rb").read()
    work = paths.ensure(os.path.join(paths.WORK, "eval"))
    # unique per invocation: two evaluations running at once (famou workers, a
    # manual check) must not delete each other's scaffolding.  Reuse is what the
    # placement cache is for, not the work directory.
    wd = os.path.join(work, "wd_%s_%d" % (_sha_bytes(src + repr((kernels, det, ntr)).encode()),
                                          os.getpid()))
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(wd)

    probs = [problem_for(k, meta, det, wall, os.path.join(wd, k)) for k in kernels]
    for k in kernels:
        os.makedirs(os.path.join(wd, k), exist_ok=True)

    t0 = time.time()
    # One subprocess per kernel, CONC of them at a time.  Every solve carries its
    # own deterministic budget, so running side by side changes the wall clock and
    # nothing else.  Serially, a 14-kernel suite at det=90 takes twenty minutes and
    # the search would never finish a day of iterations.
    conc = int(os.environ.get("EVO2_CONC", split.CONC))

    pdir = paths.ensure(os.path.join(paths.WORK, "cache"))

    def place_key(prob):
        return "place_" + _sha_bytes(src) + "|" + prob["kernel"] + "|%.1f" % det

    def one(prob):
        k = prob["kernel"]
        ck = os.path.join(pdir, place_key(prob) + ".json")
        if use_cache and os.path.isfile(ck):
            try:
                g = json.load(open(ck))
                g["placement_source"] = "cache"
                return k, g
            except ValueError:
                os.remove(ck)
        # prob["workdir"] IS this kernel's directory.  Taking dirname here made
        # all fourteen kernels share one prob.json/placement.json, so whichever
        # child wrote last decided the others' verdicts -- and the set of kernels
        # that "failed" changed from run to run.
        d = prob["workdir"]
        os.makedirs(d, exist_ok=True)
        pp, rp = os.path.join(d, "prob.json"), os.path.join(d, "placement.json")
        json.dump([prob], open(pp, "w"))
        # The CP-SAT solve is the only expensive step here (tens of seconds to
        # two minutes per kernel), so the placement is cached by
        # (program, kernel, budget).  Without that, re-judging one program costs
        # as much as judging a new one and the island's elites never converge.
        r = None
        try:
            r = subprocess.run([paths.PY, RUNNER, "--program", program_path,
                                "--probs", pp, "--out", rp],
                               cwd=d, timeout=prob["wall_budget"] + 180.0,
                               env=dict(os.environ, **CHILD_ENV),
                               capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return k, {"error": "program timed out after %.0fs"
                                % (prob["wall_budget"] + 180.0)}
        except Exception as exc:
            return k, {"error": "could not start the program: %r" % (exc,)}
        try:
            g = json.load(open(rp))[k]
        except Exception as exc:
            said = ((getattr(r, "stdout", "") or "") + (getattr(r, "stderr", "") or "")).strip()
            return k, {"error": "no placement for %s: %r; rc=%s; child said: %s"
                                % (k, exc, getattr(r, "returncode", "?"),
                                   " | ".join(said.splitlines()[-3:])[:400])}
        if use_cache and "error" not in g:
            json.dump(g, open(ck, "w"))
        g["placement_source"] = "run"
        return k, g

    got = {}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=conc) as ex:
        for k, v in ex.map(one, probs):
            got[k] = v
    run_note = "ran"

    records = []
    for k, p in zip(kernels, probs):
        rec = {"kernel": k, "ok": False, "ii": 0, "stage": "program", "error": "",
               "map_s": 0.0, "sim_s": 0.0, "source": "run", "note": ""}
        g = got.get(k)
        if g is None:
            rec["error"] = run_note
            records.append(rec)
            continue
        if "error" in g:
            rec.update(stage="program", error=g["error"][:300], note=g.get("trace", "")[-400:])
            records.append(rec)
            continue
        rec["note"] = g.get("note", "")
        try:
            rows = pins.normalise(g["pins"], nodes=p["nodes"])
        except Exception as exc:
            rec.update(stage="pins", error="%s: %s" % (type(exc).__name__, exc))
            records.append(rec)
            continue
        rec["ii"] = int(g.get("ii") or 0)
        if rec["ii"] < 1:
            rec.update(stage="pins", error="ii=%r, must be >= 1" % g.get("ii"))
            records.append(rec)
            continue

        key = _cache_key(src, k, det, ntr, meta)
        cpath = os.path.join(paths.ensure(os.path.join(paths.WORK, "cache")), key + ".json")
        if use_cache and os.path.isfile(cpath):
            try:
                c = json.load(open(cpath))
                c["source"] = "cache"
                c["note"] = rec["note"]
                records.append(c)
                continue
            except ValueError:
                os.remove(cpath)
        pins_path = os.path.join(wd, k, "pins.txt")
        pins.write(pins_path, rows)
        res = runner.map_and_sim(k, pins_path, rec["ii"], ntr=ntr,
                                 timeout_map=max(60.0, wall), timeout_sim=max(60.0, wall * 2),
                                 keep=(os.path.join(wd, k, "run") if keep_work else None))
        res["source"] = "run"
        res["note"] = rec["note"]
        res["det_budget"] = det
        res["ntr"] = ntr
        if use_cache:
            json.dump(res, open(cpath, "w"))
        records.append(res)

    scored = fitness.summarise(records, meta["kernels"])
    report = {
        "combined_score": scored["combined_score"],
        "validity": scored["validity"],
        "metrics": scored["metrics"],
        "kernels": records,
        "seconds": round(time.time() - t0, 1),
        "budget": {"det": det, "wall": wall, "ntr": ntr, "wall_scale": scale},
        "backend": meta["provenance"],
        "program_sha": _sha_bytes(src),
    }
    if verbose:
        for r in records:
            print("  %-14s %-4s ii=%-2s %-7s%s" % (
                r["kernel"], "OK" if r.get("ok") else "FAIL", r.get("ii") or "-",
                r.get("stage") or "",
                (" " + (r.get("error") or "")[:90]) if not r.get("ok") else ""))
        print("  -> combined %.4f  validity %.3f  (%d/%d ok, %d at bound, %.0fs)"
              % (report["combined_score"], report["validity"],
                 report["metrics"]["kernels_ok"], report["metrics"]["kernels"],
                 report["metrics"]["kernels_at_bound"], report["seconds"]))
    return report


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="score one program on a split")
    ap.add_argument("program")
    ap.add_argument("--split", default="fit", choices=["fit", "holdout", "all"])
    ap.add_argument("--kernels", default="",
                    help="comma-separated subset, e.g. trmm,mac (overrides --split)")
    ap.add_argument("--det", type=float, default=None)
    ap.add_argument("--ntr", type=int, default=None)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--keep-work", action="store_true")
    a = ap.parse_args()
    ks = [k.strip() for k in a.kernels.split(",") if k.strip()] or split.kernels(a.split)
    rep = evaluate(a.program, kernels=ks,
                   det=a.det if a.det is not None else split.budget(
                       "fit" if a.split != "holdout" else "holdout"),
                   ntr=a.ntr, use_cache=not a.no_cache, keep_work=a.keep_work)
    if a.json_out:
        json.dump(rep, open(a.json_out, "w"), indent=1)
    sys.exit(0 if rep["validity"] > 0 else 1)
