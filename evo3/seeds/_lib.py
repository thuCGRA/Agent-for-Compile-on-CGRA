"""Frozen helpers every seed shares: what the DFG and the ADL actually say.

Nothing here is evolved -- a candidate only writes the policy that turns these
facts into (x, y, t).  Keeping the parsing here means a candidate cannot "solve"
the task by redefining what a node is.

Facts available to a policy:

  nodes[i]   = {"op": str, "asap": int, "ins": [i, ...], "outs": [i, ...]}
  arch       = {"xdim", "ydim", "mem": {(x,y)}, "alu": {(x,y)},
                "ops_alu": {op: lat}, "ops_mem": {op: lat},
                "bank_pes": {bank: [(x,y), ...]}, "var_bank": {var: bank}}
  lat(op, is_mem) -> 1 for the ALU table, 2 for the memory table

The one thing that is *not* free: `t` has to be the phase PathFinder would
derive for that position.  Its estimate asserts `latency % ii == PE->T`, so a
pin is only accepted when the phase matches the data's arrival time as the
mapper computes it -- which is the accumulation of latencies and hop counts, not
anything the DFG states directly.
"""

import json
import os
import re
import subprocess

RE_NODE = re.compile(r"<Node\s+([^>]*)>", re.S)
RE_IDX = re.compile(r'idx\s*=\s*"?(\d+)"?')
RE_ASAP = re.compile(r'ASAP\s*=\s*"?(-?\d+)"?')
RE_ALAP = re.compile(r'ALAP\s*=\s*"?(-?\d+)"?')
RE_OP = re.compile(r"<OP>\s*([^<\s]+)\s*</OP>")
RE_BP = re.compile(r"<BasePointerName[^>]*>\s*([^<\s]+)\s*</BasePointerName>")
RE_IN = re.compile(r'<Input\s+idx="(\d+)"')
RE_OUT = re.compile(r'<Output\s+idx="(\d+)"')
RE_OUT_NEXT = re.compile(r'<Output\s+idx="(\d+)"[^>]*nextiter="1"')
RE_REC = re.compile(r"<RecParents>(.*?)</RecParents>", re.S)
RE_REC_ID = re.compile(r'idx="(\d+)"')
RE_MAP = re.compile(r"node=(\d+),mapped=PE(?:_MEM)?_X(\d+)\|?_Y(\d+)\|?-T(\d+)")

MEM_OPS_ONLY = ("LOAD", "LOADB", "LOADH", "LOADCL", "STORE", "STOREB", "STOREH")


def is_mem(op):
    o = (op or "").upper()
    return "LOAD" in o or "STORE" in o


