"""Score one candidate on a split: place, route with PathFinder, simulate.

Frozen half.  A candidate supplies ``place(prob)``; it never decides whether its
own answer is good.

Three rules that are enforced here rather than asked for in prose:

* the backend is PathFinder, always.  A candidate whose source mentions another
  router is rejected before a single kernel runs, because a score produced with
  a different router says nothing about this track.
* the gate is our own: routed at the requested II, that II no worse than
  PathFinder's, and zero mismatches over the simulated traces.
* a cache entry is only reused when the program *and* the judged pipeline
  (``version.stamp()``) are unchanged, so a rebuilt mapper or a different CP-SAT
  thread count cannot silently inherit an old verdict.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time

from . import paths, reference, runner, scoring, split, version

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "_run_program.py")

CHILD_ENV = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0",
             "CP_SAT_THREADS": "1", "CP_SAT_INTERLEAVE": "0"}

# Words that mean the candidate is reaching for another router.  Deliberately
# blunt: a false positive costs one candidate, a false negative costs the run.
FORBIDDEN = ("mrrg", "tools.pipe", "tools/pile", "ilp_router", "routing.route",
             "networkx", "popen", "os.system", "os.spawn", "os.exec",
             "call_mapper", "subprocess", "cgra_xml_mapper", "ilp_mapper", "map_and_sim")

NODE_START = re.compile(r"<Node\s+([^>]*)>", re.S)
NODE_IDX = re.compile(r'idx\s*=\s*"?(\d+)"?')
NODE_OP = re.compile(r"<OP>\s*([^<\s]+)\s*</OP>")


def _sha_bytes(b):
    return hashlib.sha256(b).hexdigest()[:16]


def _strip_comments_and_docstrings(src_text):
    """Remove comments and module/class/function docstrings; keep executable code & string literals."""
    import ast, io, tokenize
    try:
        tree = ast.parse(src_text)
    except SyntaxError:
        return src_text
    doc_spans = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                c = node.body[0].value
                doc_spans.add((c.lineno, c.col_offset))
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src_text).readline):
            if tok.type == tokenize.COMMENT:
                continue
            if tok.type == tokenize.STRING and tok.start in doc_spans:
                continue
            out.append(tok.string)
    except tokenize.TokenError:
        return src_text
    return " ".join(out)


def forbidden_hits(src_text):
    low = _strip_comments_and_docstrings(src_text).lower()
    return [w for w in FORBIDDEN if w in low]


def _dfg_ops(path):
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


def problem_for(kernel, meta, place_timeout, workdir):
    kdir = os.path.join(paths.DATA, kernel)
    x, y, _, _ = runner.dims_of(kernel)
    ref = meta["kernels"][kernel]
    ops = _dfg_ops(os.path.join(kdir, "dfg.xml"))
    return {
        "kernel": kernel,
        "dfg": os.path.join(kdir, "dfg.xml"),
        "arch": os.path.join(kdir, "arch.json"),
        "dims": [x, y],
        "bound": ref["bound"],
        "incumbent_ii": ref["ii_ref"],
        "place_timeout": place_timeout,
        "workdir": workdir,
        "python": paths.PY,
        "ilp_mapper": paths.ILP,
        "mapper": paths.MAPPER,
        "nodes": sorted(ops),
        "ops": {str(k): v for k, v in sorted(ops.items())},
    }


def _verdict_key(stamp, src_sha, kernel, ii):
    return "|".join([stamp, src_sha, kernel, "ii%d" % ii])


def evaluate(program_path, kernels=None, meta=None, ntr=None, use_cache=True,
             verbose=True, keep_work=False, split_name="fit"):
    from concurrent.futures import ThreadPoolExecutor

    meta = meta or reference.load()
    kernels = list(kernels or split.kernels(split_name))
    ntr = split.NTR if ntr is None else ntr
    plim = split.place_timeout(split_name)

    program_path = os.path.abspath(program_path)
    src = open(program_path, "rb").read()
    src_sha = _sha_bytes(src)
    stamp = version.stamp()

    bad = forbidden_hits(src.decode("utf-8", "replace"))
    work = paths.ensure(os.path.join(paths.WORK, "eval"))
    wd = os.path.join(work, "wd_%s_%d" % (src_sha, os.getpid()))
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(wd)

    if bad:
        recs = [{"kernel": k, "ok": False, "ii": 0, "stage": "policy",
                 "error": "candidate uses forbidden API/solver: %s" % ",".join(bad),
                 "t_prog": 0.0, "map_s": 0.0, "sim_s": 0.0} for k in kernels]
        s = scoring.summarise(recs, meta["kernels"], kernels)
        return {"combined_score": 0.0, "validity": 0.0, "metrics": s["metrics"],
                "kernels": recs, "seconds": 0.0, "stamp": stamp,
                "program_sha": src_sha, "rejected": bad}

    probs = [problem_for(k, meta, plim, os.path.join(wd, k)) for k in kernels]
    for k in kernels:
        os.makedirs(os.path.join(wd, k), exist_ok=True)

    pdir = paths.ensure(os.path.join(paths.WORK, "cache"))
    conc = int(os.environ.get("EVO3_CONC", split.CONC))

    def place_one(prob):
        k = prob["kernel"]
        ck = os.path.join(pdir, "place_%s|%s|%s.json" % (_sha_bytes(stamp.encode()), src_sha, k))
        if use_cache and os.path.isfile(ck):
            try:
                g = json.load(open(ck))
                g["placement_source"] = "cache"
                return k, g
            except ValueError:
                os.remove(ck)
        d = prob["workdir"]
        os.makedirs(d, exist_ok=True)
        pp, rp = os.path.join(d, "prob.json"), os.path.join(d, "placement.json")
        json.dump([prob], open(pp, "w"))
        try:
            r = subprocess.run([paths.PY, RUNNER, "--program", program_path,
                                "--probs", pp, "--out", rp],
                               cwd=d, timeout=prob["place_timeout"] + 60.0,
                               env=dict(os.environ, **CHILD_ENV),
                               capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return k, {"error": "place() timed out after %.0fs" % (prob["place_timeout"] + 60.0),
                       "s": prob["place_timeout"]}
        try:
            g = json.load(open(rp))[k]
        except Exception as exc:
            said = ((r.stdout or "") + (r.stderr or "")).strip()
            return k, {"error": "no placement for %s: %r; rc=%s; %s" % (
                k, exc, r.returncode, " | ".join(said.splitlines()[-3:])[:300]),
                "s": 0.0}
        if use_cache and "error" not in g:
            json.dump(g, open(ck, "w"))
        g["placement_source"] = "run"
        return k, g

    t_all = time.time()
    got = {}
    with ThreadPoolExecutor(max_workers=conc) as ex:
        for k, v in ex.map(place_one, probs):
            got[k] = v

    records = []
    for k, p in zip(kernels, probs):
        rec = {"kernel": k, "ok": False, "ii": 0, "stage": "program", "error": "",
               "t_prog": 0.0, "map_s": 0.0, "sim_s": 0.0, "source": "run", "note": ""}
        g = got.get(k) or {"error": "no result"}
        rec["t_prog"] = float(g.get("s") or 0.0)
        if "error" in g:
            rec.update(stage="program", error=g["error"][:300],
                       note=(g.get("trace") or "")[-400:])
            records.append(rec)
            continue
        valid = set(int(q) for q in p["nodes"])
        try:
            pins = {}
            for n, v in (g.get("pins") or {}).items():
                n = int(n)
                if n not in valid or v is None:
                    continue
                t = v[2] if len(v) > 2 else -1
                pins[n] = (int(v[0]), int(v[1]), -1 if t is None else int(t))
        except Exception as exc:
            rec.update(stage="pins", error="%s: %s" % (type(exc).__name__, exc))
            records.append(rec)
            continue
        rec["pins_total"] = len(pins)
        rec["n_nodes"] = len(valid)
        if not pins:
            rec.update(stage="pins", error="policy pinned no node")
            records.append(rec)
            continue
        rec["ii"] = int(g.get("ii") or 0)
        rec["note"] = g.get("note", "")
        if rec["ii"] < 1:
            rec.update(stage="pins", error="ii=%r, must be >= 1" % g.get("ii"))
            records.append(rec)
            continue

        cpath = os.path.join(pdir, _verdict_key(stamp, src_sha, k, rec["ii"]) + ".json")
        if use_cache and os.path.isfile(cpath):
            try:
                c = json.load(open(cpath))
                c["source"] = "cache"
                c["t_prog"] = rec["t_prog"]
                c["note"] = rec["note"]
                records.append(c)
                continue
            except ValueError:
                os.remove(cpath)
        res = runner.map_and_sim(k, pins, rec["ii"], ntr=ntr,
                                 n_nodes=len(valid),
                                 timeout_map=split.MAP_TIMEOUT,
                                 timeout_sim=split.SIM_TIMEOUT,
                                 keep=(os.path.join(wd, k, "run") if keep_work else None))
        res["source"] = "run"
        res["t_prog"] = rec["t_prog"]
        res["note"] = rec["note"]
        res["stamp"] = stamp
        if use_cache:
            json.dump(res, open(cpath, "w"))
        records.append(res)

    scored = scoring.summarise(records, meta["kernels"], kernels)
    report = {
        "combined_score": scored["combined_score"],
        "validity": scored["validity"],
        "metrics": scored["metrics"],
        "kernels": records,
        "seconds": round(time.time() - t_all, 1),
        "stamp": stamp,
        "ntr": ntr,
        "program_sha": src_sha,
    }
    if verbose:
        for r in records:
            print("  %-14s %-4s ii=%-2s %-7s t=%-6s %s" % (
                r["kernel"], "OK" if r.get("ok") else "FAIL", r.get("ii") or "-",
                r.get("stage") or "", "%.2f" % (r.get("t_prog") or 0),
                (" " + (r.get("error") or "")[:80]) if not r.get("ok") else ""))
        print("  -> combined %.4f  validity %.3f  (%d/%d gate, %d ii-improved, "
              "t_prog %.1fs, map %.1fs, %.0fs wall)"
              % (report["combined_score"], report["validity"],
                 report["metrics"]["kernels_passing_gate"], report["metrics"]["kernels"],
                 report["metrics"]["kernels_ii_improved"],
                 report["metrics"]["t_prog_s"], report["metrics"]["map_s"],
                 report["seconds"]))
    if keep_work is False:
        shutil.rmtree(wd, ignore_errors=True)
    return report


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="score one program against PathFinder")
    ap.add_argument("program")
    ap.add_argument("--split", default="fit", choices=["fit", "holdout", "all"])
    ap.add_argument("--kernels", default="")
    ap.add_argument("--ntr", type=int, default=None)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--keep-work", action="store_true")
    a = ap.parse_args()
    ks = [k.strip() for k in a.kernels.split(",") if k.strip()] or split.kernels(a.split)
    rep = evaluate(a.program, kernels=ks, ntr=a.ntr, use_cache=not a.no_cache,
                   keep_work=a.keep_work, split_name=a.split)
    if a.json_out:
        json.dump(rep, open(a.json_out, "w"), indent=1)
    raise SystemExit(0 if rep["validity"] > 0 else 1)