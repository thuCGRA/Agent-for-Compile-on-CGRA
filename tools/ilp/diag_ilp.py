"""Diagnose why a CP-SAT placement is hard to route.

Reads a DFG, an architecture and a pin file and prints the structural numbers
that decide whether a port-level router has any chance:

  * how many PEs the placement uses, and how tightly it packs them,
  * how many edges stay inside one PE versus cross into a neighbour,
  * the phase residual of every edge against the mapper's own rule
    ``t_v = (t_u + L_u + d) mod II`` with ``d in {0,1}`` -- data edges and
    predicate edges are measured separately, because a predicate is consumed by
    the destination in its own cycle (``t_v == t_p``), not after the producer's
    latency,
  * the per-cycle occupancy, i.e. how many operators are executing on the same
    PE in the same cycle -- each of them owns that PE's four input crossbars for
    that cycle.

Usage:
    python tools/ilp/diag_ilp.py --dfg out/array_add/dfg.xml \
        --arch out/array_add/arch.json --pins /tmp/ilp_pins.txt --ii 4
"""

import argparse
import io
import json
import re
import sys

NODE_START = re.compile(r"<Node\s+([^>]*)>")
OP_RE = re.compile(r"<OP>\s*([^<\s]+)\s*</OP>")
INPUT_RE = re.compile(r"<Input\s+idx=\"(\d+)\"")
OUTPUT_RE = re.compile(r"<Output\s+([^>]*?)/?>")


def load_dfg(path):
    """Return nodes {idx: op} and edges [(src, dst, operand, nextiter, type)]."""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    starts = [(m.start(), m.group(1)) for m in NODE_START.finditer(text)]
    nodes, inputs, outputs = {}, {}, {}
    for k, (pos, attrs) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(text)
        block = text[pos:end]
        idx = int(re.search(r"idx=\"(\d+)\"", attrs).group(1))
        op = OP_RE.search(block)
        nodes[idx] = op.group(1) if op else "?"
        inputs[idx] = [int(x) for x in INPUT_RE.findall(block)]
        outs = []
        for attrs2 in OUTPUT_RE.findall(block):
            dst = re.search(r"idx=\"(\d+)\"", attrs2)
            if not dst:
                continue
            ni = re.search(r"nextiter=\"(\d+)\"", attrs2)
            ty = re.search(r"type=\"([^\"]*)\"", attrs2)
            outs.append((int(dst.group(1)),
                         int(ni.group(1)) if ni else 0,
                         ty.group(1) if ty else ""))
        outputs[idx] = outs
    edges = []
    for src, outs in outputs.items():
        for operand, (dst, ni, ty) in enumerate(outs):
            edges.append((src, dst, operand, ni, ty))
    return nodes, edges


def mem_pe_set(arch):
    a = json.load(io.open(arch, encoding="utf-8"))["ARCH"]
    out = set()
    for sub in a["CGRA"]["SUBMODS"]:
        if sub.get("PATTERN") != "GRID":
            continue
        for mod in sub["MODS"]:
            if mod["MOD"] == "PE_MEM":
                out.add((int(mod["X"]), int(mod["Y"])))
    return out


