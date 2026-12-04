#!/usr/bin/env python3
"""Let a pin carry the node's absolute latency, not only its phase.

A pin was ``idx x y t`` with t a phase in [0, II).  Inject mode then called
``assignNode(node, t)``, so every node was stamped with latency = phase, i.e.
as if every node fired in the very first period.  A solver that balances the
schedule decides more than that: T(n) = t(n) + II * k(n).  With k dropped the
mapper re-derives each edge's start from the wrong latency, and edges of one
producer end up stamping the same port with latencies that differ by a whole
II.  The emitter compares (node, latency) pairs to choose every mux, so it
then finds no source, trips a bypass assertion, or picks the wrong input.

New optional fifth column: ``idx x y t lat`` with lat % II == t.  Absent or
negative keeps the old behaviour.

Idempotent.  Run from the repository root.
"""
import io
import sys

MARK = "PIN_LAT:"
H = "src/mapper/include/morpher/mapper/HeuristicMapper.h"
C = "src/mapper/src/mapper/HeuristicMapper.cpp"
P = "src/mapper/src/mapper/PathFinderMapper.cpp"


def sub(path, old, new, count=1):
    s = io.open(path, encoding="utf-8").read()
    if MARK in s:  # the header's new text still contains its anchor, so test the marker alone
        print("already patched:", path)
        return
    if s.count(old) != count:
        sys.exit("%s: expected %d occurrence(s) of anchor, found %d:\n%s" % (
            path, count, s.count(old), old))
    io.open(path, "w", encoding="utf-8").write(s.replace(old, new))
    print("patched:", path)


sub(H,
    "\t\tint t; // < 0 => spatial only, phase decided by the mapper\n",
    "\t\tint t; // < 0 => spatial only, phase decided by the mapper\n"
    "\t\tint lat = -1; // PIN_LAT: absolute latency (lat % II == t); < 0 => use t\n")

sub(C,
    "\t\te.t = t;\n\t\tpins[idx] = e;\n",
    "\t\te.t = t;\n"
    "\t\t// PIN_LAT: optional fifth column, the node's absolute latency\n"
    "\t\tint lat = -1;\n"
    "\t\tif (!(iss >> lat))\n"
    "\t\t\tlat = -1;\n"
    "\t\te.lat = lat;\n"
    "\t\tpins[idx] = e;\n")

sub(P,
    "\t\tdp->assignNode(node, p.t, dfg);\n\t\tnode->rootDP = dp;\n",
    "\t\t// PIN_LAT: the solver's absolute time if it gave one, else the phase\n"
    "\t\tint pinLat = p.t;\n"
    "\t\tif (p.lat >= 0)\n"
    "\t\t{\n"
    "\t\t\tif (p.lat % ii != p.t)\n"
    "\t\t\t{\n"
    "\t\t\t\tstd::cout << \"INJECT: node \" << node->idx << \" latency \" << p.lat\n"
    "\t\t\t\t\t\t  << \" does not match phase \" << p.t << \" at II = \" << ii << \"\\n\";\n"
    "\t\t\t\treturn false;\n"
    "\t\t\t}\n"
    "\t\t\tpinLat = p.lat;\n"
    "\t\t}\n"
    "\t\tdp->assignNode(node, pinLat, dfg);\n\t\tnode->rootDP = dp;\n")
