#!/usr/bin/env python3
"""MEMORD: a memory recurrence must not be read before it is written.

gemm-style kernels do a read-modify-write on one array:

    A[i] = A[i] + B[i]*C[k] ...          LOAD A -> ... -> STORE A

The DFG records that as a recurrence (`<RecParents><RecParent idx="51"/>` on the
STORE, 51 being the LOAD): the load of iteration i+1 must see what the store of
iteration i wrote.  Both operations touch the data memory in the cycle they
execute (CGRATile::execute calls load()/store() directly; the 2-cycle latency
of a memory PE only delays the value on its output).  With lat() the absolute
cycle of an operation, the store of iteration i runs at lat(S) + II*i and the
load of iteration i+1 at lat(L) + II*(i+1), so the dependence needs

    gap = lat(S) - lat(L) < II

gap == II puts both in ONE cycle.  What the load sees then is not in the DFG
and not in the architecture description; it is whatever the memory does on a
same-cycle read and write.  The simulator runs tiles in the order y then x
(CGRA::executeCycle), so there the load sees the new value exactly when the
store's tile is visited first.  gemm_w3 showed it: 82 of 771 values wrong, and
swapping only the tile order in the simulator makes it 771/0.

MEM_ORDER selects the rule (environment variable, read by the mapper):
  0  off: upstream behaviour
  1  default: gap == II (mod II) is allowed when the store's tile comes first
     in (y, x).  Correct for this simulator; relies on its visiting order.
  2  strict: gap < II.  Uses only the DFG and the schedule; does not depend on
     where the two operations sit or on how same-cycle accesses resolve.

Every successful Map() prints one line per recurrence pair:
  ### MEMORD pair store=<n> load=<n> latS=<c> latL=<c> gap=<c> ii=<c> keyS=<k> keyL=<k> mode=<m>
(key = y*1024 + x), so a run can be audited without re-deriving the schedule.

The patch filters candidate destinations in estimateRouting():
  * the node being placed (either the load or the store) and its recurrence
    partner already mapped -> apply the rule above;
  * a store whose recurrence load is not mapped yet is left alone.

usage: patch_mem_order.py <mapper source tree>      (expects LOOP_GATE already applied)
"""
import io
import sys

MARK = "// MEMORD:"

HELPERS = r'''
// MEMORD: keep the read-modify-write of a memory recurrence in step order.  The
// load of iteration i+1 must see the store of iteration i: lat(S) - lat(L) < II.
// At exactly II both share a cycle and the simulator's (y, x) tile order decides.
// MEM_ORDER = 0 off, 1 allow the shared cycle when the store's tile is first
// (default), 2 strict.  See tools/casefix/patch_mem_order.py.
namespace
{
int moMode()
{
	const char *e = getenv("MEM_ORDER");
	if (e == NULL || e[0] == '\0')
		return 1;
	return atoi(e);
}

int moKey(CGRAXMLCompile::DataPath *dp)
{
	CGRAXMLCompile::PE *pe = dp->getPE();
	return pe->Y * 1024 + pe->X;
}

bool moOk(CGRAXMLCompile::DFG *dfg, CGRAXMLCompile::DFGNode *node, CGRAXMLCompile::DataPath *dest, int lat, int ii)
{
	int mode = moMode();
	if (mode == 0)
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
			int gap = latS - latL;
			if (mode == 2)
			{
				if (gap >= ii)
					return false;
				continue;
			}
			int diff = ((gap % ii) + ii) % ii;
			if (diff != 0)
				continue;
			if (moKey(dpS) > moKey(dpL))
				return false;
		}
	}
	return true;
}

void moReport(CGRAXMLCompile::DFG *dfg, int ii)
{
	for (CGRAXMLCompile::DFGNode &cand : dfg->nodeList)
	{
		if (cand.recParents.empty() || cand.op.find("STORE") == std::string::npos)
			continue;
		for (CGRAXMLCompile::DFGNode *load : cand.recParents)
		{
			if (load == NULL || load->op.find("LOAD") == std::string::npos)
				continue;
			if (load->rootDP == NULL || cand.rootDP == NULL)
				continue;
			int latL = load->rootDP->getLat();
			int latS = cand.rootDP->getLat();
			std::cout << "### MEMORD pair store=" << cand.idx << " load=" << load->idx
			          << " latS=" << latS << " latL=" << latL << " gap=" << (latS - latL)
			          << " ii=" << ii << " keyS=" << moKey(cand.rootDP) << " keyL=" << moKey(load->rootDP)
			          << " mode=" << moMode() << "\n";
		}
	}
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
    "\t\t\t// MEMORD: the load of the next iteration must see this iteration's store\n"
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

# the mapping is complete here; EMITCHK (applied later) hooks the same line
DONE_OLD = "\t\tcheckConflictedPortCompatibility();\n"
DONE_NEW = DONE_OLD + "\t\tmoReport(this->dfg, this->cgra->get_t_max()); // MEMORD: audit line\n"


def main():
    root = sys.argv[1].rstrip("/")
    path = root + "/src/mapper/PathFinderMapper.cpp"
    s = io.open(path, encoding="utf-8", errors="surrogateescape").read()
    if MARK in s:
        print("already patched:", path)
        return 0
    for name, a in (("loop_gate check", ANCHOR), ("flag", FLAG_OLD), ("after", AFTER_OLD),
                    ("message", MSG_OLD), ("map done", DONE_OLD)):
        assert s.count(a) == 1, "anchor not unique or missing: " + name
    s = s.replace(MSG_OLD, MSG_NEW)
    s = s.replace(AFTER_OLD, AFTER_NEW)
    s = s.replace(FLAG_OLD, FLAG_NEW)
    s = s.replace(ANCHOR, ANCHOR + ADD)
    s = s.replace(DONE_OLD, DONE_NEW)
    f = s.find("bool CGRAXMLCompile::PathFinderMapper::estimateRouting(DFGNode *node,")
    assert f > 0
    s = s[:f] + HELPERS + s[f:]
    io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(s)
    print("patched:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
