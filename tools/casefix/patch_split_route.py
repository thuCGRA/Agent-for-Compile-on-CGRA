#!/usr/bin/env python3
"""SPLITROUTE: make `--pins_mode 7` a real routing stage for a given placement.

`--pins_mode 7` (PINONLY) already runs the mapper's own estimate + Route +
negotiation loop with every node's candidate set narrowed to its pin.  This
patch adds what was missing for it to stand in for "PathFinder does both":

  1. the absolute time.  A pin `node x y t lat` fixes the node's latency
     (lat = t + II*k), not just its phase.  Without it the estimate takes the
     earliest latency that routes, which need not be the one the placement was
     made for.
  2. a verdict.  With every phase pinned a larger II is a different problem, so
     a failure ends the run (FAILFAST) instead of `II++`.
  3. the emitter check as part of the negotiation (SPLIT_EMITNEG=0 turns it
     off).  A routing the emitter cannot encode is penalised on the offending
     ports and routed again, instead of giving up on the II.
  4. a hop-safe second search (SPLIT_HOPSAFE=0 turns it off).  The A* keeps one
     label per (port, cycle), the cheapest; when the cheapest way to a port has
     used more of the per-cycle hop budget than a dearer way, the search can
     miss a path that exists.  The joint mapper then simply places the node
     somewhere else.  A routing stage cannot, so on failure it searches once
     more preferring fewer hops, and lets the negotiation remove the congestion.

and two outputs/inputs for experiments:

  PLACEDUMP=1  print `### PLACE node x y t lat` for a successful mapping: the
               placement stage's hand-over
  HISTDUMP=1   print `### HIST port cost`: the congestion history the last
               negotiation round ran with
  HISTLOAD=f   (mode 7) start with that history.  This is NOT placement
               information; it exists to show what else the joint run's
               routing depended on.

    patch_split_route.py <mapper source dir>
"""
import io
import re
import sys

MARK = "// SPLITROUTE:"

PORT_WALK = r'''
// SPLITROUTE: every port of the architecture, once
static void splitAllPorts(CGRAXMLCompile::CGRA *top, std::vector<CGRAXMLCompile::Port *> &out)
{
	std::set<CGRAXMLCompile::Port *> seen;
	std::stack<CGRAXMLCompile::Module *> st;
	st.push(top);
	// a CGRA read from JSON keeps its time-extended modules in subModArr[t],
	// not in subModules
	for (auto &tm : top->subModArr)
		for (CGRAXMLCompile::Module *sm : tm.second)
			st.push(sm);
	while (!st.empty())
	{
		CGRAXMLCompile::Module *m = st.top();
		st.pop();
		std::vector<CGRAXMLCompile::Port *> ps;
		ps.insert(ps.end(), m->inputPorts.begin(), m->inputPorts.end());
		ps.insert(ps.end(), m->internalPorts.begin(), m->internalPorts.end());
		ps.insert(ps.end(), m->outputPorts.begin(), m->outputPorts.end());
		ps.insert(ps.end(), m->socketPorts.begin(), m->socketPorts.end());
		for (std::pair<CGRAXMLCompile::Port *, CGRAXMLCompile::Port *> rp : m->getRegPortPairs())
		{
			ps.push_back(rp.first);
			ps.push_back(rp.second);
		}
		for (CGRAXMLCompile::Port *p : ps)
		{
			if (p != NULL && seen.insert(p).second)
				out.push_back(p);
		}
		for (CGRAXMLCompile::Module *sm : m->subModules)
			st.push(sm);
	}
}

'''

EMIT_NEW = r'''bool CGRAXMLCompile::PathFinderMapper::emitConfigIsLegal(bool penalize)
{
	const char *e = getenv("EMITCHK");
	if (e && e[0] == '0')
		return true;
	const char *dirs[4] = {"NORTH", "EAST", "WEST", "SOUTH"};
	const char *regs[4] = {"NR", "ER", "WR", "SR"};
	bool legal = true;
	std::unordered_set<PE *> allPEs = cgra->getAllPEList();
	for (PE *pe : allPEs)
	{
		for (int i = 0; i < 4; ++i)
		{
			Port *in = pe->getInPort(std::string(dirs[i]) + "_I");
			Port *xb = pe->getInternalPort(std::string(dirs[i]) + "_XBARI");
			Port *ri = pe->getSingleRegPort(std::string(regs[i]) + "_RI");
			if (in == NULL || xb == NULL || ri == NULL)
				continue;
			if (in->getNode() && in->getNode() == xb->getNode() && in->getLat() == xb->getLat() &&
			    ri->getNode() && ri->getNode() == xb->getNode())
			{
				std::cout << "EMITCHK: " << pe->getName() << " " << dirs[i] << " would carry node "
				          << xb->getNode()->idx << " through the register and the crossbar in one cycle\n";
				legal = false;
				if (!penalize)
					return false;
				// SPLITROUTE: make this branch dearer for the next round
				ri->increastCongCost();
				xb->increastCongCost();
			}
		}
	}
	return legal;
}

'''


