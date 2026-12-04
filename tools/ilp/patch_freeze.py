#!/usr/bin/env python3
"""Add MRRG_FREEZE_SOL: keep a reference solution's routes and route only the rest.

This is the repair primitive an agent or an evolutionary loop needs.  Editing a
finished mapping means touching a few nodes and edges; everything else must stay
byte-identical, otherwise the emitter's port encoding drifts and the simulation
breaks for reasons unrelated to the edit.  Freezing turns that into a hard
constraint: frozen edges are removed from the model and their resources are
reserved, so any solution it returns composes with the reference.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "ilp", "mrrg_router.py")

A1 = '    _wrap_file = _read_wrap_file(os.environ.get("MRRG_WRAP_FILE"))\n'
I1 = A1 + '''    # FREEZE: pin the reference edges and solve only for the remaining ones.
    _freeze = _load_freeze(os.environ.get("MRRG_FREEZE_SOL"), ii)
    if _freeze:
        specs = [sp for sp in specs
                 if (sp["src"], sp["dst"]) not in _freeze["edges"]]
        if not specs:
            return {"status": "FROZEN", "wall": 0.0, "edges": 0,
                    "frozen": len(_freeze["routes"]),
                    "routes": list(_freeze["routes"])}
'''

A2 = '    _cap = int(os.environ.get("MRRG_CAP", "1"))  # MRRG_CAP: diagnostic knob\n'
I2 = '''    if _freeze:
        # A frozen edge already owns the ports it visits, so a free edge may not
        # use them.  A producer's output port and a consumer's operand port are
        # multicast, so the free edges' own endpoints stay allowed.
        _mine = set()
        for sp in specs:
            _mine.add((sp["src_port"][0], sp["src_port"][1],
                       sp["src_port"][2], src_name))
            _mine.add((sp["dst_port"][0], sp["dst_port"][1],
                       sp["dst_port"][2], meta["sinks"][sp["operand"]]))
        for nd in _freeze["nodes"] - _mine:
            if nd in users:
                model.Add(sum(users[nd]) == 0)
''' + A2

A3 = """                        if all_arcs.get((a, b)) == 1),
        })
    return result
"""
I3 = """                        if all_arcs.get((a, b)) == 1),
        })
    if _freeze:
        result["routes"] = list(result["routes"]) + _freeze["routes"]
        result["frozen"] = len(_freeze["routes"])
    return result
"""

HELPER = '''def _load_freeze(path, ii):
    """Read an L2 solution and split it into (edges, occupied nodes, routes)."""
    if not path:
        return None
    with io.open(path, encoding="utf-8") as fh:
        sol = json.load(fh)
    edges, nodes, routes = set(), set(), []
    for r in sol.get("routing", []):
        steps = []
        for st in r.get("path", []):
            x, y, t, port = st
            nodes.add((int(x), int(y), int(t) % ii, port))
            steps.append([int(x), int(y), int(t), port])
        if not steps:
            continue
        edges.add((r["src"], r["dst"]))
        routes.append({"src": r["src"], "dst": r["dst"],
                       "operand": r.get("operand", "I1"), "path": steps})
    if not edges:
        return None
    return {"edges": edges, "nodes": nodes, "routes": routes}


'''


def main():
    src = io.open(P, encoding="utf-8").read()
    if "_load_freeze" in src:
        print("already patched")
        return 0
    for anchor, insert in ((A1, I1), (A2, I2), (A3, I3)):
        if anchor not in src:
            print("anchor missing:", anchor.strip()[:60])
            return 1
        src = src.replace(anchor, insert, 1)
    anchor = "\ndef main("
    if anchor not in src:
        print("main anchor missing")
        return 1
    src = src.replace(anchor, "\n" + HELPER + anchor, 1)
    io.open(P, "w", encoding="utf-8").write(src)
    print("patched", P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
