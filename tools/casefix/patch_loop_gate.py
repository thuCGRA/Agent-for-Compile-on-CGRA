#!/usr/bin/env python3
"""LOOP_GATE: make the PathFinder mapper respect the loop-start handshake.

Morpher guards a kernel with two memory cells.  `LOADB loopstart` (L) reads a
flag every iteration and `STOREB loopstart` (S) clears it in the first one, so
the body is entered exactly once.  That only works when S really fires before L
reads again, i.e. within one II of L.  The upstream mapper has no such rule: it
places the constant that feeds S at any phase and S wherever the routing ends
up.  When S lands a whole period late, L reads 1 twice, the body starts twice
and a SELECT eventually sees both operands valid
(CGRATile.cpp: Assertion `!(I1isvalid && I2isvalid)').

The simulator starts a run at phase II-1, so a source placed at phase II-1
fires one period before its latency says.  With

    e(source) = -[lat % II == II-1] - lat / II
    e(node)   = max over forward data parents (SELECT: min)

the gate is   1 <= (lat(S) + II*e(S)) - (lat(L) + II*e(L)) <= II-1.

The patch filters candidate destinations in estimateRouting():
  * for S itself, with the exact formula;
  * for a source that feeds S (its constant) and for L, with the lower bound
    S can still reach, so the mapper does not paint itself into a corner.
LOOP_GATE=0 in the environment restores the upstream behaviour.

usage: patch_loop_gate.py <mapper source tree>
"""
import io
import sys

MARK = "// LOOP_GATE:"

HELPERS = r'''
// LOOP_GATE: the loop-start handshake (LOADB loopstart / STOREB loopstart) only
// works when the store fires within one II of the load.  See
// tools/casefix/patch_loop_gate.py for the derivation.
namespace
{
bool lgEnabled()
{
	const char *e = getenv("LOOP_GATE");
	return !(e && e[0] == '0');
}

bool lgIs(CGRAXMLCompile::DFGNode *n, const char *kind)
{
	return n->base_pointer_name == "loopstart" && n->op.find(kind) != std::string::npos;
}

bool lgIsSource(CGRAXMLCompile::DFGNode *n)
{
	for (CGRAXMLCompile::DFGNode *p : n->parents)
	{
		if (p->getOPtype(n) != "PS")
			return false;
	}
	return true;
}

int lgSourceIter(int lat, int ii)
{
	return -((lat % ii) == ii - 1 ? 1 : 0) - lat / ii;
}

// first iteration a mapped node really fires in; false when it is not known yet
bool lgFirstIter(CGRAXMLCompile::DFGNode *n, int ii, int &e, int depth)
{
	if (depth > 64 || n->rootDP == NULL)
		return false;
	if (lgIsSource(n))
	{
		e = lgSourceIter(n->rootDP->getLat(), ii);
		return true;
	}
	bool any = false;
	int best = 0;
	for (CGRAXMLCompile::DFGNode *p : n->parents)
	{
		if (p->getOPtype(n) == "PS" || p->childNextIter[n] != 0)
			continue;
		int pe;
		if (!lgFirstIter(p, ii, pe, depth + 1))
			continue;
		if (!any)
			best = pe;
		else if (n->op == "SELECT")
			best = std::min(best, pe);
		else
			best = std::max(best, pe);
		any = true;
	}
	if (!any)
		return false;
	e = best;
	return true;
}

CGRAXMLCompile::DFGNode *lgFind(CGRAXMLCompile::DFG *dfg, const char *kind)
{
	for (CGRAXMLCompile::DFGNode &n : dfg->nodeList)
	{
		if (lgIs(&n, kind))
			return &n;
	}
	return NULL;
}

// may `node` sit on `dest` at latency `lat` without breaking the gate?
bool lgOk(CGRAXMLCompile::DFG *dfg, CGRAXMLCompile::DFGNode *node, CGRAXMLCompile::DataPath *dest, int lat, int ii)
{
	if (!lgEnabled())
		return true;
	CGRAXMLCompile::DFGNode *L = lgFind(dfg, "LOAD");
	CGRAXMLCompile::DFGNode *S = lgFind(dfg, "STORE");
	if (L == NULL || S == NULL)
		return true;
	int myLat = dest->getFU()->supportedOPs[node->op];

	if (node == S)
	{
		if (L->rootDP == NULL)
			return true;
		int eL, eS;
		if (!lgFirstIter(L, ii, eL, 0))
			return true;
		bool any = false;
		for (CGRAXMLCompile::DFGNode *p : S->parents)
		{
			if (p->getOPtype(S) == "PS" || p->childNextIter[S] != 0)
				continue;
			int pe;
			if (!lgFirstIter(p, ii, pe, 0))
				continue;
			eS = any ? std::max(eS, pe) : pe;
			any = true;
		}
		if (!any)
			return true;
		int real = (lat + ii * eS) - (L->rootDP->getLat() + ii * eL);
		return real >= 1 && real <= ii - 1;
	}

	if (!lgIsSource(node))
		return true;

	// the other source that feeds S, if this node is one of the two
	CGRAXMLCompile::DFGNode *other = NULL;
	bool feeds = false;
	for (CGRAXMLCompile::DFGNode *p : S->parents)
	{
		if (p->getOPtype(S) == "PS" || p->childNextIter[S] != 0)
			continue;
		if (p == node)
			feeds = true;
		else if (lgIsSource(p))
			other = p;
	}
	if (!feeds || other == NULL || other->rootDP == NULL)
		return true;

	int oLat = other->rootDP->getLat();
	int oOp = other->rootDP->getFU()->supportedOPs[other->op];
	int eMe = lgSourceIter(lat, ii);
	int eOther = lgSourceIter(oLat, ii);
	int latL = (node == L) ? lat : oLat;
	int eL = (node == L) ? eMe : eOther;
	if (node != L && other != L)
		return true;
	int lo = std::max(lat + myLat, oLat + oOp); // earliest S can fire
	int real = (lo + ii * std::max(eMe, eOther)) - (latL + ii * eL);
	return real <= ii - 1;
}
} // namespace

'''