def sub1(text, pattern, repl, what, flags=0):
    new, n = re.subn(pattern, repl, text, count=1, flags=flags)
    if n != 1:
        sys.exit("patch_split_route: anchor not found: " + what)
    return new


def ind(m, lines):
    """Re-indent `lines` with the anchor's own indentation."""
    return "".join(m.group(1) + l + "\n" for l in lines)


def main():
    root = sys.argv[1].rstrip("/")
    cpp = root + "/src/mapper/PathFinderMapper.cpp"
    hdr_pf = root + "/include/morpher/mapper/PathFinderMapper.h"
    hdr_h = root + "/include/morpher/mapper/HeuristicMapper.h"
    hdr_port = root + "/include/morpher/arch/Port.h"
    drv = root + "/src/CGRA_xml_compiler.cpp"

    s = io.open(cpp, encoding="utf-8").read()
    if MARK in s:
        print("patch_split_route: already applied")
        return

    # 1. the pin's absolute time ------------------------------------------------
    s = sub1(s, r"\n([ \t]*)if \(pinsMode == 7\)\n",
             lambda m: "\n" + ind(m, ["int pinOnlyLat = -1; " + MARK + " the pinned absolute time, if the pin has one",
                                      "if (pinsMode == 7)"]),
             "PINONLY block")
    s = sub1(s, r"\n([ \t]*)candidateDests = keep;\n",
             lambda m: "\n" + ind(m, ["candidateDests = keep;",
                                      "pinOnlyLat = itp->second.lat; " + MARK]),
             "candidateDests = keep")
    s = sub1(s, r"\n([ \t]*)int minLatDestVal_prime = minLatDests\[dest\] \+ ii \* i;\n",
             lambda m: "\n" + ind(m, ["int minLatDestVal_prime = minLatDests[dest] + ii * i;",
                                      MARK + " the placement was made for this latency and no other",
                                      "if (pinOnlyLat >= 0 && minLatDestVal_prime != pinOnlyLat)",
                                      "\tcontinue;"]),
             "minLatDestVal_prime")
    s = sub1(s, r"\n([ \t]*)//[ \t]*LOG\(ROUTE\) << \"EstimateEouting end!\\n\";\n",
             lambda m: "\n" + ind(m, [MARK + " say which node could not be routed at its pin",
                                      "if (pinsMode == 7 && estimatedRoutes.empty())",
                                      "\tstd::cout << \"PINONLY: node \" << node->idx << \" (\" << node->op",
                                      "\t          << \") cannot be routed at its pin, lat = \" << pinOnlyLat << \"\\n\";",
                                      "//	LOG(ROUTE) << \"EstimateEouting end!\\n\";"]),
             "end of estimateRouting")

    # 3. the emitter check inside the negotiation -------------------------------
    s = sub1(s, r"\n([ \t]*)mapSuccess = updateCongestionCosts\(i\);\n",
             lambda m: "\n" + ind(m, ["mapSuccess = updateCongestionCosts(i);",
                                      MARK + " with a fixed placement an unencodable routing is one more",
                                      "// thing to negotiate away: penalise the ports and route again",
                                      "if (mapSuccess && pinsMode == 7 && pinsFixPhase() && splitKnob(\"SPLIT_EMITNEG\") &&",
                                      "    !emitConfigIsLegal(true))",
                                      "\tmapSuccess = false;"]),
             "updateCongestionCosts(i)")
    a = s.find("bool CGRAXMLCompile::PathFinderMapper::emitConfigIsLegal()")
    b = s.find("bool CGRAXMLCompile::PathFinderMapper::checkConflictedPortCompatibility()")
    if a < 0 or b < a:
        sys.exit("patch_split_route: emitConfigIsLegal not found (apply patch_emit_check.py first)")
    s = s[:a] + EMIT_NEW + s[b:]

    # 4. the hop-safe second search ------------------------------------------------
    s = sub1(s, r"\n([ \t]*)if \(cost_to_port\.find\(nextLatPort\) != cost_to_port\.end\(\)\)\n",
             lambda m: "\n" + ind(m, [MARK + " hops this step would have used of the per-cycle budget",
                                      "int splitNextHops = curr_hops_to_port[currPort];",
                                      "if (nextLatPort.first != currPort.first)",
                                      "\tsplitNextHops = 0;",
                                      "else if (nextLatPort.second->getPE() != currPort.second->getPE())",
                                      "\tsplitNextHops = curr_hops_to_port[currPort] + 1;",
                                      "if (cost_to_port.find(nextLatPort) != cost_to_port.end())"]),
             "A* relabel")
    s = sub1(s, r"\n([ \t]*)if \(cost_to_port\[nextLatPort\] > nextPortCost\)\n",
             lambda m: "\n" + ind(m, [MARK + " normally the cheaper label wins; in the hop-safe search the",
                                      "// label with fewer hops wins and the cost only breaks ties",
                                      "if (hopSafe ? (splitNextHops < curr_hops_to_port[nextLatPort] ||",
                                      "               (splitNextHops == curr_hops_to_port[nextLatPort] && cost_to_port[nextLatPort] > nextPortCost))",
                                      "            : (cost_to_port[nextLatPort] > nextPortCost))"]),
             "A* relabel condition")
    # upstream re-queues a relabelled port only on the long-path branch; the
    # hop-safe pass must re-expand it, the port may already have been popped
    a = s.find("if (hopSafe ? (splitNextHops < curr_hops_to_port[nextLatPort]")
    b = s.find("q.push(ph);", a)
    m = re.compile(r"\n([ \t]*)\}\n").search(s, b)
    if a < 0 or b < 0 or not m:
        sys.exit("patch_split_route: anchor not found: A* relabel push")
    s = s[:m.end()] + ind(m, ["else if (hopSafe)",
                              "{",
                              "\tq.push(port_heuristic(nextLatPort, end, nextPortCost)); " + MARK,
                              "}"]) + s[m.end():]
    s = sub1(s, r"\n([ \t]*)return false; //routing failure\n",
             lambda m: "\n" + ind(m, [MARK + " a routing stage cannot move the node, so look once more for a",
                                      "// path that fits the hop budget before calling the edge unroutable",
                                      "if (pinsMode == 7 && !hopSafe && splitKnob(\"SPLIT_HOPSAFE\"))",
                                      "{",
                                      "\thopSafe = true;",
                                      "\tbool splitOk = LeastCostPathAstar(start, end, endDP, path, cost, node, mutexPaths, currNode);",
                                      "\thopSafe = false;",
                                      "\tif (splitOk)",
                                      "\t\t++hopSafeUsed;",
                                      "\treturn splitOk;",
                                      "}",
                                      "return false; //routing failure"]),
             "A* failure return")

    # 5. hand-over out, history in/out -----------------------------------------------
    s = sub1(s, r"\n([ \t]*)moReport\(this->dfg, this->cgra->get_t_max\(\)\);",
             lambda m: "\n" + ind(m, [MARK + " the placement, as a routing stage needs it",
                                      "if (getenv(\"PLACEDUMP\"))",
                                      "{",
                                      "\tfor (DFGNode *pn : sortedNodeList)",
                                      "\t{",
                                      "\t\tPE *ppe = pn->rootDP->getPE();",
                                      "\t\tstd::cout << \"### PLACE \" << pn->idx << \" \" << ppe->getPosition_X() << \" \"",
                                      "\t\t          << ppe->getPosition_Y() << \" \" << ppe->T << \" \" << pn->rootDP->getLat() << \"\\n\";",
                                      "\t}",
                                      "}",
                                      "if (getenv(\"HISTDUMP\"))",
                                      "{",
                                      "\tstd::vector<Port *> hps;",
                                      "\tsplitAllPorts(this->cgra, hps);",
                                      "\tfor (Port *hp : hps)",
                                      "\t\tif (hp->getHistoryCost() > 0)",
                                      "\t\t\tstd::cout << \"### HIST \" << hp->getFullName() << \" \" << hp->getHistoryCost() << \"\\n\";",
                                      "}",
                                      "if (hopSafeUsed > 0)",
                                      "\tstd::cout << \"SPLITROUTE: \" << hopSafeUsed << \" path search(es) needed the hop-safe pass\\n\";"])
                       + m.group(1) + "moReport(this->dfg, this->cgra->get_t_max());",
             "moReport")
    s = sub1(s, r"\n([ \t]*)sortBackEdgePriorityASAP\(\);\n",
             lambda m: "\n" + ind(m, ["sortBackEdgePriorityASAP();",
                                      MARK + " experiment only: start from another run's congestion history",
                                      "hopSafeUsed = 0;",
                                      "if (pinsMode == 7 && getenv(\"HISTLOAD\"))",
                                      "{",
                                      "\tstd::map<std::string, int> hist;",
                                      "\tstd::ifstream hf(getenv(\"HISTLOAD\"));",
                                      "\tstd::string hname;",
                                      "\tint hcost;",
                                      "\twhile (hf >> hname >> hcost)",
                                      "\t\thist[hname] = hcost;",
                                      "\tstd::vector<Port *> hps;",
                                      "\tsplitAllPorts(this->cgra, hps);",
                                      "\tint hset = 0;",
                                      "\tfor (Port *hp : hps)",
                                      "\t{",
                                      "\t\tstd::map<std::string, int>::const_iterator hit = hist.find(hp->getFullName());",
                                      "\t\tif (hit != hist.end())",
                                      "\t\t{",
                                      "\t\t\thp->setHistoryCost(hit->second);",
                                      "\t\t\t++hset;",
                                      "\t\t}",
                                      "\t}",
                                      "\tstd::cout << \"SPLITROUTE: loaded congestion history for \" << hset << \" of \" << hist.size() << \" port(s)\\n\";",
                                      "}"]),
             "sortBackEdgePriorityASAP call")
    a = s.find("bool CGRAXMLCompile::PathFinderMapper::LeastCostPathAstar(")
    if a < 0:
        sys.exit("patch_split_route: LeastCostPathAstar not found")
    s = s[:a] + PORT_WALK.lstrip("\n") + r'''
// SPLITROUTE: a knob is on unless its environment variable starts with '0'
static bool splitKnob(const char *name)
{
	const char *v = getenv(name);
	return !(v && v[0] == '0');
}

''' + s[a:]
    io.open(cpp, "w", encoding="utf-8").write(s)

    h = io.open(hdr_pf, encoding="utf-8").read()
    h = sub1(h, r"\n([ \t]*)bool emitConfigIsLegal\(\);",
             lambda m: "\n" + ind(m, ["bool hopSafe = false; " + MARK + " the A* is in its hop-safe second pass",
                                      "int hopSafeUsed = 0;"])
                       + m.group(1) + "bool emitConfigIsLegal(bool penalize = false);",
             "emitConfigIsLegal declaration")
    io.open(hdr_pf, "w", encoding="utf-8").write(h)

    h = io.open(hdr_h, encoding="utf-8").read()
    h = sub1(h, r"\n([ \t]*)std::map<int, PinEntry> pins;\n",
             lambda m: "\n" + ind(m, ["std::map<int, PinEntry> pins;",
                                      MARK + " every pin fixes its phase, so the II is part of the placement",
                                      "bool pinsFixPhase() const",
                                      "{",
                                      "\tfor (std::map<int, PinEntry>::const_iterator it = pins.begin(); it != pins.end(); ++it)",
                                      "\t\tif (it->second.t < 0)",
                                      "\t\t\treturn false;",
                                      "\treturn !pins.empty();",
                                      "}"]),
             "pins map")
    io.open(hdr_h, "w", encoding="utf-8").write(h)

    h = io.open(hdr_port, encoding="utf-8").read()
    h = sub1(h, r"\n([ \t]*)int getHistoryCost\(\) \{ return history_cost; \}\n",
             lambda m: "\n" + ind(m, ["int getHistoryCost() { return history_cost; }",
                                      "void setHistoryCost(int c) { history_cost = c; } " + MARK]),
             "getHistoryCost")
    io.open(hdr_port, "w", encoding="utf-8").write(h)

    hdr_mod = root + "/include/morpher/arch/Module.h"
    h = io.open(hdr_mod, encoding="utf-8").read()
    h = sub1(h, r"\n([ \t]*)std::pair<Port \*, Port \*> getRegPort\(std::string Pname\);\n",
             lambda m: "\n" + ind(m, ["std::pair<Port *, Port *> getRegPort(std::string Pname);",
                                      "const std::vector<std::pair<Port *, Port *>> &getRegPortPairs() { return regPorts; } " + MARK]),
             "getRegPort declaration")
    io.open(hdr_mod, "w", encoding="utf-8").write(h)

    # 2. a verdict instead of II++ -------------------------------------------------
    d = io.open(drv, encoding="utf-8").read()
    d = sub1(d, r"bool injectGiven = \(args\.pins_mode == 6\) \|\|",
             "bool injectGiven = (args.pins_mode == 6) || (args.pins_mode == 7 && mapper->pinsFixPhase()) || /* SPLITROUTE */",
             "injectGiven")
    io.open(drv, "w", encoding="utf-8").write(d)
    print("patch_split_route: applied")


if __name__ == "__main__":
    main()
