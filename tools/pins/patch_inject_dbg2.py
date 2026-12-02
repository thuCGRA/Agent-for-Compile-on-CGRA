#!/usr/bin/env python3
"""INJECTDBG for the A* branch of inject mode.

patch_inject_dbg.py prints the port chain of every edge that was replayed from
a --port-path file.  An edge without a supplied path is routed by one
LeastCostPathAstar call instead, and that chain was never printed -- so a
placement-only (L1) injection left no record of the routes the mapper chose.
This adds the same two lines (### EDGEDBG / ### EDGESTEP) to that branch, which
is what lets "PathFinder placement + inject A*" be compared edge by edge with
the native route of the same placement.

Idempotent; prints only when INJECTDBG is set.
"""
import sys

MARK = "// INJECTDBG2:"
ANCHOR = (
    '\t\t\t\t\t  << " -> " << node->rootDP->getPE()->getName() << " t=" << node->rootDP->getLat() << ")\\n";\n'
    "\t\t\treturn false;\n"
    "\t\t}\n"
    "\t\tassignPath(parent, node, path);\n"
)
ADD = (
    "\t\t" + MARK + " the chain A* chose for an edge that came without a path\n"
    "\t\tif (getenv(\"INJECTDBG\") != NULL)\n"
    "\t\t{\n"
    "\t\t\tint regs = 0;\n"
    "\t\t\tfor (size_t qi = 0; qi < path.size(); qi++)\n"
    "\t\t\t{\n"
    "\t\t\t\tstd::string nm = path[qi].second->getFullName();\n"
    "\t\t\t\tif (nm.size() > 3 && nm.compare(nm.size() - 3, 3, \"_RO\") == 0)\n"
    "\t\t\t\t\tregs++;\n"
    "\t\t\t}\n"
    "\t\t\tstd::cout << \"### EDGEDBG \" << parent->idx << \" \" << node->idx\n"
    "\t\t\t          << \" \" << path.size() << \" \" << (path.empty() ? 0 : path[0].first)\n"
    "\t\t\t          << \" \" << (path.empty() ? 0 : path[path.size() - 1].first)\n"
    "\t\t\t          << \" \" << regs << \" astar\\n\";\n"
    "\t\t\tfor (size_t qi = 0; qi < path.size(); qi++)\n"
    "\t\t\t\tstd::cout << \"### EDGESTEP \" << parent->idx << \" \" << node->idx << \" \"\n"
    "\t\t\t\t          << path[qi].first << \" \" << path[qi].second->getFullName() << \"\\n\";\n"
    "\t\t}\n"
)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "src/mapper/src/mapper/PathFinderMapper.cpp"
    src = open(path, encoding="utf-8").read()
    if MARK in src:
        print("already applied")
        return 0
    if src.count(ANCHOR) != 1:
        print("anchor found %d time(s), expected 1" % src.count(ANCHOR))
        return 1
    head, tail = ANCHOR.rsplit("\t\tassignPath(parent, node, path);\n", 1)
    src = src.replace(ANCHOR, head + ADD + "\t\tassignPath(parent, node, path);\n" + tail)
    open(path, "w", encoding="utf-8").write(src)
    print("applied")
    return 0


if __name__ == "__main__":
    sys.exit(main())
