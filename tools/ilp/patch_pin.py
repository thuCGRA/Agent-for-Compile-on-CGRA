#!/usr/bin/env python3
"""Add MRRG_PIN_SOL: is a known-good routing a solution of the router model?

The native routing simulates correctly, so it must be feasible in the model.
With MRRG_PIN_SOL=<L2 solution> every edge's flow is forced onto the reference
path and the model is solved as usual.  OPTIMAL/FEASIBLE means the reference is
inside the model; INFEASIBLE means some constraint excludes hardware-legal
behaviour, and switching constraints off one at a time names it.
MRRG_PIN_ONLY="4>5,0>14" pins only those edges.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

A1 = "    # y[producer][node]: is this producer readable at that port/cycle\n"
I1 = '''    # PIN: force a reference routing and ask whether the model accepts it.
    if os.environ.get("MRRG_PIN_SOL"):
        _pin_reference(model, os.environ["MRRG_PIN_SOL"], specs, edge_arcs, flow,
                       all_arcs, ii, src_name, meta)

''' + A1

A2 = "\ndef _explain(path, specs"
I2 = '''
def _pin_reference(model, path, specs, edge_arcs, flow, all_arcs, ii, src_name, meta):
    with open(path) as fh:
        ref = json.load(fh)
    only = os.environ.get("MRRG_PIN_ONLY")
    only = set(only.split(",")) if only else None
    by = {}
    for r in ref.get("routing", []):
        by.setdefault((r["src"], r["dst"]), []).append(r)
    adj = {}
    for (u, v), c in all_arcs.items():
        if c == 0 and u[:3] == v[:3]:
            adj.setdefault(u, []).append(v)

    def bridge(a, b):
        # shortest zero-cost walk inside one PE slot, at most 3 arcs
        frontier = [[a]]
        for _ in range(3):
            nxt = []
            for w in frontier:
                for v in adj.get(w[-1], []):
                    if v == b:
                        return w[1:] + [b]
                    nxt.append(w + [v])
            frontier = nxt
        return None

    pinned = outside = 0
    for ei, sp in enumerate(specs):
        tag = "%d>%d" % (sp["src"], sp["dst"])
        if only is not None and tag not in only:
            continue
        sink = meta["sinks"][sp["operand"]]
        cands = by.get((sp["src"], sp["dst"]), [])
        r = None
        for c in cands:
            if c["path"] and c["path"][-1][3] == sink:
                r = c
        if r is None and cands:
            r = cands[0]
        if r is None:
            print("PIN %-14s no reference route" % tag)
            outside += 1
            continue
        nodes = [(p[0], p[1], p[2] % ii, p[3]) for p in r["path"]]
        s_node = (sp["src_port"][0], sp["src_port"][1], sp["src_port"][2], src_name)
        if nodes and nodes[0][3].endswith(".DP0.T"):
            nodes = nodes[1:]
        if not nodes or nodes[0] != s_node:
            nodes = [s_node] + nodes
        walk, why = [nodes[0]], None
        for b in nodes[1:]:
            a = walk[-1]
            if (a, b) in all_arcs:
                walk.append(b)
                continue
            mid = bridge(a, b)
            if mid is None:
                why = "no arc %s -> %s" % (a, b)
                break
            walk.extend(mid)
        on = set(zip(walk, walk[1:]))
        if why is None:
            for arc in on:
                if arc not in edge_arcs[ei]:
                    why = "arc filtered out of the model: %s -> %s" % arc
                    break
        if why is not None:
            print("PIN %-14s %s" % (tag, why))
            outside += 1
            continue
        for arc, var in flow[ei].items():
            model.Add(var == (1 if arc in on else 0))
        pinned += 1
    print("PIN summary: pinned %d edge(s), %d could not be expressed" % (pinned, outside))

''' + A2.lstrip("\n")


def main():
    src = io.open(P, encoding="utf-8").read()
    if "def _pin_reference(" in src:
        print("already patched")
        return 0
    for anchor, insert in ((A1, I1), (A2, "\n" + I2)):
        if src.count(anchor) != 1:
            print("anchor not unique (%d): %s" % (src.count(anchor), anchor.strip()[:50]))
            return 1
        src = src.replace(anchor, insert, 1)
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