def load_pins(path):
    pins = {}
    for line in io.open(path, encoding="utf-8", errors="replace"):
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            pins[int(parts[0])] = (int(parts[1]), int(parts[2]), int(parts[3]))
        except ValueError:
            continue
    return pins


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dfg", required=True)
    ap.add_argument("--arch", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--ii", type=int, required=True)
    ap.add_argument("--label", default="")
    args = ap.parse_args(argv)

    nodes, edges = load_dfg(args.dfg)
    mem = mem_pe_set(args.arch)
    pins = {n: v for n, v in load_pins(args.pins).items() if n in nodes}
    missing = [n for n in nodes if n not in pins]
    ii = args.ii

    per_pe, per_cycle = {}, {}
    for n, (x, y, t) in pins.items():
        per_pe.setdefault((x, y), []).append(n)
        if t >= 0:
            per_cycle.setdefault(t % ii, []).append(n)

    xs = [x for x, _ in per_pe] or [0]
    ys = [y for _, y in per_pe] or [0]
    hops, inside = [], 0
    data = {0: 0, 1: 0, "other": 0}
    pred = {0: 0, "other": 0}
    viol = []
    for src, dst, operand, ni, ty in edges:
        if src not in pins or dst not in pins:
            continue
        su, sv = pins[src], pins[dst]
        dist = abs(su[0] - sv[0]) + abs(su[1] - sv[1])
        hops.append(dist)
        if dist == 0:
            inside += 1
        if su[2] < 0 or sv[2] < 0:
            continue
        is_pred = ty.upper().startswith("P")
        if is_pred:
            r = (sv[2] - su[2]) % ii
            if r == 0:
                pred[0] += 1
            else:
                pred["other"] += 1
                viol.append(("PS", src, dst, su, sv, 0, r))
            continue
        lat = 2 if (su[0], su[1]) in mem else 1
        r = (sv[2] - (su[2] + lat)) % ii
        if r in (0, 1):
            data[r] += 1
        else:
            data["other"] += 1
            viol.append(("data", src, dst, su, sv, lat, r))

    print("== %s" % (args.label or args.pins))
    print("nodes placed   : %d/%d%s" % (len(pins), len(nodes),
                                         "" if not missing else " MISSING %s" % missing[:6]))
    print("PEs used       : %d  (x %d..%d, y %d..%d)" % (
        len(per_pe), min(xs), max(xs), min(ys), max(ys)))
    sizes = sorted((len(v) for v in per_pe.values()), reverse=True)
    print("nodes per PE   : max %d  top %s" % (sizes[0], sizes[:6]))
    print("edges          : %d  (same PE %d / crossing %d)" % (
        len(hops), inside, len(hops) - inside))
    if hops:
        print("spatial hops   : total %d  mean %.2f  max %d" % (
            sum(hops), sum(hops) / len(hops), max(hops)))
    print("per-cycle load : %s" % ", ".join(
        "t%d=%d" % (t, len(v)) for t, v in sorted(per_cycle.items())))
    print("data residual  : d=0 %d, d=1 %d, d>=2 %d" % (
        data[0], data[1], data["other"]))
    print("pred residual  : same-cycle %d, other %d" % (pred[0], pred["other"]))

    # Direction clashes: a value arriving from the west of a PE enters through
    # WEST_XBARI, and that crossbar carries one value per cycle.  Two edges that
    # arrive at the same PE in the same cycle from the same side therefore need
    # two values through one crossbar -- no route exists, whatever the detour.
    per_dir = {}
    for src, dst, _operand, _ni, ty in edges:
        if src not in pins or dst not in pins:
            continue
        su, sv = pins[src], pins[dst]
        if su[2] < 0 or sv[2] < 0 or su == sv:
            continue
        dx, dy = sv[0] - su[0], sv[1] - su[1]
        if dx == 0 and dy == 0:
            continue
        d = ("E" if dx > 0 else "W" if dx < 0 else
             "S" if dy > 0 else "N")
        per_dir.setdefault((sv[0], sv[1], sv[2], d), []).append((src, dst))
    clashes = {k: v for k, v in per_dir.items() if len(v) > 1}
    print("arrival demand : %d (PE,cycle,side) keys, %d over capacity (max %d)" % (
        len(per_dir), len(clashes),
        max((len(v) for v in per_dir.values()), default=0)))
    for k in list(clashes)[:5]:
        print("  clash dst=(%d,%d,t%d) from %s: %s" % (
            k[0], k[1], k[2], k[3], clashes[k]))

    for v in viol[:10]:
        print("  %-4s %d->%d src=%s dst=%s lat=%d residual=%d" % (
            v[0], v[1], v[2], v[3], v[4], v[5], v[6]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
