#!/usr/bin/env python3
"""Make the inject path tell us what it actually built.

In inject mode (``--pins_mode 6``) the mapper never writes a routeInfo log: that
file comes from ``printMappingLog2()`` inside the normal ``Map()`` flow, and the
inject path returns before it.  So the emitter's own idea of an edge's absolute
delay is invisible, which is exactly the number the latency audit needs.

``INJECTDBG=1`` makes the port-path replay print one line per edge:

    ### EDGEDBG <src> <dst> <nsteps> <first-cycle> <last-cycle> <n-registers>
    ### EDGESTEP <src> <dst> <cycle> <port full name>

Idempotent: re-running is a no-op.
"""
import io
import os
import sys

P = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "..", "..", "src", "mapper", "src", "mapper", "PathFinderMapper.cpp")
P = os.path.abspath(P)
MARK = "// INJECTDBG:"

ANCHOR = ("\t\t\t\tif (!ok)\n"
          "\t\t\t\t{\n"
          "\t\t\t\t\tstd::cout << \"PORTPATH: could not replay edge \" << parent->idx\n"
          "\t\t\t\t\t          << \" -> \" << node->idx << \"\\n\";\n"
          "\t\t\t\t\treturn false;\n"
          "\t\t\t\t}\n"
          "\t\t\t\tassignPath(parent, node, path);\n")

DBG = (
    "\t\t\t\t" + MARK + " what the emitter really does with this chain.\n"
    "\t\t\t\tif (getenv(\"INJECTDBG\") != NULL)\n"
    "\t\t\t\t{\n"
    "\t\t\t\t\tint regs = 0;\n"
    "\t\t\t\t\tfor (size_t qi = 0; qi < path.size(); qi++)\n"
    "\t\t\t\t\t{\n"
    "\t\t\t\t\t\tstd::string nm = path[qi].second->getFullName();\n"
    "\t\t\t\t\t\tif (nm.size() > 3 && nm.compare(nm.size() - 3, 3, \"_RO\") == 0)\n"
    "\t\t\t\t\t\t\tregs++;\n"
    "\t\t\t\t\t}\n"
    "\t\t\t\t\tint t0 = path.empty() ? 0 : path[0].first;\n"
    "\t\t\t\t\tint tN = path.empty() ? 0 : path[path.size() - 1].first;\n"
    "\t\t\t\t\tstd::cout << \"### EDGEDBG \" << parent->idx << \" \" << node->idx\n"
    "\t\t\t\t\t          << \" \" << path.size() << \" \" << t0 << \" \" << tN\n"
    "\t\t\t\t\t          << \" \" << regs << \"\\n\";\n"
    "\t\t\t\t\tfor (size_t qi = 0; qi < path.size(); qi++)\n"
    "\t\t\t\t\t\tstd::cout << \"### EDGESTEP \" << parent->idx << \" \"\n"
    "\t\t\t\t\t\t          << node->idx << \" \" << path[qi].first << \" \"\n"
    "\t\t\t\t\t\t          << path[qi].second->getFullName() << \"\\n\";\n"
    "\t\t\t\t}\n"
)


def main():
    text = io.open(P, encoding="utf-8").read()
    if MARK in text:
        print("already patched: %s" % P)
        return 0
    n = text.count(ANCHOR)
    if n != 1:
        print("anchor appears %d time(s), expected 1 -- refusing" % n)
        return 1
    text = text.replace(ANCHOR, ANCHOR.replace(
        "\t\t\t\tassignPath(parent, node, path);\n",
        DBG + "\t\t\t\tassignPath(parent, node, path);\n"))
    io.open(P, "w", encoding="utf-8").write(text)
    print("patched %s (+%d lines)" % (P, DBG.count("\n")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