A_FUNC = "bool CGRAXMLCompile::PathFinderMapper::estimateRouting(DFGNode *node,"
A_PRIME = "\t\t\tint minLatDestVal_prime = minLatDests[dest] + ii * i;\n"
A_SUCC = "\tint minLatSucc = 1000000000;\n"
A_WHILE = "\twhile (!estimatedRoutesTemp.empty())\n"

CHECK = (
    "\t\t\t// LOOP_GATE: skip a slot that would let the loop body start twice\n"
    "\t\t\tif (!lgOk(this->dfg, node, dest, minLatDestVal_prime, ii))\n"
    "\t\t\t{\n"
    "\t\t\t\tloopGateRejected = true;\n"
    "\t\t\t\tcontinue;\n"
    "\t\t\t}\n"
)

AFTER = (
    "\t// LOOP_GATE: every slot was refused by the gate; name a node so that the\n"
    "\t// caller backtracks instead of reading an uninitialised pointer\n"
    "\tif (estimatedRoutesTemp.empty() && loopGateRejected)\n"
    "\t{\n"
    "\t\t*failedNode = node;\n"
    "\t\tfor (DFGNode *p : node->parents)\n"
    "\t\t{\n"
    "\t\t\tif (p->getOPtype(node) != \"PS\" && p->base_pointer_name != \"loopstart\")\n"
    "\t\t\t\t*failedNode = p;\n"
    "\t\t}\n"
    "\t\tstd::cout << \"LOOP_GATE: no slot keeps the loop gate for node \" << node->idx << \" (\" << node->op << \")\\n\";\n"
    "\t}\n\n"
)


def main():
    root = sys.argv[1].rstrip("/")
    path = root + "/src/mapper/PathFinderMapper.cpp"
    s = io.open(path, encoding="utf-8", errors="surrogateescape").read()
    if MARK in s:
        print("already patched:", path)
        return 0
    f0 = s.find(A_FUNC)
    assert f0 > 0, "estimateRouting not found"
    for name, a in (("prime", A_PRIME), ("succ", A_SUCC), ("while", A_WHILE)):
        assert s.find(a, f0) > 0, "anchor not found: " + name
    assert s.count(A_PRIME) == 1, "prime anchor not unique"

    # work back to front so earlier offsets stay valid
    w = s.find(A_WHILE, f0)
    s = s[:w] + AFTER + s[w:]
    p = s.find(A_PRIME, f0) + len(A_PRIME)
    s = s[:p] + CHECK + s[p:]
    m = s.find(A_SUCC, f0)
    s = s[:m] + "\tbool loopGateRejected = false; // LOOP_GATE:\n" + s[m:]
    s = s[:f0] + HELPERS + s[f0:]
    if "#include <cstdlib>" not in s:
        i = s.find("#include")
        s = s[:i] + "#include <cstdlib>\n" + s[i:]
    io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(s)
    print("patched:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
