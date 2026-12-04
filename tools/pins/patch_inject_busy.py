#!/usr/bin/env python3
"""INJECT_BUSY: optional port-occupancy check for the A* used by inject mode.

Inject mode (--pins_mode 6) routes every edge with one call to
LeastCostPathAstar and never looks at what earlier edges already occupy, so two
different values can end up on the same port (conv2: edges 1>2 and 9>2 on
PE_MEM_X0_Y1.SOUTH_O).  The native flow resolves that by negotiation; inject has
none.  This adds an opt-in filter inside the A* expansion:

    --inject_busy 0   off (default, the behaviour every earlier result used)
    --inject_busy 1   skip a port already carrying another producer in the SAME
                      absolute cycle (the test pathIsFree applies to replayed paths)
    --inject_busy 2   skip a port carrying another producer in the same PHASE,
                      whatever the cycle (a port object is one phase of one
                      physical port, so this is the steady-state reading)

It only acts while MapInjected is routing; the native search is untouched.
Idempotent.  Run from the repository root, after patch_pin_lat.py.
"""
import io
import sys

H = "src/mapper/include/morpher/mapper/HeuristicMapper.h"
U = "src/mapper/include/morpher/util/util.h"
M = "src/mapper/src/CGRA_xml_compiler.cpp"
P = "src/mapper/src/mapper/PathFinderMapper.cpp"
MARK = "INJECT_BUSY:"


def sub(path, old, new):
    s = io.open(path, encoding="utf-8").read()
    if new in s:
        return s
    if s.count(old) != 1:
        sys.exit("%s: expected 1 occurrence of anchor, found %d:\n%s" % (path, s.count(old), old))
    s = s.replace(old, new)
    io.open(path, "w", encoding="utf-8").write(s)
    print("patched:", path)
    return s


sub(H,
    "\tint pinsMode = 0; // 0 off, 1 strict, 2 spatial, 3 prefer, 4 repair\n",
    "\tint pinsMode = 0; // 0 off, 1 strict, 2 spatial, 3 prefer, 4 repair\n"
    "\tint injectBusy = 0; // INJECT_BUSY: 0 off, 1 same cycle, 2 same phase\n"
    "\tbool injectRouting = false; // INJECT_BUSY: true only while MapInjected routes\n")

sub(U,
    "\tint pins_mode = 0;           // 0 off, 1 strict(x,y,t), 2 spatial(x,y), 3 prefer, 4 repair\n",
    "\tint pins_mode = 0;           // 0 off, 1 strict(x,y,t), 2 spatial(x,y), 3 prefer, 4 repair\n"
    "\tint inject_busy = 0;         // INJECT_BUSY: occupancy check for the inject A*\n")
sub(U,
    '\t\t.add_option<int>("", "--pins_mode", "0 off,1 strict,2 spatial,3 prefer,4 repair", 0)\n',
    '\t\t.add_option<int>("", "--pins_mode", "0 off,1 strict,2 spatial,3 prefer,4 repair", 0)\n'
    '\t\t.add_option<int>("", "--inject_busy", "inject A*: 0 ignore occupancy,1 same cycle,2 same phase", 0)\n')
sub(U,
    '\tret.pins_mode = args.get_option<int>("--pins_mode");\n',
    '\tret.pins_mode = args.get_option<int>("--pins_mode");\n'
    '\tret.inject_busy = args.get_option<int>("--inject_busy"); // INJECT_BUSY:\n')

sub(M,
    "\tmapper->pinsMode = args.pins_mode;\n",
    "\tmapper->pinsMode = args.pins_mode;\n"
    "\tmapper->injectBusy = args.inject_busy; // INJECT_BUSY:\n")

# the filter, at the top of the A* expansion loop
sub(P,
    "\t\tfor (LatPort nextLatPort : nextPorts)\n\t\t{\n\t\t\tPort *nextPort = nextLatPort.second;\n\n"
    "\t\t\t// ROUTEGUIDE: keep the search inside the supplied corridor\n",
    "\t\tfor (LatPort nextLatPort : nextPorts)\n\t\t{\n\t\t\tPort *nextPort = nextLatPort.second;\n\n"
    "\t\t\t// INJECT_BUSY: do not step onto a port another producer already holds\n"
    "\t\t\tif (injectRouting && injectBusy > 0)\n"
    "\t\t\t{\n"
    "\t\t\t\tbool busy = false;\n"
    "\t\t\t\tconst std::vector<std::tuple<DFGNode *, int, int> > &occ = nextPort->getMappedNodes();\n"
    "\t\t\t\tfor (size_t oi = 0; oi < occ.size() && !busy; ++oi)\n"
    "\t\t\t\t{\n"
    "\t\t\t\t\tDFGNode *on = std::get<0>(occ[oi]);\n"
    "\t\t\t\t\tif (on == NULL || on == node)\n"
    "\t\t\t\t\t\tcontinue;\n"
    "\t\t\t\t\tif (injectBusy >= 2 || std::get<2>(occ[oi]) == nextLatPort.first)\n"
    "\t\t\t\t\t\tbusy = true;\n"
    "\t\t\t\t}\n"
    "\t\t\t\tif (busy)\n"
    "\t\t\t\t\tcontinue;\n"
    "\t\t\t}\n\n"
    "\t\t\t// ROUTEGUIDE: keep the search inside the supplied corridor\n")

# switch it on only around the inject A* call
sub(P,
    "\t\tif (!LeastCostPathAstar(start, end, node->rootDP, path, cost, parent, mutexPaths, node))\n"
    "\t\t{\n"
    "\t\t\tstd::cout << \"INJECT: routing failed for edge \"",
    "\t\tinjectRouting = true; // INJECT_BUSY:\n"
    "\t\tbool injAstarOk = LeastCostPathAstar(start, end, node->rootDP, path, cost, parent, mutexPaths, node);\n"
    "\t\tinjectRouting = false;\n"
    "\t\tif (!injAstarOk)\n"
    "\t\t{\n"
    "\t\t\tstd::cout << \"INJECT: routing failed for edge \"")
print("done")
