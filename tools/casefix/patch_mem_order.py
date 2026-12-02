#!/usr/bin/env python3
"""MEMORD: a memory recurrence must not be read before it is written.

gemm-style kernels do a read-modify-write on one array:

    A[i] = A[i] + B[i]*C[k] ...          LOAD A -> ... -> STORE A

The DFG records that as a recurrence (`<RecParents><RecParent idx="51"/>` on the
STORE, 51 being the LOAD).  When the store and the load land in the same phase,
the store of iteration i and the load of iteration i+1 happen in the SAME
cycle, and the load must see the value the store writes.  The simulator runs
tiles in the order y then x (CGRA::executeCycle), so the store's tile has to be
visited before the load's.  No mapper rule says so; when the search happens to
place the load first, the kernel accumulates one stale value per iteration
(gemm_w3: 82 of 771 values wrong, and swapping only the tile order in the
simulator makes it 771/0).

The patch filters candidate destinations in estimateRouting():
  * the node being placed (either the load or the store) and its recurrence
    partner already mapped, same phase -> the store must come first in (y, x);
  * a store whose recurrence load is not mapped yet is left alone.
MEM_ORDER=0 in the environment restores the upstream behaviour.

usage: patch_mem_order.py <mapper source tree>      (expects LOOP_GATE already applied)
"""
import io
import sys

MARK = "// MEMORD:"

HELPERS = r'''
// MEMORD: keep the read-modify-write of a memory recurrence in step order: the
// store of iteration i and the load of iteration i+1 may share a cycle, and the
// simulator then runs tiles in (y, x) order, so the store must come first.
// See tools/casefix/patch_mem_order.py.
namespace
{
bool moEnabled()
{
	const char *e = getenv("MEM_ORDER");
	return !(e && e[0] == '0');
}

int moKey(CGRAXMLCompile::DataPath *dp)
{
	CGRAXMLCompile::PE *pe = dp->getPE();
	return pe->Y * 1024 + pe->X;
}

bool moOk(CGRAXMLCompile::DFG *dfg, CGRAXMLCompile::DFGNode *node, CGRAXMLCompile::DataPath *dest, int lat, int ii)
{
	if (!moEnabled())
		return true;
	for (CGRAXMLCompile::DFGNode &cand : dfg->nodeList)
	{
		if (cand.recParents.empty() || cand.op.find("STORE") == std::string::npos)
			continue;
		for (CGRAXMLCompile::DFGNode *load : cand.recParents)
		{
			if (load == NULL || load->op.find("LOAD") == std::string::npos)
				continue;
			if (node != load && node != &cand)
				continue;
			CGRAXMLCompile::DataPath *dpL = (node == load) ? dest : load->rootDP;
			CGRAXMLCompile::DataPath *dpS = (node == &cand) ? dest : cand.rootDP;
			if (dpL == NULL || dpS == NULL)
				continue;
			int latL = (node == load) ? lat : dpL->getLat();
			int latS = (node == &cand) ? lat : dpS->getLat();
			int diff = ((latL - latS) % ii + ii) % ii;
			if (diff != 0)
				continue;
			if (moKey(dpS) > moKey(dpL))
				return false;
		}
	}
	return true;
}
} // namespace

'''

ANCHOR = (
    "\t\t\t// LOOP_GATE: skip a slot that would let the loop body start twice\n"
    "\t\t\tif (!lgOk(this->dfg, node, dest, minLatDestVal_prime, ii))\n"
    "\t\t\t{\n"
    "\t\t\t\tloopGateRejected = true;\n"
    "\t\t\t\tcontinue;\n"
    "\t\t\t}\n"
)

ADD = (
    "\t\t\t// MEMORD: a store and a load of one memory recurrence in the same cycle\n"
    "\t\t\t// must not be visited load-first by the simulator\n"
    "\t\t\tif (!moOk(this->dfg, node, dest, minLatDestVal_prime, ii))\n"
    "\t\t\t{\n"
    "\t\t\t\tmemOrdRejected = true;\n"
    "\t\t\t\tcontinue;\n"
    "\t\t\t}\n"
)

FLAG_OLD = "\tbool loopGateRejected = false; // LOOP_GATE:\n"
FLAG_NEW = FLAG_OLD + "\tbool memOrdRejected = false; // MEMORD:\n"

AFTER_OLD = "\tif (estimatedRoutesTemp.empty() && loopGateRejected)\n"
AFTER_NEW = "\tif (estimatedRoutesTemp.empty() && (loopGateRejected || memOrdRejected))\n"

MSG_OLD = '\t\tstd::cout << "LOOP_GATE: no slot keeps the loop gate for node " << node->idx << " (" << node->op << ")\\n";\n'
MSG_NEW = ('\t\tstd::cout << (memOrdRejected ? "MEMORD: no slot keeps the store before the load for node " '
           ': "LOOP_GATE: no slot keeps the loop gate for node ") << node->idx << " (" << node->op << ")\\n";\n')


def main():
    root = sys.argv[1].rstrip("/")
    path = root + "/src/mapper/PathFinderMapper.cpp"
    s = io.open(path, encoding="utf-8", errors="surrogateescape").read()
    if MARK in s:
        print("already patched:", path)
        return 0
    for name, a in (("loop_gate check", ANCHOR), ("flag", FLAG_OLD), ("after", AFTER_OLD), ("message", MSG_OLD)):
        assert s.count(a) == 1, "anchor not unique or missing: " + name
    s = s.replace(MSG_OLD, MSG_NEW)
    s = s.replace(AFTER_OLD, AFTER_NEW)
    s = s.replace(FLAG_OLD, FLAG_NEW)
    s = s.replace(ANCHOR, ANCHOR + ADD)
    f = s.find("bool CGRAXMLCompile::PathFinderMapper::estimateRouting(DFGNode *node,")
    assert f > 0
    s = s[:f] + HELPERS + s[f:]
    io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(s)
    print("patched:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
