#!/usr/bin/env python3
"""Add MRRG_EXPLAIN_SOL to mrrg_router: why is a known-good routing not a model solution?

The native routing is balanced and simulates correctly, so if the model is
INFEASIBLE on the same placement the model excludes something the hardware
allows.  With MRRG_EXPLAIN_SOL=<L2 solution> the router checks, edge by edge,
whether the reference path is still inside the model after every filter and
prints the first thing that is not.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mrrg_router.py")

A1 = "    # BALANCE: one absolute schedule.  k[n] counts whole II periods of node n.\n"
I1 = '''    # EXPLAIN: compare a reference routing against the filtered model.
    if os.environ.get("MRRG_EXPLAIN_SOL"):
        _explain(os.environ["MRRG_EXPLAIN_SOL"], specs, edge_arcs, all_arcs, ii,
                 src_name, meta)

''' + A1

A2 = "def main("
I2 = '''def _explain(path, specs, edge_arcs, all_arcs, ii, src_name, meta):
    with open(path) as fh:
        ref = json.load(fh)
    by = {}
    for r in ref.get("routing", []):
        by.setdefault((r["src"], r["dst"]), []).append(r)
    bad = 0
    owner = {}
    for ei, sp in enumerate(specs):
        cands = by.get((sp["src"], sp["dst"]), [])
        sink = meta["sinks"][sp["operand"]]
        r = None
        for c in cands:
            if c["path"] and c["path"][-1][3].replace(".", "_") == sink.replace(".", "_"):
                r = c
        if r is None and cands:
            r = cands[0]
        tag = "%d>%d[%s]" % (sp["src"], sp["dst"], sp["operand"])
        if r is None:
            print("EXPLAIN %-16s no reference route" % tag)
            bad += 1
            continue
        nodes = [(p[0], p[1], p[2] % ii, p[3]) for p in r["path"]]
        s_node = (sp["src_port"][0], sp["src_port"][1], sp["src_port"][2], src_name)
        d_node = (sp["dst_port"][0], sp["dst_port"][1], sp["dst_port"][2], sink)
        notes = []
        if nodes[0] != s_node:
            notes.append("starts at %s, model source is %s" % (nodes[0], s_node))
            nodes = [s_node] + nodes
        if nodes[-1] != d_node:
            notes.append("ends at %s, model sink is %s" % (nodes[-1], d_node))
        regs = 0
        for a, b in zip(nodes, nodes[1:]):
            if (a, b) in edge_arcs[ei]:
                regs += 1 if edge_arcs[ei][(a, b)] else 0
            elif (a, b) in all_arcs:
                notes.append("arc filtered out: %s -> %s" % (a, b))
            else:
                notes.append("arc not in MRRG: %s -> %s" % (a, b))
        for nd in nodes[1:-1]:
            o = owner.setdefault(nd, sp["src"])
            if o != sp["src"]:
                notes.append("node %s also used by producer %d" % (nd, o))
        if notes:
            bad += 1
            print("EXPLAIN %-16s %s" % (tag, notes[0]))
            for n in notes[1:4]:
                print("EXPLAIN %-16s %s" % ("", n))
    print("EXPLAIN summary: %d of %d reference edge(s) are outside the model"
          % (bad, len(specs)))


''' + A2


def main():
    src = io.open(P, encoding="utf-8").read()
    if "def _explain(" in src:
        print("already patched")
        return 0
    for anchor, insert in ((A1, I1), (A2, I2)):
        if src.count(anchor) != 1:
            print("anchor not unique (%d): %s" % (src.count(anchor), anchor.strip()[:60]))
            return 1
        src = src.replace(anchor, insert, 1)
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