def parse_dfg(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    starts = list(RE_NODE.finditer(text))
    nodes = {}
    for i, m in enumerate(starts):
        a = RE_IDX.search(m.group(1))
        if not a:
            continue
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        body = text[m.end():end]
        o = RE_OP.search(body)
        s = RE_ASAP.search(m.group(1))
        al = RE_ALAP.search(m.group(1))
        bp = RE_BP.search(body)
        rm = RE_REC.search(body)
        idx = int(a.group(1))
        asap_v = int(s.group(1)) if s else 0
        nodes[idx] = {"op": o.group(1) if o else "?",
                      "asap": asap_v,
                      "alap": int(al.group(1)) if al else asap_v,
                      "var": bp.group(1) if bp else None,
                      "ins": [int(x) for x in RE_IN.findall(body)],
                      "outs": [int(x) for x in RE_OUT.findall(body)],
                      "nextiter_outs": [int(x) for x in RE_OUT_NEXT.findall(body)],
                      "rec_parents": [int(x) for x in RE_REC_ID.findall(rm.group(1))] if rm else []}
    for n in nodes.values():
        n["ins"] = [p for p in n["ins"] if p in nodes]
        n["outs"] = [c for c in n["outs"] if c in nodes]
        n["nextiter_outs"] = [c for c in n["nextiter_outs"] if c in nodes]
        n["rec_parents"] = [p for p in n["rec_parents"] if p in nodes]
    return nodes


def parse_arch(path):
    raw = json.load(open(path))
    adl = raw.get("ARCH", raw)
    grid = None
    for sub in adl.get("CGRA", {}).get("SUBMODS", []):
        if str(sub.get("PATTERN", "")).upper() == "GRID":
            grid = sub
            break
    dims = (grid or {}).get("DIMS", {"X": 4, "Y": 4})
    xdim, ydim = int(dims["X"]), int(dims["Y"])

    def ops_of(mod, kind):
        for m in adl.get(mod, {}).get("SUBMODS", {}).get(kind, []) or []:
            name = m.get("name")
            src = adl.get(kind, {})
            if name and isinstance(src, dict) and "OPS" in src:
                return dict(src["OPS"]), {str(k): v for k, v in src.get("OPS", {}).items()}
        src = adl.get(kind, {})
        return dict(src.get("OPS", {})), {}

    _, ops_alu = ops_of("PE", "FU")
    _, ops_mem = ops_of("PE_MEM", "FU_MEM")

    mem, alu = set(), set()
    for mod in (grid or {}).get("MODS", []):
        key = (int(mod.get("X", 0)), int(mod.get("Y", 0)))
        (mem if str(mod.get("MOD", "")).upper().endswith("MEM") else alu).add(key)
    if not mem:
        mem = {(0, y) for y in range(ydim)}
        alu = {(x, y) for x in range(xdim) for y in range(ydim)} - mem

    bank_pes = {}
    for src, dsts in (adl.get("CGRA", {}).get("CONNECTIONS") or {}).items():
        ms = re.match(r"^PE(?:_MEM)?_X(\d)_Y(\d)\.MEMPORT$", src)
        if not ms:
            continue
        for d in (dsts if isinstance(dsts, list) else [dsts]):
            mb = re.match(r"^SPM_B(\d+)_WRAPPER_INS\.MEMPORT", str(d))
            if mb:
                bank_pes.setdefault(int(mb.group(1)), []).append(
                    (int(ms.group(1)), int(ms.group(2))))

    var_bank = {}
    for key, wrap in adl.items():
        m = re.match(r"^SPM_B(\d+)_WRAPPER$", key)
        if not m:
            continue
        layout = wrap.get("DATA_LAYOUT") or {}
        if not layout:
            for sm in wrap.get("SUBMODS", {}).get("SPM", []) or []:
                layout = layout or (sm.get("DATA_LAYOUT") or {})
        for var in layout:
            var_bank[var] = int(m.group(1))
    return {"xdim": xdim, "ydim": ydim, "mem": mem, "alu": alu,
            "ops_alu": ops_alu, "ops_mem": ops_mem,
            "bank_pes": bank_pes, "var_bank": var_bank}


def lat_of(arch, op, on_mem_pe):
    table = arch["ops_mem"] if on_mem_pe else arch["ops_alu"]
    if op in table:
        return int(table[op])
    alt = arch["ops_alu"] if on_mem_pe else arch["ops_mem"]
    return int(alt.get(op, 1))


def dist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def topo(nodes):
    """Kahn; leftover nodes (loops) are appended in ASAP order."""
    indeg = {i: 0 for i in nodes}
    for i, n in nodes.items():
        for p in n["ins"]:
            if p in indeg:
                indeg[i] += 1
    ready = sorted([i for i, d in indeg.items() if d == 0],
                   key=lambda i: (nodes[i]["asap"], i))
    order = []
    while ready:
        i = ready.pop(0)
        order.append(i)
        for c in nodes[i]["outs"]:
            if c in indeg:
                indeg[c] -= 1
                if indeg[c] == 0:
                    ready.append(c)
        ready.sort(key=lambda i: (nodes[i]["asap"], i))
    seen = set(order)
    order += sorted((i for i in nodes if i not in seen),
                    key=lambda i: (nodes[i]["asap"], i))
    return order


def propagate_t(nodes, xy, ii, arch):
    """Earliest phase consistent with the placement and the hop counts.

    t[c] = t[p] + lat(p) + dist(p, c), taken over parents, modulo ii.  This is
    the same recurrence PathFinder's estimate uses when the router takes the
    shortest path; a policy that spreads nodes apart makes dist large and its
    phases unconvincing, which is why compact placements are the safe ones.
    """
    order = topo(nodes)
    t = {}
    for i in order:
        n = nodes[i]
        base = 0
        for p in n["ins"]:
            if p not in xy:
                continue
            on_mem = xy[p] in arch["mem"]
            arr = t.get(p, 0) + lat_of(arch, nodes[p]["op"], on_mem) + dist(xy[p], xy[i])
            base = max(base, arr)
        t[i] = base % ii
    return t


def call_mapper(prob, pins=None, ii=0, timeout=None):
    """Ask PathFinder for a placement (no pins) or to route one (mode 7).

    Returns (ii, {node: (x, y, t)}, log).  Only PathFinder is ever invoked; a
    candidate that wants another router is out of scope for this track.
    """
    import tempfile
    d = tempfile.mkdtemp(prefix="seed-", dir=prob["workdir"] or None)
    try:
        import shutil
        shutil.copy(prob["dfg"], os.path.join(d, "dfg.xml"))
        shutil.copy(prob["arch"], os.path.join(d, "arch.json"))
        cmd = [prob["mapper"], "-d", "dfg.xml", "-j", "arch.json",
               "-x", str(prob["dims"][0]), "-y", str(prob["dims"][1]),
               "-i", str(ii), "-t", "HyCUBE_4REG", "-m", "3"]
        plist = []
        if pins is not None:
            plist = [{"node": int(n), "x": int(pins[n][0]), "y": int(pins[n][1]),
                      "t": int(pins[n][2]) if pins[n][2] is not None else -1}
                     for n in sorted(pins)]
        with open(os.path.join(d, "pins.json"), "w") as fh:
            json.dump({"pins": plist}, fh)
        cmd += ["--pins", "pins.json", "--pins_mode", "2", "--report", "rep.json"]
        r = subprocess.run(cmd, cwd=d, capture_output=True, text=True,
                           timeout=timeout or prob.get("place_timeout", 60))
        log = (r.stdout or "") + (r.stderr or "")
        got = {}
        ii_got = 0
        m = re.search(r"Map Success with II = (\d+)", log)
        if m:
            ii_got = int(m.group(1))
        rep = {}
        rp = os.path.join(d, "rep.json")
        if os.path.isfile(rp):
            try:
                rep = json.load(open(rp))
            except ValueError:
                rep = {}
        for q in rep.get("placement") or []:
            got[int(q["node"])] = (int(q["x"]), int(q["y"]), int(q["t"]))
        return ii_got, got, log
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)