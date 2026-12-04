#!/usr/bin/env python3
"""Give the simulator a cycle cap (SIMCAP) so a mapping bug cannot hang it.

hycube_sim terminates by watching two sentinels in the data memory:

    while(dmem[MEM_SIZE/2-1] == 0)   // loopend, address 2047 on 4x4 / 2 banks
        executeCycle(count++);

If the emitted configuration never performs the store that writes the loop-end
sentinel -- e.g. because the final loop-exit store ended up predicated off or
its operand chain was routed elsewhere -- the process spins forever.  Downstream
that shows up as "no Matches/Mismatches line: timeout after 300s", which is
indistinguishable from a slow but healthy simulation.  A cap turns it into a
fast, explicit failure.

Usage
-----
    SIMCAP=200000 hycube_simulator -c ... -d ... -a ...     # env form
    hycube_simulator -N 200000 -c ...                        # flag form
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
P = os.path.join(ROOT, "src", "simulator", "hycube_sim.cpp")
MARK = "// SIMCAP:"

F1_OLD = "\tint type = 1; //for the momory arrangement 1: memories on left 2: memories on both sides\n};"
F1_NEW = ("\tint type = 1; //for the momory arrangement 1: memories on left 2: memories on both sides\n"
          "\t// SIMCAP: 0 = unlimited.  Any positive value stops a simulation that never\n"
          "\t// writes the loop-end sentinel instead of spinning forever.\n"
          "\tint maxCycles = 0;\n};")

F2_OLD = 'while ((c = getopt(argc, argv, "c:d:a:m:x:y:t:")) != -1)'
F2_NEW = 'while ((c = getopt(argc, argv, "c:d:a:m:x:y:t:N:")) != -1)'

F3_OLD = """		case '?':
			if (optopt == 'c')"""
F3_NEW = """		case 'N': // SIMCAP
			ret.maxCycles = atoi(optarg);
			break;
		case '?':
			if (optopt == 'c')"""

F4_OLD = "\tint type = args.type;\n"
F4_NEW = ("\tint type = args.type;\n"
          "\tint maxCycles = args.maxCycles; // SIMCAP\n"
          "\t{ // SIMCAP: environment fallback so wrappers need not change their argv\n"
          "\t\tconst char *e = getenv(\"SIMCAP\");\n"
          "\t\tif (e && atoi(e) > 0) maxCycles = atoi(e);\n"
          "\t}\n")

F5_OLD = """	while(cgraInstance.dmem[MEM_SIZE/2-1]==0){
		cgraInstance.executeCycle(count);
		count++;
	}
"""
F5_NEW = """	while(cgraInstance.dmem[MEM_SIZE/2-1]==0){
		// SIMCAP: a configuration that never writes the loop-end sentinel used to
		// hang here forever, which downstream looks like a slow simulation.
		if(maxCycles > 0 && count >= maxCycles){
			cerr << "SIMCAP: cycle cap " << maxCycles
			     << " reached, the loop-end sentinel was never written\\n";
			return 3;
		}
		cgraInstance.executeCycle(count);
		count++;
	}
"""


def main():
    src = open(P).read()
    if MARK in src:
        print("already patched: %s" % P)
        return 0
    for old, new in ((F1_OLD, F1_NEW), (F2_OLD, F2_NEW), (F3_OLD, F3_NEW),
                     (F4_OLD, F4_NEW), (F5_OLD, F5_NEW)):
        if src.count(old) != 1:
            print("anchor not unique/found (%d): %r" % (src.count(old), old[:60]),
                  file=sys.stderr)
            return 1
        src = src.replace(old, new, 1)
    open(P, "w").write(src)
    print("patched %s (SIMCAP)" % P)
    return 0


if __name__ == "__main__":
    sys.exit(main())
