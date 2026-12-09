/*
 * PathFinderMapper.cpp
 *
 *  Created on: 31 Mar 2018
 *      Author: manupa
 * 
 *  notes on the mapper (zhaoying):
 *  1) register connection in MRRG: to support store data into reg, it will connect reg.out -> reg.in (next cycle). It will also mark
 * 		this as a reg_conn to set latency as 1.
 * 	2) SortByASAPBAckEdge. It is sorted by path. 
 *  3) Each iteration, it will put the information of congested prt into congestedPorts. The port can only hold one data (even in code), so the
 * 	 later assignment will overwrite the old one. It uses congestedPorts to keep track of port history. It will set congested part a higher cost 
 * 		to avoid congestion in next iteration.
 * 	4) Conflict and congestion are different. Conflict means it cannot connect to multiple ports due to design limitation (usually between REGF 
 * 		and FU in N2N).
 * 	5) Backtrack means, when it cannot place/route for a node, it will undo for last mapped node.
 *  6) It seems mutexpath is useless.
 * 
 */

#include <morpher/mapper/PathFinderMapper.h>

#include <morpher/mapper/HeuristicMapper.h>
#include <queue>
#include <assert.h>
#include <math.h>
#include <algorithm> // std::reverse
#include <morpher/arch/DataPath.h>
#include <morpher/arch/FU.h>

#include <stack>
#include <functional>
#include <set>
#include <iostream>
#include <sstream>
#include <unordered_set>
#include <unordered_map>
#include <memory>
#include <bitset>

namespace CGRAXMLCompile
{

} /* namespace CGRAXMLCompile */

struct hash_LatPort { 
    size_t operator()(const pair<int, CGRAXMLCompile::Port*>& p) const
    { 
        auto hash1 = hash<int>{}(p.first); 
        auto hash2 = hash<CGRAXMLCompile::Port*>{}(p.second); 
        return hash1 ^ hash2; 
    } 
}; 

bool CGRAXMLCompile::PathFinderMapper::LeastCostPathAstar(LatPort start,
														  LatPort end, DataPath *endDP, std::vector<LatPort> &path, int &cost, DFGNode *node,
														  std::map<Port *, std::set<DFGNode *>> &mutexPaths, DFGNode *currNode)
{

	//	LOG(ROUTE) << "LeastCoastPath started with start=" << start->getFullName() << " to end=" << end->getFullName() << "\n";

	std::unordered_map<LatPort, int, hash_LatPort> cost_to_port;
	std::unordered_map<LatPort, LatPort, hash_LatPort> cameFrom;
	std::unordered_map<LatPort, int, hash_LatPort> curr_hops_to_port;

	path.clear();
	mutexPaths.clear();

	bool detailedDebug = false;
	// if(currNode->idx==53)detailedDebug=true;

	bool lessthanII = false;
	CGRA *cgra = endDP->getCGRA();
	int II = cgra->get_t_max();
	int latDiff = end.first - start.first;
	if (latDiff < II)
		lessthanII = true;

	struct port_heuristic
	{
		LatPort p;
		int heuristic;
		std::shared_ptr<std::unordered_set<Port *>> path;
		std::shared_ptr<std::vector<LatPort>> pathVec;

		int calc_heuristic(LatPort src, LatPort dest)
		{
			PE *srcPE = src.second->findParentPE();
			assert(srcPE);
			PE *destPE = dest.second->findParentPE();
			assert(destPE);

			CGRA *currCGRA = srcPE->getCGRA();
			assert(currCGRA);

			int dist_dest = std::abs(destPE->Y - srcPE->Y) + std::abs(destPE->X - srcPE->X) + std::abs(dest.first - src.first);
			// int dist_dest = std::abs(dest.first - src.first);
			return dist_dest;
		}

		//					port_heuristic(LatPort p, LatPort dest){
		//						this->p=p;
		//						heuristic=calc_heuristic(p,dest);
		//					}

		port_heuristic(LatPort p, int cost, bool islessThanII = true)
		{
			this->p = p;
			this->heuristic = cost;
			if (!islessThanII)
			{
				this->path = std::shared_ptr<std::unordered_set<Port *>>(new std::unordered_set<Port *>());
				this->pathVec = std::shared_ptr<std::vector<LatPort>>(new std::vector<LatPort>());
			}
		}

		port_heuristic(LatPort p, LatPort dest, int cost)
		{
			this->p = p;
			this->heuristic = cost * 100 + calc_heuristic(p, dest);
		}

		port_heuristic(LatPort p, LatPort dest, int cost, std::shared_ptr<std::unordered_set<Port *>> &path)
		{
			this->p = p;
			this->heuristic = cost * 100 + calc_heuristic(p, dest);
			this->path = path;
		}

		bool operator<(const port_heuristic &rhs) const
		{
			return this->heuristic > rhs.heuristic;
		}

		//		bool operator>(const port_heuristic& rhs) const{
		//			return this->heuristic > rhs.heuristic;
		//		}
	};

	// ROUTEGUIDE: pick the corridor for edge (producer -> consumer)
	const RouteGuide *routeGuide = NULL;
	{
		std::map<std::pair<int, int>, RouteGuide>::const_iterator rgit =
			guides.find(std::make_pair(node->idx, currNode->idx));
		if (rgit != guides.end())
			routeGuide = &rgit->second;
	}

	// ROUTEPATH: exact (PE, phase) waypoints for this edge
	const EdgePath *edgePath = NULL;
	if (!edgePaths.empty())
	{
		std::map<std::pair<int, int>, EdgePath>::const_iterator epit =
			edgePaths.find(std::make_pair(node->idx, currNode->idx));
		if (epit != edgePaths.end())
			edgePath = &epit->second;
	}
	std::map<std::pair<PE *, int>, int> guideIdx;
	if (edgePath != NULL)
	{
		PE *startPE = start.second->findParentPE();
		if (startPE == NULL || start.first % II != edgePath->steps[0].second ||
		    std::make_pair(startPE->getPosition_X(), startPE->getPosition_Y()) !=
		        edgePath->steps[0].first)
		{
			std::cout << "ROUTEPATH: path for edge " << node->idx << " -> " << currNode->idx
			          << " does not start at the producer, ignoring it\n";
			edgePath = NULL;
		}
		else
			guideIdx[std::make_pair(startPE, start.first)] = 0;
	}

	std::priority_queue<port_heuristic> q;

	q.push(port_heuristic(start, 0, lessthanII));

	//	path.push_back(start);

	cost_to_port[start] = 0;
	curr_hops_to_port[start] = 0;

	LatPort currPort;
	std::vector<LatPort> deadEnds;

	std::map<LatPort, std::shared_ptr<std::unordered_set<Port *>>> paths;

	std::unordered_set<Port *> emptyset;
	//		paths[start] = emptyset;
	//		paths[start].insert(start.second);

	std::vector<LatPort> finalPath;

	Port *newNodeDPOut = endDP->getPotOutputPort(currNode);
	std::set<Port *> newNodeDPOutCP = newNodeDPOut->getMod()->getConflictPorts(newNodeDPOut);
	std::set<Port *> endPortCP = end.second->getMod()->getConflictPorts(end.second);

	int curr_least_cost_to_end = INT32_MAX;

	while (!q.empty())
	{
		port_heuristic curr = q.top();
		currPort = curr.p;
		q.pop();
		std::unordered_set<Port *> *currPath;
		std::vector<LatPort> *currPathVec;

		if (!lessthanII)
		{
			currPath = curr.path.get();
			currPathVec = curr.pathVec.get();
			paths[currPort] = curr.path;
			if (currPort == end)
			{
				// ROUTEPATH: only accept the end once the whole sequence is consumed
				bool rpDone = true;
				if (edgePath != NULL)
				{
					PE *endPE = end.second->findParentPE();
					std::map<std::pair<PE *, int>, int>::const_iterator rpEnd =
						guideIdx.find(std::make_pair(endPE, end.first));
					int rpEndIdx = (rpEnd == guideIdx.end()) ? -1 : rpEnd->second;
					rpDone = (rpEndIdx == (int)edgePath->steps.size() - 1);
				}
				if (rpDone)
					finalPath = *curr.pathVec;
			}
		}

		if (detailedDebug){
			LOG(ROUTE) << "currPort=" << currPort.second->getFullName() << ",";
			if(currPort.second->getType() == IN) cout << "type=IN,";
			if(currPort.second->getType() == OUT) cout << "type=OUT,";
			if(currPort.second->getType() == INT) cout << "type=INT,";
		}
		if (detailedDebug)
			LOG(ROUTE) << "latency = " << currPort.first << "\n";

		assert(curr_hops_to_port.find(currPort) != curr_hops_to_port.end());
		if(curr_hops_to_port[currPort] > cgra->max_hops){
			continue;
		}

		if (currPort == end)
		{
			if(cost_to_port[currPort] < curr_least_cost_to_end){
				curr_least_cost_to_end = cost_to_port[currPort];
			}
			continue;
		}

		if(cost_to_port[currPort] > curr_least_cost_to_end){
			continue;
		}

		//		std::vector<Port*> nextPorts = currPort->getMod()->connections[currPort];
		//		if(currPort->getType()==OUT){
		//			if(currPort->getMod()->getParent()){
		//				for(Port* p : currPort->getMod()->getParent()->connections[currPort]){
		////					LOG(ROUTE) << currPort->getMod()->getParent()->getName() << "***************\n";
		//					nextPorts.push_back(p);
		//				}
		//			}
		//		}
		std::vector<LatPort> nextPorts = currPort.second->getMod()->getNextPorts(currPort, this);

		//		LOG(ROUTE) << "nextPorts size = " << nextPorts.size() << "\n";
		int q_len = q.size();

		for (LatPort nextLatPort : nextPorts)
		{
			Port *nextPort = nextLatPort.second;

			// INJECT_BUSY: do not step onto a port another producer already holds
			if (injectRouting && injectBusy > 0)
			{
				bool busy = false;
				const std::vector<std::tuple<DFGNode *, int, int> > &occ = nextPort->getMappedNodes();
				for (size_t oi = 0; oi < occ.size() && !busy; ++oi)
				{
					DFGNode *on = std::get<0>(occ[oi]);
					if (on == NULL || on == node)
						continue;
					if (injectBusy >= 2 || std::get<2>(occ[oi]) == nextLatPort.first)
						busy = true;
				}
				if (busy)
					continue;
			}

			// ROUTEGUIDE: keep the search inside the supplied corridor
			if (routeGuide != NULL)
			{
				PE *guideCurrPE = currPort.second->findParentPE();
				PE *guideNextPE = nextPort->findParentPE();
				if (guideNextPE != NULL && guideCurrPE != guideNextPE)
				{
					if (routeGuide->pes.find(std::make_pair(guideNextPE->getPosition_X(),
					                                        guideNextPE->getPosition_Y())) == routeGuide->pes.end())
						continue;
					if (curr_hops_to_port[currPort] + 1 > routeGuide->maxHops)
						continue;
				}
			}

			// ROUTEPATH: follow the ILP sequence hop by hop, phase included
			if (edgePath != NULL)
			{
				PE *rpCurrPE = currPort.second->findParentPE();
				PE *rpNextPE = nextPort->findParentPE();
				std::map<std::pair<PE *, int>, int>::const_iterator rpIt =
					guideIdx.find(std::make_pair(rpCurrPE, currPort.first));
				int rpIdx = (rpIt == guideIdx.end()) ? 0 : rpIt->second;
				bool rpHop = (rpNextPE != NULL && rpCurrPE != NULL && rpNextPE != rpCurrPE);
				bool rpReg = (nextLatPort.first != currPort.first);
				if (rpHop || rpReg)
				{
					int rpNext = rpIdx + 1;
					if (rpNext >= (int)edgePath->steps.size())
						continue;
					if (rpNextPE == NULL ||
					    std::make_pair(rpNextPE->getPosition_X(), rpNextPE->getPosition_Y()) !=
					        edgePath->steps[rpNext].first)
						continue;
					if (nextLatPort.first % II != edgePath->steps[rpNext].second)
						continue;
					guideIdx[std::make_pair(rpNextPE, nextLatPort.first)] = rpNext;
				}
				else if (rpNextPE != NULL)
					guideIdx[std::make_pair(rpNextPE, nextLatPort.first)] = rpIdx;
			}


			if (nextLatPort.first > end.first)
				continue; //continue if the next port has higher latency

			if((nextLatPort.second->getNode() == node))
			{
				if(nextLatPort.first != nextLatPort.second->getLat())
					continue;

			}// add code from Thilini

			assert(nextLatPort.first - currPort.first <= 1);


			//visiting the past port but if the latency is different then its not usable
			//need to check whether its visited on the same path
			//				if(std::find(paths[currPort].begin(),paths[currPort].end(),nextPort) != paths[currPort].end()){
			//					continue;
			//				}
			//				assert(paths.find(currPort)!=paths.end());
			//				assert(paths[currPort].size() == pathsLatPort[currPort].size());

			if (!lessthanII)
			{
				if (currPath->find(nextPort) != currPath->end())
				{
					continue;
				}
				bool conflictOnPath = false;
				for (Port *cp : nextPort->getMod()->getConflictPorts(nextPort))
				{
					if (currPath->find(cp) != currPath->end())
					{
						conflictOnPath = true;
						break;
					}
				}
				if (conflictOnPath)
				{
					continue;
				}
			}

			if (newNodeDPOutCP.find(nextPort) != newNodeDPOutCP.end())
			{
				continue;
			}

			if (endPortCP.find(nextPort) != endPortCP.end())
			{
				continue;
			}

			//				NodeLat nl = std::make_pair(node,nextLatPort.first);
			//				if(conflictedPorts[nextPort].find(nl) != conflictedPorts[nextPort].end()){
			//					continue;
			//				}

			//				bool isNextPortFree=false;
			//				bool isNextPortMutex=false;
			//				if(enableMutexPaths){
			//					if(nextPort->getNode()==NULL){
			//						isNextPortFree=true;
			//					}
			//					else if(dfg->mutexBBs[nextPort->getNode()->BB].find(node->BB)!=dfg->mutexBBs[nextPort->getNode()->BB].end()){
			//						// next BB is mutually exclusive with current nodes BB, then this can be mapped.
			//						isNextPortFree=true;
			//						isNextPortMutex=true;
			//						mutexPaths[nextPort].insert(nextPort->getNode());
			//						mutexPaths[nextPort].insert(node);
			//					}
			//				}
			//				else{
			//					if(nextPort->getNode()==NULL){
			//						isNextPortFree=true;
			//					}
			//				}

			if (currPort.second->getMod()->regCons[std::make_pair(currPort.second, nextLatPort.second)])
			{
				assert(nextLatPort.first != currPort.first);
			}

			bool isRegConType1 = currPort.second->getName().find("REG_O") != std::string::npos &&
								 nextLatPort.second->getName().find("REG_I") != std::string::npos;
			bool isRegConType2 = currPort.second->getName().find("_RO") != std::string::npos &&
								 nextLatPort.second->getName().find("_RI") != std::string::npos;

			if (isRegConType1 || isRegConType2)
			{
				// LOG(ROUTE) << "src=" << currPort.second->getFullName() << ",dest=" << nextLatPort.second->getFullName() << "\n";
				if (nextLatPort.first == currPort.first)
				{
					nextLatPort.first = nextLatPort.first + 1;
				}
			}

			if (true)
			{ // unmapped port
				if (detailedDebug)
					LOG(ROUTE) << "\tnextPort=" << nextPort->getFullName() << ",";
				if (detailedDebug)
					LOG(ROUTE) << "latency = " << nextLatPort.first << ",";
				int nextPortCost = cost_to_port[currPort] + calculateCost(currPort, nextLatPort, end);
			

				if (nextPort->getNode() == node)
				{
					nextPortCost = cost_to_port[currPort];
				}

				if (checkRecParentViolation(currNode, nextLatPort))
				{
					LOG(ROUTE) << "Port is not inserted, since it violated recurrence parent..\n";
					continue;
				}
				if (detailedDebug)
					LOG(ROUTE) << "cost=" << nextPortCost << "\n";
				//					if(isNextPortMutex){
				//						//no cost is added in using mutually exclusive routes
				//						nextPortCost = cost_to_port[currPort];
				//					}

				if (nextPortCost < cost_to_port[currPort])
				{
					LOG(ROUTE) << "nextPortCost = " << nextPortCost << "\n";
					LOG(ROUTE) << "cost_to_port[currPort] = " << cost_to_port[currPort] << "\n";
				}
				assert(nextPortCost >= cost_to_port[currPort]);

				if (cost_to_port.find(nextLatPort) != cost_to_port.end())
				{
					if (cost_to_port[nextLatPort] > nextPortCost)
					{
						cost_to_port[nextLatPort] = nextPortCost;
						cameFrom[nextLatPort] = currPort;

						if(nextLatPort.first == currPort.first && nextLatPort.second->getPE() != currPort.second->getPE()){
							//next latport is inter-PE connection and it is not increasing latency
							//therefore it should be a hop
							curr_hops_to_port[nextLatPort] = curr_hops_to_port[currPort] + 1;
						}
						else if(nextLatPort.first != currPort.first){
							curr_hops_to_port[nextLatPort] = 0;
						}
						else{
							curr_hops_to_port[nextLatPort] = curr_hops_to_port[currPort];
						}	

						//							paths[nextLatPort]=paths[currPort];
						//							paths[nextLatPort].insert(nextLatPort.second);
						//							currPath.insert(currPort.second);

						//							pathsLatPort[nextLatPort]=pathsLatPort[currPort];
						//							pathsLatPort[nextLatPort].push_back(currPort);
						if (!lessthanII)
						{
							std::shared_ptr<std::unordered_set<Port *>> newPath = std::shared_ptr<std::unordered_set<Port *>>(new std::unordered_set<Port *>(*currPath));
							newPath->insert(currPort.second);
							port_heuristic ph(nextLatPort, end, nextPortCost, newPath);
							ph.pathVec = std::shared_ptr<std::vector<LatPort>>(new std::vector<LatPort>(*currPathVec));
							ph.pathVec->push_back(currPort);
							q.push(ph);
						}
					}
					else
					{
						if (detailedDebug)
							LOG(ROUTE) << "Port is not inserted..\n";
					}
				}
				else
				{
					cost_to_port[nextLatPort] = nextPortCost;
					cameFrom[nextLatPort] = currPort;

					if(nextLatPort.first == currPort.first && nextLatPort.second->getPE() != currPort.second->getPE()){
						//next latport is inter-PE connection and it is not increasing latency
						//therefore it should be a hop
						curr_hops_to_port[nextLatPort] = curr_hops_to_port[currPort] + 1;
					}
					else if(nextLatPort.first != currPort.first){
						curr_hops_to_port[nextLatPort] = 0;
					}	
					else{
						curr_hops_to_port[nextLatPort] = curr_hops_to_port[currPort];
					}	

					//						assert(paths.find(nextLatPort)==paths.end());
					//						paths[nextLatPort]=paths[currPort];
					//						paths[nextLatPort].insert(nextLatPort.second);
					//						paths[nextLatPort].insert(currPort.second);
					//						currPath.insert(currPort.second);

					//						pathsLatPort[nextLatPort]=pathsLatPort[currPort];
					//						pathsLatPort[nextLatPort].push_back(currPort);

					if (!lessthanII)
					{
						std::shared_ptr<std::unordered_set<Port *>> newPath = std::shared_ptr<std::unordered_set<Port *>>(new std::unordered_set<Port *>(*currPath));
						newPath->insert(currPort.second);
						port_heuristic ph(nextLatPort, end, nextPortCost, newPath);
						ph.pathVec = std::shared_ptr<std::vector<LatPort>>(new std::vector<LatPort>(*currPathVec));
						ph.pathVec->push_back(currPort);
						q.push(ph);
					}
					else
					{
						q.push(port_heuristic(nextLatPort, end, nextPortCost));
					}
				}
			}
			else
			{
				assert(false);
				if (detailedDebug)
					LOG(ROUTE) << "\t[MAPPED=" << nextPort->getNode()->idx << "]nextPort=" << nextPort->getFullName() << "\n";
			}
		}
		if (q.size() == q_len)
		{
			deadEnds.push_back(currPort);
		}
	}

	//		if(detailedDebug) assert(false);

	//		if(currPort!=end){
	if (cameFrom.find(end) == cameFrom.end())
	{
		path.clear();
		for (LatPort p : deadEnds)
		{
			std::vector<LatPort> tmpPath;
			while (p != start)
			{
				tmpPath.push_back(p);
				assert(cameFrom.find(p) != cameFrom.end());
				p = cameFrom[p];
			}
			tmpPath.push_back(start);
			std::reverse(tmpPath.begin(), tmpPath.end());

			for (LatPort p2 : tmpPath)
			{
				path.push_back(p2);
			}
		}

		//			if(currNode->idx == 29){
		//				LOG(ROUTE) << "LeastCostPath failed!\n";
		//				LOG(ROUTE) << "Path::";
		//				for(LatPort p : path){
		////					if()
		//					std::cout  << p.second->getFullName() << ",lat=" << p.first << "-->\n";
		//				}
		//				LOG(ROUTE) << "\n";
		//			}

		return false; //routing failure
	}

	path.clear();
	//		assert(currPort==end);
	//		assert(currPort==end);
	currPort = end;
	while (currPort != start)
	{
		path.push_back(currPort);
		assert(cameFrom.find(currPort) != cameFrom.end());
		assert(currPort != cameFrom[currPort]);
		currPort = cameFrom[currPort];
	}
	path.push_back(start);
	std::reverse(path.begin(), path.end());
	cost = cost_to_port[end];

	cost += endDP->getPotOutputPort(currNode)->getCongCost();

	//		if(currNode->idx == 9){
	//			LOG(ROUTE) << "Path::";
	//			for(LatPort p : path){
	//				std::cout  << p.second->getFullName() << ",lat=" << p.first << "-->\n";
	//			}
	//			LOG(ROUTE) << "\n";
	//			LOG(ROUTE) << "LeastCostPath success!\n";
	//		}

	//check if paths is working
	if (!lessthanII)
	{
		paths[end]->insert(end.second);
		finalPath.push_back(end);
		if (paths[end]->size() != path.size())
		{
			LOG(ROUTE) << "paths[end] size = " << paths[end]->size() << ",path.size() = " << path.size() << "\n";

			LOG(ROUTE) << "path = \n";
			for (LatPort lp : path)
			{
				LOG(ROUTE) << lp.second->getFullName() << ",lat=" << lp.first << "\n";
				if (paths[end]->find(lp.second) == paths[end]->end())
				{
					LOG(ROUTE) << "Not found in paths!\n";
					//					assert(false);
				}
			}

			LOG(ROUTE) << "paths[end] = \n";
			for (Port *p : *paths[end])
			{
				LOG(ROUTE) << p->getFullName() << "\n";
			}

			LOG(ROUTE) << "finalPath = \n";
			for (LatPort lp : finalPath)
			{
				LOG(ROUTE) << lp.second->getFullName() << ",lat=" << lp.first << "\n";
			}
			//				assert(false);
		}
		//			assert(paths[end]->size() == path.size());
		path.clear();
		path = finalPath;
	}
	//		for (int i = 0; i < path.size(); ++i) {
	//			assert(paths[end][i] == path[i].second);
	//		}

	return true;
}

bool CGRAXMLCompile::PathFinderMapper::estimateRouting(DFGNode *node,
													   std::priority_queue<dest_with_cost> &estimatedRoutes,
													   DFGNode **failedNode)
{

	std::map<DFGNode *, std::vector<Port *>> possibleStarts;
	std::map<DFGNode *, Port *> alreadyMappedChildPorts;

	bool detailedDebug = false;
	// if(node->idx==1)detailedDebug=true;

	LOG(ROUTE) << "EstimateEouting begin...\n";

	for (DFGNode *parent : node->parents)
	{
		LOG(ROUTE) << "parent = " << parent->idx << "\n";
		if (parent->rootDP != NULL)
		{ //already mapped
			LOG(ROUTE) << "add parent to starts = " << parent->idx << "\n";
			assert(parent->rootDP->getOutputDP()->getOutPort("T"));
			possibleStarts[parent].push_back(parent->rootDP->getOutputDP()->getOutPort("T"));

			for (std::pair<Port *, int> pair : parent->routingPorts)
			{
				Port *p = pair.first;
				assert(p->getLat() != -1);
				//				possibleStarts[parent].push_back(p);
			}
		}
	}

	for (DFGNode *child : node->children)
	{
		if (child->rootDP != NULL)
		{ // already mapped
			LOG(ROUTE)<< "child=" << child->idx << ",childOpType=" << node->childrenOPType[child] << "\n";
			assert(child->rootDP->getLat() != -1);
			if (node->childrenOPType[child] == "PS")
			{
				LOG(ROUTE)<< "Skipping.....\n";
				continue;
			}
			assert(child->rootDP->getInPort(node->childrenOPType[child]));
			alreadyMappedChildPorts[child] = child->rootDP->getInPort(node->childrenOPType[child]);

			int ii = child->rootDP->getCGRA()->get_t_max();
			assert(child->rootDP->getLat() != -1);

			//Previsouly, this assumes that mapped children are for next iteration.
			// For SA, the mapped children might not be so. 
			if(node->childNextIter[child] == 1){
				alreadyMappedChildPorts[child]->setLat(child->rootDP->getLat() + ii);
			}else if (node->childNextIter[child] == 0){
				if(mapping_method_name.find("SA") != std::string::npos){
					assert(false);
				}
				alreadyMappedChildPorts[child]->setLat(child->rootDP->getLat() );
			}else {
				assert(false);
			}
			
		}
		else if(child->idx == node->idx){
			//adding a placeholder as this will be modified according to the destination in consideration.
			alreadyMappedChildPorts[child] == NULL;
		}
	}

	std::vector<DataPath *> candidateDests;
	int penalty = 0;
	std::map<DataPath *, int> dpPenaltyMap;

	unordered_set<PE *> allPEs = cgra->getAllPEList();
	for (PE *currPE : allPEs)
	{
		for (Module *submod : currPE->subModules)
		{
			if (FU *fu = dynamic_cast<FU *>(submod))
			{

				if (fu->supportedOPs.find(node->op) == fu->supportedOPs.end())
				{
					continue;
				}

				if (fu->currOP.compare(node->op) == 0)
				{
					for (Module *submodFU : fu->subModules)
					{
						if (DataPath *dp = dynamic_cast<DataPath *>(submodFU))
						{

							if(cgra->is_spm_modelled){
								if(!node->base_pointer_name.empty()){
									//base pointer name is not empty
									if(dp->accesible_memvars.find(node->base_pointer_name) == dp->accesible_memvars.end()){
										//this dp does not support the variable
										continue;
									}
								}
							}
							
							if (checkDPFree(dp, node, penalty))
							{
								//									if(dp->getMappedNode()==NULL){
								//									if(dataPathCheck(dp,&node)){

								if (node->blacklistDest.find(dp) == node->blacklistDest.end())
								{
									candidateDests.push_back(dp);
									dpPenaltyMap[dp] = penalty;
								}
							}
						}
					}
				}
				else if (fu->currOP.compare("NOP") == 0)
				{
					for (Module *submodFU : fu->subModules)
					{
						if (DataPath *dp = dynamic_cast<DataPath *>(submodFU))
						{

							bool is_mem_op = node->op.find("LOAD") != string::npos || node->op.find("STORE") != string::npos;
							if(cgra->is_spm_modelled){
								if(!node->base_pointer_name.empty() && is_mem_op){
									//base pointer name is not empty
									if(dp->accesible_memvars.find(node->base_pointer_name) == dp->accesible_memvars.end()){
										//this dp does not support the variable
										LOG(ROUTE) << "memvar=" << node->base_pointer_name <<  " is not supported in " << dp->getFullName() << "\n";
										continue;
									}
								}
							}

							if (checkDPFree(dp, node, penalty))
							{
								//									if(dp->getMappedNode()==NULL){
								//									if(dataPathCheck(dp,&node)){

								if (node->blacklistDest.find(dp) == node->blacklistDest.end())
								{
									candidateDests.push_back(dp);
									dpPenaltyMap[dp] = penalty;
								}
							}
						}
					}
				}
			}
		}
	}

	LOG(ROUTE)<< "Candidate Dests = " << candidateDests.size() << "\n";
	if (candidateDests.empty())
		return false;

	// PINONLY: with an external placement the candidate set *is* the answer.
	// Narrow it before any estimation so the native estimate + Route() below
	// run on exactly the (x, y, t) the solver chose, and Route() still gets to
	// reject it if the live port graph cannot be routed.
	if (pinsMode == 7)
	{
		std::map<int, PinEntry>::const_iterator itp = pins.find(node->idx);
		if (itp == pins.end())
		{
			std::cout << "PINONLY: node " << node->idx << " (" << node->op << ") has no pin\n";
			return false;
		}
		std::vector<DataPath *> keep;
		for (DataPath *d : candidateDests)
		{
			PE *pe = d->getPE();
			if (pe->getPosition_X() != itp->second.x || pe->getPosition_Y() != itp->second.y)
				continue;
			if (itp->second.t >= 0 && pe->T != itp->second.t)
				continue;
			keep.push_back(d);
		}
		if (keep.empty())
		{
			std::cout << "PINONLY: node " << node->idx << " (" << node->op << ") pin ("
					  << itp->second.x << "," << itp->second.y << "," << itp->second.t
					  << ") is not a free datapath among " << candidateDests.size() << " candidate(s)\n";
			return false;
		}
		candidateDests = keep;
		std::cout << "PINONLY: node " << node->idx << " (" << node->op << ") restricted to ("
				  << itp->second.x << "," << itp->second.y << "," << itp->second.t << ")\n";
	}
	//	assert(candidateDests.size()!=0);
	//	node->blacklistDest.clear();

	//	int minLat = getlatMinStarts(possibleStarts);
	LOG(ROUTE)<< "getlatMinStartsPHI\n";
	int minLat = getlatMinStartsPHI(node, possibleStarts);
	LOG(ROUTE)<< "getLatCandDests\n";
	std::map<DataPath *, int> minLatDests = getLatCandDests(candidateDests, minLat);
	bool changed = false;
	LOG(ROUTE)<< "modifyMaxLatCandDest\n";
	candidateDests = modifyMaxLatCandDest(minLatDests, node, changed);
	LOG(ROUTE)<< "Candidate Dests = " << candidateDests.size() << "\n";
	int ii = this->cgra->get_t_max();

	int minLatSucc = 1000000000;
	std::priority_queue<dest_with_cost> estimatedRoutesTemp;

	int allowed_time_steps_for_connection = 30;
	int iterations = allowed_time_steps_for_connection;

	//Route Estimation
	for (int i = 0; i < iterations; ++i)
	{
		bool pathFromParentExist = false;
		bool pathExistMappedChild = false;

		for (DataPath *dest : candidateDests)
		{
			int minLatDestVal_prime = minLatDests[dest] + ii * i;
			std::stringstream output_stream;
			output_stream << "Candidate Dest =" ;
			output_stream << dest->getPE()->getName() << ".";
			output_stream << dest->getFU()->getName() << ".";
			output_stream<< dest->getName() << "\n";
			LOG(ROUTE)<<output_stream.str();

			//		std::map<DFGNode*,std::priority_queue<cand_src_with_cost>> parentStartLocs;
			std::priority_queue<parent_cand_src_with_cost> parentStartLocs;
			int minLatDestVal = minLatDestVal_prime;
			pathFromParentExist = true;
			for (std::pair<DFGNode *, std::vector<Port *>> pair : possibleStarts)
			{
				LOG(ROUTE)<<"estimate parent:"<<pair.first->idx<<" port size:"<<pair.second.size();
				DFGNode *parent = pair.first;

				//Skip parent if the edge is pseudo
				if (parent->getOPtype(node) == "PS")
					continue;

				Port *destPort = dest->getInPort(parent->getOPtype(node));
				minLatDestVal = minLatDestVal_prime + parent->childNextIter[node] * ii;

				std::priority_queue<cand_src_with_cost> res;

				for (Port *startCand : pair.second)
				{
					int cost;
					std::vector<LatPort> path;
					std::map<Port *, std::set<DFGNode *>> mutexPaths;
					LOG(ROUTE)<< "par Estimating Path" << startCand->getFullName() << "," << startCand->getLat() << ","
								  << "--->" << destPort->getFullName() << "," << minLatDestVal << "," << ",parent_node = " << parent->idx
								  << "\n";

					LatPort startCandLat = std::make_pair(startCand->getLat(), startCand);
					assert(startCand->getLat() != -1);
					LatPort destPortLat = std::make_pair(minLatDestVal, destPort);

					LOG(ROUTE) << "lat = " << destPortLat.first << ",PE=" << destPort->getMod()->getPE()->getName() << ",t=" <<  destPort->getMod()->getPE()->T << "\n";
					assert((minLatDestVal) % destPort->getMod()->getCGRA()->get_t_max() == destPort->getMod()->getPE()->T);

					bool pathExist = false;
					{
						FU *parentFU = dest->getFU();
						assert(parentFU->supportedOPs.find(node->op) != parentFU->supportedOPs.end());
						int latency = parentFU->supportedOPs[node->op];
						Port *destPort = dest->getOutputPort(latency);
						LatPort destPortLat = std::make_pair(minLatDestVal + latency, destPort);

						if (canExitCurrPE(destPortLat))
						{
							pathExist = true;
						}
						else
						{
							LOG(ROUTE)<< "Cannot exit from :" << destPortLat.second->getFullName() << "\n";
						}
					}

					pathExist = pathExist & LeastCostPathAstar(startCandLat, destPortLat, dest, path, cost, parent, mutexPaths, node);
					path.clear();
					if (!pathExist)
					{
						LOG(ROUTE)<< "par Estimate Path Failed :: " << startCand->getFullName() << "--->" << destPort->getFullName() << "\n";
						continue;
					}
					cost += dpPenaltyMap[dest];
					res.push(cand_src_with_cost(startCandLat, destPortLat, cost));
				}
				if (res.empty())
				{
					pathFromParentExist = false;
					*failedNode = parent;
					break;
				}
				parent_cand_src_with_cost pcswc(parent, res);
				parentStartLocs.push(pcswc);
			}

			if (!pathFromParentExist)
			{
				continue;
			}

			//		for(std::pair<DFGNode*,std::priority_queue<cand_src_with_cost>> pair : parentStartLocs){
			//			DFGNode* parent = pair.first;
			//			pathFromParentExist = pathFromParentExist & (!parentStartLocs[parent].empty());
			//		}
			//		if(!pathFromParentExist){
			//			continue;
			//		}

			pathExistMappedChild = true;
			std::priority_queue<dest_child_with_cost> alreadyMappedChilds;
			for (std::pair<DFGNode *, Port *> pair : alreadyMappedChildPorts)
			{
				DFGNode *child = pair.first;
				Port *childDestPort = pair.second;
				DataPath* childDP = child->rootDP;

				if (child->idx == node->idx)
				{
					childDestPort = dest->getInPort(node->childrenOPType[child]);
					LOG(ROUTE) << "setting latency = " << minLatDestVal + ii << "\n";
					childDestPort->setLat(minLatDestVal + ii);
					childDP = dest;
				}

				std::vector<LatPort> path;
				int cost;

				FU *parentFU = dest->getFU();
				assert(parentFU->supportedOPs.find(node->op) != parentFU->supportedOPs.end());
				int latency = parentFU->supportedOPs[node->op];
				Port *destPort = dest->getOutputPort(latency);

				std::map<Port *, std::set<DFGNode *>> mutexPaths;
				LOG(ROUTE)<< "already child Estimating Path" << destPort->getFullName() << "," << minLatDestVal + latency << ","
							  << "--->" << childDestPort->getFullName() << "," << childDestPort->getLat() << "," << "exist_child = " << child->idx  
							  << "\n";
				LOG(ROUTE)<< "lat = " << childDestPort->getLat() << ",PE=" << childDestPort->getMod()->getPE()->getName() << ",t=" << childDestPort->getMod()->getPE()->T << "\n";

				LatPort childDestPortLat = std::make_pair(childDestPort->getLat(), childDestPort);
				assert(childDestPort->getLat() != -1);
				LatPort destPortLat = std::make_pair(minLatDestVal + latency, destPort);

				pathExistMappedChild = pathExistMappedChild & LeastCostPathAstar(destPortLat, childDestPortLat, childDP, path, cost, node, mutexPaths, child);

				if (!pathExistMappedChild)
				{
					*failedNode = child;
					break;
				}

				dest_child_with_cost dcwc(child,childDP, childDestPortLat, destPortLat, cost);
				alreadyMappedChilds.push(dcwc);
			}
			if (!pathExistMappedChild)
			{
				if (detailedDebug)
					LOG(ROUTE)<< "already child Estimating Path Failed!\n";
				continue; //if it cannot be mapped to child abort the estimation for this dest
			}

			assert(pathFromParentExist);
			assert(pathExistMappedChild);
			dest_with_cost dest_with_cost_ins(parentStartLocs, alreadyMappedChilds, dest, minLatDestVal_prime, node, 0, this->dfg->unmappedMemOps, this);

			if (minLatDestVal_prime < minLatSucc)
			{
				minLatSucc = minLatDestVal_prime;
			}

			estimatedRoutesTemp.push(dest_with_cost_ins);
		}
		if (pathFromParentExist & pathExistMappedChild)
			break;
	}

	while (!estimatedRoutesTemp.empty())
	{
		dest_with_cost top = estimatedRoutesTemp.top();
		estimatedRoutesTemp.pop();
		// ALLPHASE: with an external placement every phase must stay reachable.
		// The minLatSucc filter below keeps only the earliest arrival phase, which
		// silently hides later-phase destinations from applyPins().
		if (pinsMode != 0 || minLatDests[top.dest] == minLatSucc || !changed)
			estimatedRoutes.push(top);
	}

	//	LOG(ROUTE) << "EstimateEouting end!\n";
	//	if(estimatedRoutes.empty()) assert(*failedNode!=NULL);
	return !estimatedRoutes.empty();
}

bool CGRAXMLCompile::PathFinderMapper::Route(DFGNode *node,
											 std::priority_queue<dest_with_cost> &estimatedRoutes,
											 DFGNode **failedNode)
{

	LOG(ROUTE) << "Route begin...\n";

	int parentRoutingPortCount = 0;
	int routedParents = 0;

	for (DFGNode *parent : node->parents)
	{
		int thisParentNodeCount = 0;
		if (parent->rootDP != NULL)
		{
			thisParentNodeCount = parent->routingPorts.size();
		}

		//		if(thisParentNodeCount>0){
		//			routedParents++;
		//			thisParentNodeCount--; //remove the T port in the cout
		//		}
		parentRoutingPortCount += thisParentNodeCount;
	}
	//	if(parentRoutingPortCount>0){
	//		parentRoutingPortCount-=1; //remove the T port in the cout
	//	}

	int addedRoutingParentPorts = 0;

	bool routeSucc = false;
	dest_with_cost currDest;
	while (!estimatedRoutes.empty())
	{
		currDest = estimatedRoutes.top();
		estimatedRoutes.pop();

		if (currDest.dest->getMappedNode() != NULL)
		{
			LOG(ROUTE) << "currDest is not NULL \n";
			LOG(ROUTE) << "currDP:" << currDest.dest->getName() << ",currPE:" << currDest.dest->getPE()->getName() << "\n";
			LOG(ROUTE) << "currNode:" << currDest.dest->getMappedNode()->idx << "\n";
		}
		// ALLPHASE: with 63 candidates a destination may already be taken; skip it
		// instead of asserting (Debug builds used to abort here).
		if (pinsMode != 0 && currDest.dest->getMappedNode() != NULL)
			continue;
		assert(currDest.dest->getMappedNode() == NULL);
		LOG(ROUTE) << "alreadyMappedChilds = " << currDest.alreadyMappedChilds.size() << "\n";

		bool alreadMappedChildRouteSucc = true; //this will change to false if failure in alreadyMappedChilds
		std::map<DFGNode *, std::vector<LatPort>> mappedChildPaths;
		std::map<DFGNode *, std::map<Port *, std::set<DFGNode *>>> mappedChildMutexPaths;
		while (!currDest.alreadyMappedChilds.empty())
		{
			dest_child_with_cost dest_child_with_cost_ins = currDest.alreadyMappedChilds.top();
			currDest.alreadyMappedChilds.pop();

			std::vector<LatPort> possibleStarts;
			possibleStarts.clear();
			possibleStarts.push_back(dest_child_with_cost_ins.startPort);
			for (std::pair<Port *, int> pair : node->routingPorts)
			{
				possibleStarts.push_back(std::make_pair(pair.first->getLat(), pair.first));
				assert(pair.first->getLat() != -1);
			}

			std::priority_queue<cand_src_with_cost> q;
			std::map<Port *, std::set<DFGNode *>> mutexPathsTmp;
			std::vector<LatPort> pathTmp;
			for (LatPort p : possibleStarts)
			{
				int cost;
				if (LeastCostPathAstar(p, dest_child_with_cost_ins.childDest, dest_child_with_cost_ins.childDP, pathTmp, cost, node, mutexPathsTmp, dest_child_with_cost_ins.child))
				{
					pathTmp.clear();
					q.push(cand_src_with_cost(p, dest_child_with_cost_ins.childDest, cost));
				}
			}

			int cost;
			std::vector<LatPort> path;
			LatPort src = dest_child_with_cost_ins.startPort;
			LatPort dest = dest_child_with_cost_ins.childDest;

			while (!q.empty())
			{
				cand_src_with_cost head = q.top();
				q.pop();
				std::map<Port *, std::set<DFGNode *>> mutexPaths;
				alreadMappedChildRouteSucc = LeastCostPathAstar(head.src, dest, dest_child_with_cost_ins.childDP, path, cost, node, mutexPaths, dest_child_with_cost_ins.child);
				if (alreadMappedChildRouteSucc)
				{
					assignPath(node, dest_child_with_cost_ins.child, path);
					mappedChildPaths[dest_child_with_cost_ins.child] = path;
					mappedChildMutexPaths[dest_child_with_cost_ins.child] = mutexPaths;
					LOG(ROUTE) << "Route success :: from=" << src.second->getFullName() << "--> to=" << dest.second->getFullName() << "|node=" << node->idx << "\n";
					break;
				}
				else
				{
					LOG(ROUTE) << "Route Failed :: from=" << src.second->getFullName() << "--> to=" << dest.second->getFullName() << "\n";
					for (LatPort p : path)
					{
						if (p.second->getMod()->getPE())
						{
							LOG(ROUTE) << p.second->getMod()->getPE()->getName() << "-->";
						}
					}
					LOG(ROUTE) << "\n";

					for (LatPort p : path)
					{
						LOG(ROUTE) << p.second->getFullName() << "\n";
					}
				}
				path.clear();
			}
			if (!alreadMappedChildRouteSucc)
			{
				*failedNode = dest_child_with_cost_ins.child;
				break;
			}
		}

		if (alreadMappedChildRouteSucc)
		{
			for (std::pair<Port *, int> pair : node->routingPorts)
			{
				Port *p = pair.first;
				int destIdx = pair.second;
				LOG(ROUTE) << "to:" << destIdx << "," << p->getFullName() << "\n";
			}
		}

		if (!alreadMappedChildRouteSucc)
		{
			node->clear(this->dfg);
			continue; //try the next dest
		}
		else
		{
			LOG(ROUTE) << "Already Mapped child Routes....\n";
			for (std::pair<DFGNode *, std::vector<LatPort>> pair : mappedChildPaths)
			{
				DFGNode *child = pair.first;
				for (LatPort lp : pair.second)
				{
					Port *p = lp.second;
					LOG(ROUTE) << "to:" << child->idx << " :: ";
					LOG(ROUTE) << p->getFullName();
					if (mappedChildMutexPaths[child].find(p) != mappedChildMutexPaths[child].end())
					{
						LOG(ROUTE) << "|mutex(";
						for (DFGNode *mutexnode : mappedChildMutexPaths[child][p])
						{
							LOG(ROUTE) << mutexnode->idx << ",";
						}
						LOG(ROUTE) << ")";
					}
					LOG(ROUTE) << "\n";
				}
				LOG(ROUTE) << "\n";
			}
			LOG(ROUTE) << "\n";
		}

		bool parentRoutSucc = true;
		addedRoutingParentPorts = 0;
		std::map<DFGNode *, std::map<Port *, std::set<DFGNode *>>> mappedParentMutexPaths;
		while (!currDest.parentStartLocs.empty())
		{
			parent_cand_src_with_cost pcswc = currDest.parentStartLocs.top();
			currDest.parentStartLocs.pop();
			DFGNode *parent = pcswc.parent;
			std::priority_queue<cand_src_with_cost> &q = pcswc.cswc;

			bool succ = false;
			while (!q.empty())
			{
				cand_src_with_cost cand_src_with_cost_ins = q.top();
				q.pop();
				LatPort src = cand_src_with_cost_ins.src;
				LatPort dest = cand_src_with_cost_ins.dest;
				std::vector<LatPort> path;
				std::map<Port *, std::set<DFGNode *>> mutexPath;
				int cost;
				succ = LeastCostPathAstar(src, dest, currDest.dest, path, cost, parent, mutexPath, node);
				if (succ)
				{

					//					bool routedParent=true;
					//					if(parent->routingPorts.size()==0){ //unrouted parent
					//						routedParent=false;
					//					}
					assignPath(parent, node, path);
					mappedParentMutexPaths[parent] = mutexPath;
					addedRoutingParentPorts += path.size();
					//					if(routedParent){
					addedRoutingParentPorts -= 1;
					//					}
					//					for(Port* p : path){
					//						LOG(ROUTE) << p->getFullName() << ",\n";
					//					}
					//					LOG(ROUTE) << "\n";
					break;
				}
				else
				{
					addedRoutingParentPorts = 0;
					node->clear(this->dfg);
					LOG(ROUTE) << "Route Failed :: from=" << src.second->getFullName() << "--> to=" << dest.second->getFullName() << "\n";
				}
				path.clear();
			}
			if (!succ)
			{
				*failedNode = parent;
				node->clear(this->dfg);
				addedRoutingParentPorts = 0;
				parentRoutSucc = false; // at least one parent failed to route, try a new dest
				break;
			}
		}

		if (parentRoutSucc)
		{ //all parents routed succesfull + all mapped childs are connected
			routeSucc = true;
			LOG(ROUTE) << "node=" << node->idx << ",op=" << node->op << " is mapped to " << currDest.dest->getPE()->getName() << ",lat=" << currDest.destLat << "\n";
			LOG(ROUTE) << "routing info ::\n";
			for (DFGNode *parent : node->parents)
			{
				LOG(ROUTE) << "parent routing port size = " << parent->routingPorts.size() << "\n";
				int prev_lat = -1;
				for (std::pair<Port *, int> pair : parent->routingPorts)
				{
					Port *p = pair.first;
					//					if(node.routingPortDestMap[p]==&node){
					LOG(ROUTE) << "fr:" << parent->idx << " :: ";
					LOG(ROUTE) << ",dest=" << pair.second << " :: ";
					LOG(ROUTE) << p->getFullName();
					LOG(ROUTE) << ",lat=" << p->getLat();

					if (mappedParentMutexPaths[parent].find(p) != mappedParentMutexPaths[parent].end())
					{
						LOG(ROUTE) << "|mutex(";
						for (DFGNode *mutexnode : mappedParentMutexPaths[parent][p])
						{
							LOG(ROUTE) << mutexnode->idx << ",";
						}
						LOG(ROUTE) << ")";
					}
					LOG(ROUTE) << "\n";
					//					}
					if (prev_lat != -1)
					{
						//							assert(p->getLat() - prev_lat <= 1);
					}
					prev_lat = p->getLat();
				}
			}
			LOG(ROUTE) << "routing info done.\n";
			currDest.dest->assignNode(node, currDest.destLat, this->dfg);
			mappingLog4 << node->idx << "," << currDest.dest->getPE()->X << ","<< currDest.dest->getPE()->Y << "," << currDest.destLat << "\n";
			LOG(ROUTE) << "mappingLog4=" << node->idx << "," << currDest.dest->getPE()->X << ","<< currDest.dest->getPE()->Y << "," << currDest.destLat << "\n";
			node->rootDP = currDest.dest;
			break;
		}
		node->clear(this->dfg);
	}

	if (routeSucc)
	{
		LOG(ROUTE) << "Route success...\n";

		int parentRoutingPortCountEnd = 0;
		//		int mappedParentCount=0;
		for (DFGNode *parent : node->parents)
		{
			if (parent->rootDP != NULL)
			{
				//				mappedParentCount++;
				parentRoutingPortCountEnd += parent->routingPorts.size();
			}
		}
		parentRoutingPortCountEnd = std::max(0, parentRoutingPortCountEnd - routedParents);
		if (parentRoutingPortCountEnd != parentRoutingPortCount + addedRoutingParentPorts)
		{
			LOG(ROUTE) << "parentRoutingPortCountEnd=" << parentRoutingPortCountEnd << "\n";
			LOG(ROUTE) << "addedRoutingParentPorts=" << addedRoutingParentPorts << "\n";
			LOG(ROUTE) << "parentRoutingPortCount=" << parentRoutingPortCount << "\n";
		}

		//		assert(parentRoutingPortCountEnd==parentRoutingPortCount+addedRoutingParentPorts);
		return true;
	}
	else
	{
		currDest.dest->assignNode(node, currDest.destLat, this->dfg);
		node->rootDP = currDest.dest;
		node->clear(this->dfg);
		LOG(ROUTE) << "Route failed...\n";

		int parentRoutingPortCountEnd = 0;
		//		int mappedParentCount=0;
		for (DFGNode *parent : node->parents)
		{
			if (parent->rootDP != NULL)
			{
				//				mappedParentCount++;
				parentRoutingPortCountEnd += parent->routingPorts.size();
			}
		}
		parentRoutingPortCountEnd = std::max(0, parentRoutingPortCountEnd - routedParents);
		if (parentRoutingPortCountEnd != parentRoutingPortCount + addedRoutingParentPorts)
		{
			LOG(ROUTE) << "parentRoutingPortCountEnd=" << parentRoutingPortCountEnd << "\n";
			LOG(ROUTE) << "addedRoutingParentPorts=" << addedRoutingParentPorts << "\n";
			LOG(ROUTE) << "parentRoutingPortCount=" << parentRoutingPortCount << "\n";
		}
		//		assert(parentRoutingPortCountEnd==parentRoutingPortCount);
		assert(*failedNode != NULL);
		return false;
	}
}

int CGRAXMLCompile::PathFinderMapper::calculateCost(LatPort src,
													LatPort next_to_src, LatPort dest)
{

	std::string srcName = src.second->getName();
	//	LOG(ROUTE) << src->getName() << ",";

	std::string next_to_srcName = next_to_src.second->getName();
	//	LOG(ROUTE) << next_to_srcName << "\n";

	assert(src.second);
	assert(next_to_src.second);
	assert(dest.second);

	PE *srcPE = src.second->findParentPE();
	assert(srcPE);
	PE *nextPE = next_to_src.second->findParentPE();
	assert(nextPE);

	// int distance = abs(nextPE->Y - srcPE->Y) + abs(nextPE->X - srcPE->X) + regDiscourageFactor * ((nextPE->T - srcPE->T + cgra->get_t_max()) % cgra->get_t_max());
	int distance = regDiscourageFactor * ((nextPE->T - srcPE->T + cgra->get_t_max()) % cgra->get_t_max());

	distance = distance * PETransitionCostFactor + next_to_src.second->getCongCost() + PortTransitionCost;
	// CALCCOST: a non-positive heuristic cost is possible in inject mode
	if (distance <= 0)
	{
		std::cout << "CALCCOST: distance=" << distance << " at " << __LINE__ << "\n";
		distance = 1;
	}

	if (srcPE != nextPE)
	{
		int freePorts = 0;

		for (Port *p : nextPE->outputPorts)
		{
			Module *parent = nextPE->getParent();
			if (parent->getNextPorts(std::make_pair(next_to_src.first, p), this).empty())
				continue;
			if (p->getNode() == NULL)
			{
				freePorts++;
			}
		}

		//		for(Port &p : nextPE->inputPorts){
		//			Module* parent = nextPE->getParent();
		//			if(parent->getFromPorts(&p,this).empty()) continue;
		//			if(p.getNode()==NULL){
		//				freePorts++;
		//			}
		//		}

		//		distance = distance + (nextPE->outputPorts.size() + nextPE->inputPorts.size() - freePorts)*UOPCostFactor;
		//		distance = distance + (nextPE->outputPorts.size() - freePorts)*UOPCostFactor;
		//		distance = distance + (1 + nextPE->outputPorts.size() - freePorts)*UOPCostFactor;
		distance = distance + (nextPE->outputPorts.size() * 2 - (freePorts)) * UOPCostFactor;

		if (nextPE->outputPorts.size() * 2 < freePorts)
		{
			LOG(ROUTE) << "outportsize = " << nextPE->outputPorts.size() << "\n";
			LOG(ROUTE) << "freePorts = " << freePorts << "\n";
		}
	}

	//	int unmappedMemNodeCount=0;
	//	for(DFGNode* node : this->sortedNodeList){
	//		if(node->isMemOp()){
	//			if(node->rootDP==NULL){
	//				unmappedMemNodeCount++;
	//			}
	//		}
	//	}
	//	dfg->unmappedMemOps = unmappedMemNodeCount;
	// CALCCOST: a non-positive heuristic cost is possible in inject mode
	if (distance <= 0)
	{
		std::cout << "CALCCOST: distance=" << distance << " at " << __LINE__ << "\n";
		distance = 1;
	}

	if ((next_to_src.second->getName().compare("P") == 0) || (next_to_src.second->getName().compare("I1") == 0) || (next_to_src.second->getName().compare("I2") == 0))
	{

		FU *fu = next_to_src.second->getMod()->getFU();
		if ((fu->supportedOPs.find("LOAD") != fu->supportedOPs.end()) && (dest == next_to_src))
		{
			int freeMemNodes = cgra->freeMemNodes;
			freeMemNodes = freeMemNodes>0? freeMemNodes:1;
			double memrescost_dbl = (double)this->dfg->unmappedMemOps / (double)freeMemNodes;
			memrescost_dbl = memrescost_dbl * (double)MEMResourceCost;
			
			distance = distance + (int)memrescost_dbl;
			if (this->dfg->unmappedMemOps == cgra->freeMemNodes)
			{
				distance = distance + MRC * 10;
				
			}

		}
	}

	// CALCCOST: a non-positive heuristic cost is possible in inject mode
	if (distance <= 0)
	{
		std::cout << "CALCCOST: distance=" << distance << " at " << __LINE__ << "\n";
		distance = 1;
	}
	return distance;
}

bool CGRAXMLCompile::PathFinderMapper::Map(CGRA *cgra, DFG *dfg)
{
	std::stack<DFGNode *> mappedNodes;
	std::stack<DFGNode *> unmappedNodes;
	std::map<DFGNode *, std::priority_queue<dest_with_cost>> estimatedRouteInfo;

	int backTrackCredits = this->backTrackLimit;

	//Disable mutex paths to test pathfinder
	this->enableMutexPaths = true;

	this->cgra = cgra;
	this->dfg = dfg;

	// INJECT: mode 6 replays a complete external solution instead of searching
	if (pinsMode == 6)
		return MapInjected(cgra, dfg);


	Check_DFG_CGRA_Compatibility();

	if(cgra->is_spm_modelled){
		UpdateVariableBaseAddr();
	}
	//Testing 1 2 3
	//getLongestDFGPath(dfg->findNode(1093),dfg->findNode(82));

	//	SortSCCDFG();
	//	SortTopoGraphicalDFG();
	sortBackEdgePriorityASAP();
	//	sortBackEdgePriorityALAP();

	std::string mappingLogFileName = fNameLog1 + cgra->getCGRAName() + "_MTP=" + std::to_string(enableMutexPaths);  // + ".mapping.csv";
	std::string mappingLog2FileName = fNameLog1 + cgra->getCGRAName() + "_MTP=" + std::to_string(enableMutexPaths); // + ".routeInfo.log";
	
	

	bool mapSuccess = false;

	std::string congestionInfoFileName = mappingLogFileName + ".congestion.info";
	LOG(MAPPING) << "Opening congestion file : " << congestionInfoFileName << "!\n";
	congestionInfoFile.open(congestionInfoFileName.c_str());
	assert(congestionInfoFile.is_open());

	for (int i = 0; i < this->maxIter; ++i)
	{

		std::string mappingLogFileName_withIter = mappingLogFileName + "_Iter=" + std::to_string(i) + ".mapping.csv";
		std::string mappingLog2FileName_withIter = mappingLog2FileName + "_Iter=" + std::to_string(i) + ".routeInfo.log";
		std::string mappingLog4FileName_withIter = mappingLogFileName + "_II=" + std::to_string(cgra->get_t_max())+ "_Iter=" + std::to_string(i) + ".mappingwithlatency.txt";

		mappingLog.open(mappingLogFileName_withIter.c_str());
		mappingLog2.open(mappingLog2FileName_withIter.c_str());
		mappingLog4.open(mappingLog4FileName_withIter.c_str());

		LOG(MAPPING) << "Opening mapping csv file : " << mappingLogFileName_withIter << "\n";
		LOG(MAPPING) << "Opening routeInfo log file : " << mappingLog2FileName_withIter << "\n";

		assert(mappingLog.is_open());
		assert(mappingLog2.is_open());
		assert(mappingLog4.is_open());

		while (!mappedNodes.empty())
		{
			mappedNodes.pop();
		}
		while (!unmappedNodes.empty())
		{
			unmappedNodes.pop();
		}

		for (DFGNode *node : sortedNodeList)
		{
			unmappedNodes.push(node);
		}

		std::cout << "Current target II = " << cgra->get_t_max() <<", Iteration = " << i << "\n";

		while (!unmappedNodes.empty())
		{

			DFGNode *node = unmappedNodes.top();
			unmappedNodes.pop();

			std::stringstream MapHeader;
			MapHeader << "current node = " << node->idx;
			MapHeader << ",op = " << node->op;
			MapHeader << ",unmapped nodes = " << unmappedNodes.size();
			MapHeader << ",mapped nodes = " << mappedNodes.size();
			MapHeader << ",freeMemNodes = " << cgra->freeMemNodes;
			MapHeader << ",unmappedMemNodes = " << dfg->unmappedMemOps;
			MapHeader << ",II = " << cgra->get_t_max();
			MapHeader << ",btCredits = " << backTrackCredits;

			// MapHeader << ",PEType = " << this->cgra->peType;
			// MapHeader << ",XDim = " << this->cgra->get_x_max();
			// MapHeader << ",YDim = " << this->cgra->get_y_max();
			// MapHeader << ",DPs = " << this->cgra->numberofDPs;

			MapHeader << ",CGRA=" << this->cgra->getCGRAName();
			MapHeader << ",MaxHops=" << this->cgra->max_hops;

			MapHeader << ",BB = " << node->BB;
			MapHeader << ",mutexPathEn = " << this->enableMutexPaths;
			MapHeader << ",Iter = " << i;
			MapHeader << "\n";

			LOG(MAPPING) << MapHeader.str();
			mappingLog << MapHeader.str();

			bool isEstRouteSucc = false;

			//fill the routing information
			if (estimatedRouteInfo.find(node) == estimatedRouteInfo.end())
			{
				//the routes are not estimated.
				std::priority_queue<dest_with_cost> estimatedRoutes;
				DFGNode *failedNode;
				isEstRouteSucc = estimateRouting(node, estimatedRoutes, &failedNode);
				// PINHOOK: honour an externally supplied placement
				if (isEstRouteSucc && !applyPins(node, estimatedRoutes))
				{
					failedNode = NULL;
					isEstRouteSucc = false;
				}

				if (!isEstRouteSucc)
				{
					printMappingLog();
					printMappingLog2();
					if (enableBackTracking)
					{
						if (backTrackCredits == 0 || failedNode == NULL)
						{
							std::cout << "route estimation failed...\n";
							std::cout << "Map Failed!.\n";
							mappingLog << "route estimation failed...\n";
							mappingLog << "Map Failed!.\n";

							mappingLog.close();
							mappingLog2.close();
							mappingLog4.close();
							return false;
						}
						backTrackCredits--;

						//					DFGNode* prevNode = mappedNodes.top();
						//					mappedNodes.pop();
						//					unmappedNodes.push(node);
						//					unmappedNodes.push(prevNode);
						//					prevNode->clear(this->dfg);
						//					std::cout << "route estimation failed...\n";
						//					mappingLog << "route estimation failed...\n";
						//					continue;

						DFGNode *prevNode = mappedNodes.top();
						mappedNodes.pop();
						unmappedNodes.push(node);
						unmappedNodes.push(prevNode);

						prevNode->clear(this->dfg);
						estimatedRouteInfo.erase(node);

						//										assert(failedNode!=NULL);
						//										unmappedNodes.push(node);
						//										removeFailedNode(mappedNodes,unmappedNodes,failedNode);
						//										failedNode->blacklistDest.insert(failedNode->rootDP);
						//										(failedNode)->clear(this->dfg);
						//										estimatedRouteInfo.erase(node);
						//										estimatedRouteInfo.erase(failedNode);

						continue;
					}
					else
					{
						while (!mappedNodes.empty())
						{
							DFGNode *prevNode = mappedNodes.top();
							mappedNodes.pop();
							prevNode->clear(this->dfg);
						}
						std::cout << "Map Failed!.\n";
						mappingLog << "Map Failed!.\n";
						mappingLog.close();
						mappingLog2.close();
						mappingLog4.close();
						return false;
					}
				}
							if (!this->restrictDestinations(node, estimatedRoutes))
				{
					std::cout << "Pins rejected node " << node->idx << " :: " << this->lastRestrictError << "\n";
					mappingLog << "Pins rejected node " << node->idx << " :: " << this->lastRestrictError << "\n";
					mappingLog.close();
					mappingLog2.close();
					mappingLog4.close();
					return false;
				}
				estimatedRouteInfo[node] = estimatedRoutes;
			}

			bool isRouteSucc = false;
			DFGNode *failedNode = NULL;

			LOG(MAPPING) << "estimatedRouteInfo[node].size = " << estimatedRouteInfo[node].size() << "\n";
			mappingLog << "estimatedRouteInfo[node].size = " << estimatedRouteInfo[node].size() << "\n";
			if (!estimatedRouteInfo[node].empty())
			{
				isRouteSucc = Route(node, estimatedRouteInfo[node], &failedNode);
				if (!isRouteSucc)
					std::cout << "Route Failed!\n";
			}
			else
			{
				if (mappedNodes.empty())
				{
					mappingLog << "Map Failed!.\n";
					std::cout << "Map Failed!.\n";
					mappingLog.close();
					mappingLog2.close();
					mappingLog4.close();
					return false;
				}
			}

			if (!isRouteSucc)
			{
				this->printMappingLog();
				this->printMappingLog2();
				if (mappedNodes.empty())
				{
					mappingLog << "Map Failed!.\n";
					std::cout << "Map Failed!.\n";
					mappingLog.close();
					mappingLog2.close();
					mappingLog4.close();
					return false;
				}

				if (enableBackTracking)
				{
					if (backTrackCredits == 0)
					{
						mappingLog << "Map Failed!.\n";
						std::cout << "Map Failed!.\n";
						mappingLog.close();
						mappingLog2.close();
						mappingLog4.close();
						return false;
					}
					//					assert(failedNode!=NULL);
					backTrackCredits--;

					DFGNode *prevNode = mappedNodes.top();
					mappedNodes.pop();
					unmappedNodes.push(node);
					unmappedNodes.push(prevNode);

					prevNode->clear(this->dfg);
					estimatedRouteInfo.erase(node);

					//					unmappedNodes.push(node);
					//					removeFailedNode(mappedNodes,unmappedNodes,failedNode);
					//					failedNode->blacklistDest.insert(failedNode->rootDP);
					//					(failedNode)->clear(this->dfg);
					//					estimatedRouteInfo.erase(node);
					//					estimatedRouteInfo.erase(failedNode);
					continue;
				}
				else
				{
					while (!mappedNodes.empty())
					{
						DFGNode *prevNode = mappedNodes.top();
						mappedNodes.pop();
						prevNode->clear(this->dfg);
					}
					mappingLog << "Map Failed!.\n";
					std::cout << "Map Failed!.\n";
					mappingLog.close();
					mappingLog2.close();
					mappingLog4.close();
					return false;
				}
			}

			//		this->printMappingLog();
			//		this->printMappingLog2();
			backTrackCredits = std::min(this->backTrackLimit, backTrackCredits + 1);
			mappedNodes.push(node);
		}
		mapSuccess = updateCongestionCosts(i);
		if (mapSuccess)
		{
			break;
		}
		clearCurrMapping();
		estimatedRouteInfo.clear();
		mappingLog.close();
		mappingLog2.close();
		mappingLog4.close();
	}

	//	congestionInfoFile.close();

	if (mapSuccess)
	{
		mappingLog << "Map Success!.\n";
		mappingLog2 << "Map Success!.\n";
		this->printMappingLog();
		this->printMappingLog2();

		// by Yujie
		// cgra->PrintMappedJSON(fNameLog1 + cgra->getCGRAName() + "mapping.json");
		cgra->PrintMappingForPillars(fNameLog1 + cgra->getCGRAName() + "mapping_i.txt", fNameLog1 + cgra->getCGRAName() + "mapping_r.txt");

		//std::cout << "Map Success!.\n";
		mappingLog.close();
		mappingLog2.close();

		LOG(MAPPING) << "Checking conflict compatibility!\n";
		checkConflictedPortCompatibility();

		if (this->cgra->peType == "STDNOC_4REGF_1P")
		{
			checkRegALUConflicts();
		}
		return true;
	}
	else
	{
		while (!mappedNodes.empty())
		{
			DFGNode *prevNode = mappedNodes.top();
			mappedNodes.pop();
			prevNode->clear(this->dfg);
		}
		mappingLog << "Map Failed!.\n";
		std::cout << "Map Failed!.\n";
		mappingLog.close();
		mappingLog2.close();
		return false;
	}
}

// ===== INJECT: replay an external placement + routing solution ==========
// The external solver (tools/ilp/cegra.py) produces, for every DFG node, a concrete
// (x, y, t) and, for every DFG edge, a PE sequence.  estimateRouting()/Route() are a
// greedy one-node-at-a-time heuristic: they speculatively require every parent edge
// *and* every already-mapped child edge to be routable for a candidate before they
// will even consider it, and they never backtrack.  That is why they reject placements
// which a global model proves routable.  Mode 6 sidesteps the search completely.
bool CGRAXMLCompile::PathFinderMapper::MapInjected(CGRA *cgra, DFG *dfg)
{
	std::string logBase = fNameLog1 + cgra->getCGRAName() + "_MTP=" + std::to_string(enableMutexPaths);
	std::string mapLogName = logBase + "_Iter=0.mapping.csv";
	std::string mapLatName = logBase + "_II=" + std::to_string(cgra->get_t_max()) + "_Iter=0.mappingwithlatency.txt";
	std::ofstream injLog(mapLogName.c_str());
	std::ofstream injLat(mapLatName.c_str());

	const int ii = cgra->get_t_max();
	int edgesRouted = 0;

	// helper: the single DataPath inside a PE
	auto firstDP = [](PE *pe) -> DataPath * {
		if (pe == NULL)
			return NULL;
		for (Module *sm : pe->subModules)
		{
			if (FU *fu = dynamic_cast<FU *>(sm))
			{
				for (Module *sm2 : fu->subModules)
				{
					if (DataPath *d = dynamic_cast<DataPath *>(sm2))
						return d;
				}
			}
		}
		return NULL;
	};

	// Mutex-path exclusion has to persist across edges, exactly as it does inside
	// Route(): a fresh map per edge lets two values share a port in the same cycle,
	// which corrupts the bitstream while keeping the value count right.
	std::map<Port *, std::set<DFGNode *> > mutexPaths;

	// BUILDPATH: deterministic replay of an ILP (PE, phase) sequence.
	auto endsWith = [&](const std::string &nm, const std::string &suffix) -> bool {
		return nm.size() >= suffix.size() &&
		       nm.compare(nm.size() - suffix.size(), suffix.size(), suffix) == 0;
	};

	// Shortest chain of same-cycle, same-module moves from `from` to any port
	// whose name ends with `suffix`. Bounded: a PE has ~25 ports.
	auto intraPE = [&](LatPort from, const std::string &suffix, std::vector<LatPort> &out) -> bool {
		out.clear();
		std::map<Port *, Port *> prev;
		std::vector<LatPort> frontier;
		frontier.push_back(from);
		std::set<Port *> seen;
		seen.insert(from.second);
		for (int depth = 0; depth < 6 && !frontier.empty(); ++depth)
		{
			std::vector<LatPort> next;
			for (LatPort p : frontier)
			{
				std::vector<LatPort> cands = p.second->getMod()->getNextPorts(p, this);
				for (LatPort c : cands)
				{
					if (c.first != from.first) // same cycle only
						continue;
					if (c.second->findParentPE() != from.second->findParentPE()) // stay in the PE
						continue;
					if (seen.count(c.second))
						continue;
					seen.insert(c.second);
					prev[c.second] = p.second;
					if (endsWith(c.second->getName(), suffix))
					{
						std::vector<Port *> rev;
						Port *cur = c.second;
						while (cur != from.second)
						{
							rev.push_back(cur);
							cur = prev[cur];
						}
						for (std::vector<Port *>::reverse_iterator it = rev.rbegin();
						     it != rev.rend(); ++it)
							out.push_back(std::make_pair(from.first, *it));
						return true;
					}
					next.push_back(c);
				}
			}
			frontier = next;
		}
		return false;
	};

	auto dirOut = [&](int dx, int dy) -> std::string {
		if (dx > 0) return "EAST_O";
		if (dx < 0) return "WEST_O";
		if (dy > 0) return "SOUTH_O";
		return "NORTH_O";
	};
	auto dirIn = [&](int dx, int dy) -> std::string {
		if (dx > 0) return "WEST_I";
		if (dx < 0) return "EAST_I";
		if (dy > 0) return "NORTH_I";
		return "SOUTH_I";
	};
	auto dirReg = [&](int dx, int dy) -> std::string {
		if (dx > 0) return "WR_RO"; // entered from the east, parks in the west reg
		if (dx < 0) return "ER_RO";
		if (dy > 0) return "NR_RO";
		return "SR_RO";
	};

	auto buildPath = [&](const EdgePath *ep, const std::string &optype, LatPort start,
	                     LatPort end, std::vector<LatPort> &out) -> bool {
		out.clear();
		if (ep == NULL || ep->steps.empty())
			return false;
		// A single step means the value never leaves the PE and never waits:
		// the mapper itself records only the consumer operand port for such an
		// edge (see the one-port blocks in routeInfo.log), so mirror that
		// instead of looking for a path that does not exist.
		if (ep->steps.size() == 1)
		{
			out.push_back(end);
			if (end.second->getName() == optype) // `end` already is the operand port
				return true;
			std::vector<LatPort> cands = end.second->getMod()->getNextPorts(end, this);
			for (LatPort c : cands)
			{
				if (c.first != end.first)
					continue;
				if (c.second->getName() == optype)
				{
					out.push_back(c);
					return true;
				}
			}
			if (getenv("ROUTEPATH_DEBUG"))
			{
				std::cout << "BUILDPATH: single-step end=" << end.second->getFullName()
				          << " optype=" << optype << " cands:";
				std::vector<LatPort> cc = end.second->getMod()->getNextPorts(end, this);
				for (LatPort c : cc)
					std::cout << " " << c.second->getName() << "@" << c.first;
				std::cout << "\n";
			}
			return false;
		}
		std::vector<LatPort> seg;
		LatPort cur = start;
		out.push_back(cur);
		if (!intraPE(cur, "DP0_T", seg)) // leave the producer FU
		{
			if (getenv("ROUTEPATH_DEBUG")) std::cout << "BUILDPATH: stage=leaveFU " << cur.second->getFullName() << "\n";
			return false;
		}
		out.insert(out.end(), seg.begin(), seg.end());
		cur = out.back();

		const int iim = cgra->get_t_max();
		// The plan's first step is the producer's OUTPUT phase, which is one
		// operator latency after the PE's own phase.  If they disagree, replaying
		// this chain would place the value at the wrong cycles.
		if (out.front().first % iim != ep->steps[0].second)
			return false;
		// Which register the value parks in: TREG while it is still at a FU
		// output, otherwise the direction register of the side it entered the
		// current PE from. Crossing a PE resets it, because "entered from" is
		// a property of the PE we are in.
		std::string lastReg;
		int entryDx = 0, entryDy = 0;
		for (size_t k = 1; k < ep->steps.size(); ++k)
		{
			const std::pair<int, int> &prevPE = ep->steps[k - 1].first;
			const std::pair<int, int> &thisPE = ep->steps[k].first;
			int dPhase = (ep->steps[k].second - ep->steps[k - 1].second + iim) % iim;

			if (prevPE != thisPE)
			{
				int dx = thisPE.first - prevPE.first;
				int dy = thisPE.second - prevPE.second;
				if (!intraPE(cur, dirOut(dx, dy), seg)) // walk to the facing output
				{
					if (getenv("ROUTEPATH_DEBUG")) std::cout << "BUILDPATH: stage=toOut " << cur.second->getFullName() << " want " << dirOut(dx, dy) << "\n";
					return false;
				}
				out.insert(out.end(), seg.begin(), seg.end());
				cur = out.back();
				// step across the wire into the neighbour
				LatPort nxt;
				bool crossed = false;
				std::vector<LatPort> cands = cur.second->getMod()->getNextPorts(cur, this);
				for (LatPort c : cands)
				{
					if (c.first != cur.first)
						continue;
					if (!endsWith(c.second->getName(), dirIn(dx, dy)))
						continue;
					nxt = c;
					crossed = true;
					break;
				}
				if (!crossed)
				{
					if (getenv("ROUTEPATH_DEBUG")) std::cout << "BUILDPATH: stage=cross " << cur.second->getFullName() << " want " << dirIn(dx, dy) << "\n";
					return false;
				}
				cur = nxt;
				out.push_back(cur);
				lastReg.clear(); // a new PE: the entry side decides the register
				entryDx = dx;
				entryDy = dy;
			}
			// burn dPhase cycles in a register, if any
			for (int extra = 0; extra < dPhase; ++extra)
			{
				if (endsWith(cur.second->getName(), "DP0_T"))
					lastReg = "TREG";
				else if (lastReg.empty())
					lastReg = dirReg(entryDx, entryDy).substr(0, 2);
				std::string reg = lastReg + "_RO";
				if (!intraPE(cur, reg, seg))
				{
					if (getenv("ROUTEPATH_DEBUG")) std::cout << "BUILDPATH: stage=toReg " << cur.second->getFullName() << " want " << reg << "\n";
					return false;
				}
				out.insert(out.end(), seg.begin(), seg.end());
				cur = out.back();
				// the read-in side is one cycle later
				LatPort rin;
				bool got = false;
				std::vector<LatPort> cands = cur.second->getMod()->getNextPorts(cur, this);
				for (LatPort c : cands)
				{
					if (c.first != cur.first + 1)
						continue;
					std::string nm = c.second->getName();
					if (endsWith(nm, "_RI"))
					{
						rin = c;
						got = true;
						break;
					}
				}
				if (!got)
				{
					if (getenv("ROUTEPATH_DEBUG")) std::cout << "BUILDPATH: stage=regIn " << cur.second->getFullName() << "\n";
					return false;
				}
				cur = rin;
				out.push_back(cur);
			}
		}
		// arrive at the consumer operand port
		if (!intraPE(cur, "DP0_" + optype, seg))
		{
			if (getenv("ROUTEPATH_DEBUG")) std::cout << "BUILDPATH: stage=toDPin " << cur.second->getFullName() << " want DP0_" << optype << "\n";
			return false;
		}
		out.insert(out.end(), seg.begin(), seg.end());
		cur = out.back();
		LatPort fin;
		bool got = false;
		std::vector<LatPort> cands = cur.second->getMod()->getNextPorts(cur, this);
		for (LatPort c : cands)
		{
			if (c.first != cur.first)
				continue;
			if (c.second->getName() == optype)
			{
				fin = c;
				got = true;
				break;
			}
		}
		if (!got)
			return false;
		out.push_back(fin);
		return true;
	};

	// A route is only usable if every port on it is free (or already carries
	// this same producer, which is a legal broadcast).  Without this check a
	// conflicting route silently overwrites another value, and the bitstream
	// still comes out -- with wrong data.
	// CYCLE_AWARE: a port is only busy if another producer already uses it in
	// the *same* cycle.  Port::getNode() returns the latest writer regardless
	// of cycle, so the old version rejected legal modulo-scheduled reuse.
	auto pathIsFree = [&](const std::vector<LatPort> &p, DFGNode *prod) -> bool {
		for (LatPort q : p)
		{
			const std::vector<std::tuple<DFGNode *, int, int> > &occ = q.second->getMappedNodes();
			for (size_t oi = 0; oi < occ.size(); ++oi)
			{
				DFGNode *on = std::get<0>(occ[oi]);
				int olat = std::get<2>(occ[oi]);
				if (on != NULL && on != prod && olat == q.first)
				{
					if (getenv("ROUTEPATH_DEBUG"))
						std::cout << "BUILDPATH: port busy " << q.second->getFullName()
						          << " at lat " << q.first << " by node " << on->idx << std::endl;
					return false;
				}
			}
		}
		return true;
	};


	// BUILDPATH2: replay the ILP (PE, phase) plan but let the search pick the
	// physical ports.  State = (port, absolute cycle, step).  A transition either
	// stays on the step (intra-PE, same cycle), advances one cycle in a register
	// (same PE), or crosses a wire (neighbour PE, same cycle).  Every visited
	// port must be free or already carry this same producer (a legal broadcast).
	//
	// The cycle has to live in the state: a Port remembers the latency of the
	// last value that used it, so getLat() is meaningless for an unused port.
	// The plan's absolute cycles are anchored on the CONSUMER (end.first is
	// derived from the consumer's real phase), then walked backwards; a plan
	// whose first step does not land on the producer's output phase is rejected.
	auto planCycles = [&](const EdgePath *ep, int nsteps, LatPort start, LatPort end,
	                      std::vector<int> &absLat) -> bool {
		const int iim = cgra->get_t_max();
		std::vector<int> adv(nsteps, 0);
		for (int k = 1; k < nsteps; ++k)
		{
			int a = (ep->steps[k].second - ep->steps[k - 1].second + iim) % iim;
			if (a > 1)
				return false;
			adv[k] = a;
		}
		for (int bump = 0; bump <= 1; ++bump)
		{
			int last = end.first + bump * iim;
			absLat.assign(nsteps, last);
			for (int k = nsteps - 1; k > 0; --k)
				absLat[k - 1] = absLat[k] - adv[k];
			if (getenv("ROUTEPATH_DEBUG"))
				std::cout << "PLANDBG nsteps=" << nsteps << " start=" << start.first
				          << " end=" << end.first << " bump=" << bump
				          << " absLat0=" << absLat[0] << " want_phase=" << ep->steps[0].second
				          << " last=" << absLat[nsteps - 1] << "\n";
			if (absLat[0] < start.first)
				continue;
			if (absLat[0] % iim != ep->steps[0].second)
				continue;
			return true;
		}
		return false;
	};

	auto searchPath = [&](const EdgePath *ep, const std::string &optype,
	                      LatPort start, LatPort end, DFGNode *prod,
	                      std::vector<LatPort> &out) -> bool {
		out.clear();
		const int nsteps = (int)ep->steps.size();
		if (nsteps == 0)
			return false;
		std::vector<int> absLat;
		if (!planCycles(ep, nsteps, start, end, absLat))
		{
			if (getenv("ROUTEPATH_DEBUG"))
				std::cout << "SEARCHDBG: no plan cycles for " << prod->idx << "\n";
			return false;
		}

		typedef std::pair<LatPort, int> State;
		std::map<State, State> prev;
		std::set<State> seen;
		std::vector<State> frontier;
		LatPort s0 = std::make_pair(absLat[0], start.second);
		frontier.push_back(State(s0, 0));
		seen.insert(State(s0, 0));
		LatPort goal = std::make_pair(absLat[nsteps - 1], end.second);
		bool found = false;
		for (int iter = 0; iter < 64 && !frontier.empty() && !found; ++iter)
		{
			std::vector<State> next;
			for (size_t fi = 0; fi < frontier.size() && !found; ++fi)
			{
				State st = frontier[fi];
				if (st.first.second == goal.second && st.second == nsteps - 1)
				{
					found = true;
					break;
				}
				LatPort cur = st.first;
				int k = st.second;
				std::vector<LatPort> cands = cur.second->getMod()->getNextPorts(cur, this);
				for (size_t ci = 0; ci < cands.size(); ++ci)
				{
					LatPort nx = cands[ci];
					DFGNode *occ = nx.second->getNode();
					if (occ != NULL && occ != prod)
						continue;
					bool samePE = (nx.second->findParentPE() == cur.second->findParentPE());
					int nk = -1;
					if (samePE && nx.first == cur.first)
						nk = k;
					else if (samePE && nx.first == cur.first + 1 &&
					         k + 1 < nsteps && absLat[k + 1] == absLat[k] + 1)
						nk = k + 1;
					else if (!samePE && nx.first == cur.first &&
					         k + 1 < nsteps && absLat[k + 1] == absLat[k])
						nk = k + 1;
					else
						continue;
					PE *qpe = nx.second->getPE();
					if (qpe->getPosition_X() != ep->steps[nk].first.first ||
					    qpe->getPosition_Y() != ep->steps[nk].first.second)
						continue;
					State ns(nx, nk);
					if (seen.count(ns))
						continue;
					seen.insert(ns);
					prev[ns] = st;
					next.push_back(ns);
				}
			}
			frontier.swap(next);
		}
		if (!found)
		{
			if (getenv("ROUTEPATH_DEBUG"))
				std::cout << "SEARCHDBG: no port chain, visited " << seen.size()
				          << " state(s)\n";
			return false;
		}
		std::vector<LatPort> rev;
		State cur(goal, nsteps - 1);
		while (true)
		{
			rev.push_back(cur.first);
			if (cur.first.second == s0.second && cur.second == 0)
				break;
			if (!prev.count(cur))
				return false;
			cur = prev[cur];
		}
		for (int i = (int)rev.size() - 1; i >= 0; --i)
			out.push_back(rev[i]);
		return true;
	};

	// helper: route one edge for real; returns false and names the edge on failure
	auto routeEdge = [&](DFGNode *parent, DFGNode *node) -> bool {
		if (parent->rootDP == NULL || node->rootDP == NULL)
			return true;
		if (parent->getOPtype(node) == "PS")
			return true;
		Port *startPort = parent->rootDP->getOutputDP()->getOutPort("T");
		// Target the consumer's INPUT port. Targeting its output port was tried and made
		// every kernel fail at the first LOAD edge: DP0_P/DP0_T are not connected in
		// the port graph, so A* cannot reach the output side.
		Port *destPort = node->rootDP->getInPort(parent->getOPtype(node));
		if (startPort == NULL || destPort == NULL)
		{
			std::cout << "INJECT: edge " << parent->idx << " -> " << node->idx
					  << " has no port (" << (startPort == NULL ? "src" : "dst") << ")\n";
			return false;
		}
		// A* wants an ABSOLUTE latency, not a phase: the smallest value that is
		// >= the source port latency and congruent to the pinned phase modulo II.
		// Equal is allowed -- HyCUBE routes combinationally through crossbars, so a
		// value can reach a neighbour in the same cycle it is produced.
		LatPort start = std::make_pair(startPort->getLat(), startPort);
		// A recurrence edge (childNextIter=1) carries a value from the PREVIOUS
		// iteration, so it must land one full II later than the consumer's phase.
		int destLat = node->rootDP->getLat() + parent->childNextIter[node] * ii;
		while (destLat < start.first)
			destLat += ii;
		LatPort end = std::make_pair(destLat, destPort);
		std::vector<LatPort> path;
		int cost = 0;
		// PORTPATH: replay the port chain that mrrg_router.py solved globally.
		{
			std::map<std::pair<int, int>, PortPath>::const_iterator ppIt =
				portPaths.find(std::make_pair(parent->idx, node->idx));
			if (ppIt != portPaths.end())
			{
				const std::vector<PortStep> &st = ppIt->second.steps;
				std::vector<LatPort> path;
				bool ok = true;
				// PORTPATH_V2: consume absolute cycles directly when supplied.
				// Legacy v1 keeps the old modulo-II reconstruction below.
				int lat = destLat;
				std::vector<int> lats(st.size(), 0);
				bool absoluteCycles = !st.empty() && st[0].cycle >= 0;
				if (absoluteCycles)
				{
					for (size_t k = 0; k < st.size(); k++)
						if (st[k].cycle < 0) { ok = false; break; }
					if (ok)
					{
						int shift = destLat - st[st.size() - 1].cycle;
						for (size_t k = 0; k < st.size(); k++)
						{
							lats[k] = st[k].cycle + shift;
							int phase = ((lats[k] % ii) + ii) % ii;
							if (st[k].t != phase) { ok = false; break; }
							if (k > 0)
							{
								int step = lats[k] - lats[k - 1];
								if (step < 0 || step > 1) { ok = false; break; }
							}
						}
					}
				}
				else
				{
					// Work backwards from the consumer so the last port lands exactly on
					// the cycle the consumer expects; every earlier step is one cycle
					// earlier if its phase went back, otherwise in the same cycle.
					for (int k = (int)st.size() - 1; k >= 0; k--)
					{
						if (k == (int)st.size() - 1)
						{
							if (st[k].t != (lat % ii)) { ok = false; break; }
							lats[k] = lat;
						}
						else
						{
							int delta = ((st[k + 1].t - st[k].t) % ii + ii) % ii;
							if (delta > 1) { ok = false; break; }
							lats[k] = lats[k + 1] - delta;
						}
					}
				}
				if (ok)
				{
					// The producer's value is not available before start.first; a route
					// can always be shifted forward by whole iterations.
					while (lats[0] < start.first)
					{
						for (size_t k = 0; k < lats.size(); k++) lats[k] += ii;
					}
					for (size_t k = 0; k < st.size(); k++)
					{
						PE *pe = NULL;
						for (PE *cand : cgra->getSpatialPEList(lats[k] % ii))
						{
							if (cand->getPosition_X() == st[k].x && cand->getPosition_Y() == st[k].y)
							{
								pe = cand;
								break;
							}
						}
						if (pe == NULL) { ok = false; break; }
						Port *port = resolvePort(pe, st[k].port);
						if (port == NULL)
						{
							std::cout << "PORTPATH: cannot resolve port " << st[k].port
							          << " at (" << st[k].x << "," << st[k].y << ")\n";
							ok = false;
							break;
						}
						path.push_back(std::make_pair(lats[k], port));
					}
				}
				if (ok && !pathIsFree(path, parent))
				{
					std::cout << "PORTPATH: edge " << parent->idx << " -> " << node->idx
					          << " collides with an existing route:";
					for (size_t qi = 0; qi < path.size(); qi++)
					{
						const std::vector<std::tuple<DFGNode *, int, int> > &occ0 =
							path[qi].second->getMappedNodes();
						for (size_t oi = 0; oi < occ0.size(); oi++)
						{
							DFGNode *on0 = std::get<0>(occ0[oi]);
							int olat0 = std::get<2>(occ0[oi]);
							if (on0 != NULL && on0 != parent && olat0 == path[qi].first)
								std::cout << " " << path[qi].second->getFullName()
								          << "@" << path[qi].first << " by " << on0->idx;
						}
					}
					std::cout << "\n";
					ok = false;
				}
				if (!ok)
				{
					std::cout << "PORTPATH: could not replay edge " << parent->idx
					          << " -> " << node->idx << "\n";
					return false;
				}
				// INJECTDBG: what the emitter really does with this chain.
				if (getenv("INJECTDBG") != NULL)
				{
					int regs = 0;
					for (size_t qi = 0; qi < path.size(); qi++)
					{
						std::string nm = path[qi].second->getFullName();
						if (nm.size() > 3 && nm.compare(nm.size() - 3, 3, "_RO") == 0)
							regs++;
					}
					int t0 = path.empty() ? 0 : path[0].first;
					int tN = path.empty() ? 0 : path[path.size() - 1].first;
					std::cout << "### EDGEDBG " << parent->idx << " " << node->idx
					          << " " << path.size() << " " << t0 << " " << tN
					          << " " << regs << "\n";
					for (size_t qi = 0; qi < path.size(); qi++)
						std::cout << "### EDGESTEP " << parent->idx << " "
						          << node->idx << " " << path[qi].first << " "
						          << path[qi].second->getFullName() << "\n";
				}
				assignPath(parent, node, path);
				++edgesRouted;
				return true;
			}
		}
		// BUILDPATH: deterministic replay when the ILP supplied this edge
		{
			std::map<std::pair<int, int>, EdgePath>::const_iterator bpIt =
				edgePaths.find(std::make_pair(parent->idx, node->idx));
			if (bpIt != edgePaths.end())
			{
				if (getenv("ROUTEPATH_DEBUG")) std::cout << "OPTYPEDBG edge " << parent->idx << " -> " << node->idx << " optype=" << parent->getOPtype(node) << " steps=" << bpIt->second.steps.size() << "\n"; // OPTYPEDBG
bool okPath = buildPath(&bpIt->second, parent->getOPtype(node), start, end, path) &&
				    pathIsFree(path, parent);
				    if (!okPath)
				    {
				    	// BUILDPATH2: the exact port chain collided; replay the same timing
				    	// plan but search for free ports instead.
				    	path.clear();
				    	okPath = searchPath(&bpIt->second, parent->getOPtype(node), start, end,
				    	                    parent, path) &&
				    	         pathIsFree(path, parent);
				    	if (getenv("ROUTEPATH_DEBUG"))
				    		std::cout << "BUILDPATH2: edge " << parent->idx << " -> " << node->idx
				    		          << (okPath ? " rescued by corridor search" : " corridor search failed") << "\n";
				    }
				    if (!okPath)
				    {
					std::cout << "INJECT: could not build the supplied path for edge "
					          << parent->idx << " -> " << node->idx << "\n";
					return false;
				}
				assignPath(parent, node, path);
				++edgesRouted;
				return true;
			}
		}
		injectRouting = true; // INJECT_BUSY:
		bool injAstarOk = LeastCostPathAstar(start, end, node->rootDP, path, cost, parent, mutexPaths, node);
		injectRouting = false;
		if (!injAstarOk)
		{
			std::cout << "INJECT: routing failed for edge " << parent->idx << " -> " << node->idx
					  << " (" << parent->rootDP->getPE()->getName() << " t=" << parent->rootDP->getLat()
					  << " -> " << node->rootDP->getPE()->getName() << " t=" << node->rootDP->getLat() << ")\n";
			return false;
		}
		// INJECTDBG2: the chain A* chose for an edge that came without a path
		if (getenv("INJECTDBG") != NULL)
		{
			int regs = 0;
			for (size_t qi = 0; qi < path.size(); qi++)
			{
				std::string nm = path[qi].second->getFullName();
				if (nm.size() > 3 && nm.compare(nm.size() - 3, 3, "_RO") == 0)
					regs++;
			}
			std::cout << "### EDGEDBG " << parent->idx << " " << node->idx
			          << " " << path.size() << " " << (path.empty() ? 0 : path[0].first)
			          << " " << (path.empty() ? 0 : path[path.size() - 1].first)
			          << " " << regs << " astar\n";
			for (size_t qi = 0; qi < path.size(); qi++)
				std::cout << "### EDGESTEP " << parent->idx << " " << node->idx << " "
				          << path[qi].first << " " << path[qi].second->getFullName() << "\n";
		}
		assignPath(parent, node, path);
		++edgesRouted;
		return true;
	};

	// pass 1: place every node on the datapath named by its pin
	for (DFGNode &nodeRef : dfg->nodeList)
	{
		DFGNode *node = &nodeRef;
		std::map<int, PinEntry>::const_iterator it = pins.find(node->idx);
		if (it == pins.end())
		{
			std::cout << "INJECT: node " << node->idx << " (" << node->op << ") has no pin\n";
			return false;
		}
		const PinEntry p = it->second;
		if (p.t < 0)
		{
			std::cout << "INJECT: node " << node->idx << " (" << node->op
					  << ") needs a concrete phase, got t=-1\n";
			return false;
		}
		// the JSON arch path fills subModArr, not PEArr: getPE() asserts on PEArr
		PE *pe = NULL;
		for (PE *cand : cgra->getSpatialPEList(p.t))
		{
			if (cand->getPosition_X() == p.x && cand->getPosition_Y() == p.y)
			{
				pe = cand;
				break;
			}
		}
		if (pe == NULL)
		{
			std::cout << "INJECT: node " << node->idx << " (" << node->op << ") pin ("
					  << p.x << "," << p.y << "," << p.t << ") names no PE\n";
			return false;
		}
		DataPath *dp = firstDP(pe);
		if (dp == NULL)
		{
			std::cout << "INJECT: node " << node->idx << " (" << node->op << ") pin ("
					  << p.x << "," << p.y << "," << p.t << ") has no datapath\n";
			return false;
		}
		if (dp->getMappedNode() != NULL)
		{
			std::cout << "INJECT: node " << node->idx << " (" << node->op << ") pin ("
					  << p.x << "," << p.y << "," << p.t << ") already taken by node "
					  << dp->getMappedNode()->idx << "\n";
			return false;
		}
		// PIN_LAT: the solver's absolute time if it gave one, else the phase
		int pinLat = p.t;
		if (p.lat >= 0)
		{
			if (p.lat % ii != p.t)
			{
				std::cout << "INJECT: node " << node->idx << " latency " << p.lat
						  << " does not match phase " << p.t << " at II = " << ii << "\n";
				return false;
			}
			pinLat = p.lat;
		}
		dp->assignNode(node, pinLat, dfg);
		node->rootDP = dp;
		injLat << node->idx << "," << p.x << "," << p.y << "," << p.t << "\n";
		injLog << "current node = " << node->idx << ",op = " << node->op
			   << ",II = " << ii << ",Iter = 0\n";
	}

	// pass 2: route every DFG edge exactly once, in dataflow order.
	// Order matters: a port that is already taken by an earlier edge is only
	// visible through getCongCost(), so routing in XML order lets later edges
	// silently steal a port from an earlier one and corrupt its operand.
	std::vector<std::pair<int, std::pair<DFGNode *, DFGNode *> > > edges;
	std::set<std::pair<int, int> > seen;
	for (DFGNode &nodeRef : dfg->nodeList)
	{
		DFGNode *node = &nodeRef;
		for (DFGNode *parent : node->parents)
		{
			if (!seen.insert(std::make_pair(parent->idx, node->idx)).second)
				continue;
			int key = (parent->rootDP != NULL) ? parent->rootDP->getLat() : 0;
			edges.push_back(std::make_pair(key, std::make_pair(parent, node)));
		}
	}
	// NOTE: sorting by producer latency was tried and made every kernel fail at
	// its first LOAD edge, so the XML order is kept. See docs/09 for the numbers.
	for (std::pair<int, std::pair<DFGNode *, DFGNode *> > &e : edges)
	{
		if (!routeEdge(e.second.first, e.second.second))
		{
			injLog << "Map Failed!.\n";
			return false;
		}
	}

	std::cout << "INJECT: placed " << dfg->nodeList.size() << " node(s), routed "
			  << edgesRouted << " edge(s), II = " << ii << "\n";
	injLog << "INJECT: placed " << dfg->nodeList.size() << " node(s), routed "
		   << edgesRouted << " edge(s)\n";
	return true;
}
// ===== end INJECT =======================================================

void CGRAXMLCompile::PathFinderMapper::assignPath(DFGNode *src, DFGNode *dest,
												  std::vector<LatPort> path)
{

	LOG(ROUTE) << "assigning path from:" << src->idx << " to:" << dest->idx << "\n";

	int srcPortCount = 0;

	int prevLat = -1;
	LatPort prevPort;
	for (LatPort p : path)
	{

		if (prevLat != -1)
		{
			if (p.first - prevLat > 1)
			{
				LOG(ROUTE) << prevPort.second->getFullName() << ",Lat = " << prevPort.first << "\n";
				LOG(ROUTE) << p.second->getFullName() << ",Lat = " << p.first << "\n";
			}
			assert(p.first - prevLat <= 1);
		}

		//		if(p->getName().compare("T")==0){
		//			assert(p->getNode()==src);
		//		}

		prevLat = p.first;
		prevPort = p;

		
		if (p.second->getNode() == src)
		{
			srcPortCount++;
			LOG(ROUTE)<<"src port";
			// continue;
		}
		

		
		p.second->setNode(src, p.first, dest->idx, this);
		congestedPorts[p.second].insert(src);
		p.second->increaseConflictedUse(src, this);

		if (std::find(src->routingPorts.begin(), src->routingPorts.end(), std::make_pair(p.second, dest->idx)) == src->routingPorts.end())
		{
			if (std::find(src->routingPorts.begin(), src->routingPorts.end(), std::make_pair(p.second, src->idx)) == src->routingPorts.end())
			{
				src->routingPorts.push_back(std::make_pair(p.second, dest->idx));
				LOG(ROUTE)<<"push back route:" << p.second->getFullName() ;
			}
			else
			{
				LOG(ROUTE) << p.second->getFullName() ;
				assert(p.second->getName().compare("T") == 0);
			}
		}
		//		src->routingPortDestMap[p]=dest->idx;
	}
	LOG(ROUTE) << "srcPortCount = " << srcPortCount << "\n";
}

bool CGRAXMLCompile::PathFinderMapper::updateCongestionCosts(int iter)
{
	bool noCongestion = true;

	std::set<int> conflictedTimeSteps;

	congestionInfoFile << "**********************************\n";
	congestionInfoFile << "II = " << this->cgra->get_t_max() << ",iter = " << iter << "\n";
	congestionInfoFile << "**********************************\n";

	for (std::pair<Port *, std::set<DFGNode *>> pair : congestedPorts)
	{
		Port *p = pair.first;
		if (pair.second.size() > 1)
		{
			for (DFGNode *node1 : pair.second)
			{
				for (DFGNode *node2 : pair.second)
				{
					if (node1 == node2)
					{
						continue;
					}
					if (this->dfg->isMutexNodes(node1, node2, p))
						continue;
					LOG(CONGESTION)  << "CONGESTION:" << p->getFullName();
					congestionInfoFile << "CONGESTION:" << p->getFullName();
					for (DFGNode *node : pair.second)
					{
						LOG(CONGESTION)  << "," << node->idx << "|BB=" << node->BB;
						congestionInfoFile << "," << node->idx << "|BB=" << node->BB;
					}
					LOG(CONGESTION)  << "\n";
					congestionInfoFile << "\n";
					p->increastCongCost();
					noCongestion = false;
					conflictedTimeSteps.insert(p->getMod()->getPE()->T);
					//					break;
				}
				if (!noCongestion)
				{
					//					break;
				}
			}
		}
		if (p->getHistoryCost() > 0)
		{
			LOG(CONGESTION)  << "HISTORY_COST :: " << p->getFullName() << "," << p->getHistoryCost() << "\n";
			congestionInfoFile << "HISTORY_COST :: " << p->getFullName() << "," << p->getHistoryCost() << "\n";
		}
	}

	bool noConflicts = true;
	for (std::pair<Port *, std::set<DFGNode *>> pair : conflictedPorts)
	{
		Port *p = pair.first;

		if (p->getNode() != NULL)
		{
			for (DFGNode *node : pair.second)
			{
				//				if(node == p->getNode()){
				//					bool isRDP = p->getName().find("RDP") != std::string::npos;
				//					bool isINT = p->getName().find("INT") != std::string::npos;
				//					bool isT = p->getName().find("_T") != std::string::npos;
				//					if((isRDP&isINT) || isT) continue;
				//				}
				noConflicts = false;
			}

			if (noConflicts)
				continue;

			LOG(CONGESTION)  << "CONFLICT :" << p->getFullName();
			congestionInfoFile << "CONFLICT :" << p->getFullName();
			for (DFGNode *node : pair.second)
			{
				LOG(CONGESTION)  << "," << node->idx << "|BB=" << node->BB;
				congestionInfoFile << "," << node->idx << "|BB=" << node->BB;
			}
			LOG(CONGESTION)  << ", with MAPPED = " << p->getNode()->idx << "|BB=" << p->getNode()->BB;
			LOG(CONGESTION)  << "\n";

			congestionInfoFile << ", with MAPPED = " << p->getNode()->idx << "|BB=" << p->getNode()->BB;
			congestionInfoFile << "\n";

			for (int i = 0; i < pair.second.size(); ++i)
			{
				p->increastCongCost();
			}
			conflictedTimeSteps.insert(p->getMod()->getPE()->T);
		}

		if (p->getHistoryCost() > 0)
		{
			LOG(CONGESTION)  << "HISTORY_COST :: " << p->getFullName() << "," << p->getHistoryCost() << "\n";
			congestionInfoFile << "HISTORY_COST :: " << p->getFullName() << "," << p->getHistoryCost() << "\n";
		}
	}

	if (this->upperboundII > conflictedTimeSteps.size() + this->cgra->get_t_max())
	{
		this->upperboundII = conflictedTimeSteps.size() + this->cgra->get_t_max();
		this->upperboundIter = iter;
		this->upperboundFoundBy = this->cgra->get_t_max();
		LOG(CONGESTION)  << "****************************************\n";
		LOG(CONGESTION)  << "Upperbound II = " << this->upperboundII << "\n";
		LOG(CONGESTION)  << "On iter = " << iter << "\n";
		LOG(CONGESTION)  << "****************************************\n";

		congestionInfoFile << "****************************************\n";
		congestionInfoFile << "Upperbound II = " << this->upperboundII << "\n";
		congestionInfoFile << "On iter = " << iter << "\n";
		congestionInfoFile << "****************************************\n";
	}

	congestionInfoFile << std::endl;

	congestedPorts.clear();
	conflictedPorts.clear();
	conflictedTimeStepMap.clear();
	if (noCongestion)
		std::cout << "noCongestion!\n";
	if (noConflicts)
		std::cout << "noConflicts!\n";

	if (noCongestion)
		congestionInfoFile << "noCongestion!\n";
	if (noConflicts)
		congestionInfoFile << "noConflicts!\n";

	return noCongestion & noConflicts;
}

bool CGRAXMLCompile::PathFinderMapper::clearCurrMapping()
{
	for (DFGNode *node : sortedNodeList)
	{
		LOG(ROUTE) << "CLEARING :: node=" << node->idx << ",destDP=" << node->rootDP->getName() << ",destPE=" << node->rootDP->getPE()->getName() << "\n";
		node->clear(this->dfg);
	}

	std::stack<Module *> searchStack;
	searchStack.push(this->cgra);

	while (!searchStack.empty())
	{
		Module *top = searchStack.top();
		searchStack.pop();
		for (Port *p : top->inputPorts)
		{
			assert(p->getNode() == NULL);
		}
		for (Port *p : top->internalPorts)
		{
			assert(p->getNode() == NULL);
		}
		for (Port *p : top->outputPorts)
		{
			assert(p->getNode() == NULL);
		}
		for (Module *submod : top->subModules)
		{
			searchStack.push(submod);
		}
	}
	return true;
}

bool CGRAXMLCompile::PathFinderMapper::checkConflictedPortCompatibility()
{

	std::stack<Module *> searchStack;
	searchStack.push(this->cgra);

	while (!searchStack.empty())
	{
		Module *top = searchStack.top();
		searchStack.pop();
		for (Port *p : top->inputPorts)
		{
			if (p->getNode() != NULL)
			{
				for (Port *cp : top->getConflictPorts(p))
				{
					LOG(ROUTE) << "p : " << p->getFullName() << ", cp : " << cp->getFullName() << "\n";
					if (cp->getNode() != NULL)
					{
						LOG(ROUTE) << "Conflict ERR!\n";
						LOG(ROUTE) << p->getFullName() << ":" << p->getNode()->idx << "," << cp->getFullName() << ":" << cp->getNode()->idx << "\n";
					}
					assert(cp->getNode() == NULL);
				}
			}
		}
		for (Port *p : top->internalPorts)
		{
			if (p->getNode() != NULL)
			{
				for (Port *cp : top->getConflictPorts(p))
				{
					//					if(cp->)
					LOG(ROUTE) << "p : " << p->getFullName() << ", cp : " << cp->getFullName() << "\n";
					if (cp->getNode() != NULL)
					{
						LOG(ROUTE) << "Conflict ERR!\n";
						LOG(ROUTE) << p->getFullName() << ":" << p->getNode()->idx << "," << cp->getFullName() << ":" << cp->getNode()->idx << "\n";
					}
					assert(cp->getNode() == NULL);
				}
			}
		}
		for (Port *p : top->outputPorts)
		{
			if (p->getNode() != NULL)
			{
				for (Port *cp : top->getConflictPorts(p))
				{
					std::cout << "p : " << p->getFullName() << ", cp : " << cp->getFullName() << "\n";
					if (cp->getNode() != NULL)
					{
						LOG(ROUTE) << "Conflict ERR!\n";
						LOG(ROUTE) << p->getFullName() << ":" << p->getNode()->idx << "," << cp->getFullName() << ":" << cp->getNode()->idx << "\n";
					}
					assert(cp->getNode() == NULL);
				}
			}
		}
		for (Module *submod : top->subModules)
		{
			searchStack.push(submod);
		}
	}
}

bool CGRAXMLCompile::PathFinderMapper::checkRegALUConflicts()
{
	for (int t = 0; t < this->cgra->get_t_max(); ++t)
	{
		int timeslice_count = 0;
		vector<PE *> PEList = this->cgra->getSpatialPEList(t);
		// for (int y = 0; y < this->cgra->get_y_max(); ++y)
		// {
		// 	for (int x = 0; x < this->cgra->get_x_max(); ++x)
		// 	{
		for (PE *currPE : PEList)
		{

			// PE *currPE = this->cgra->getPE(t, y, x);
			int usage = 0;

			for (Module *submod_fu : currPE->subModules)
			{
				if (FU *fu = dynamic_cast<FU *>(submod_fu))
				{
					for (Module *submod_dp : fu->subModules)
					{
						if (DataPath *dp = dynamic_cast<DataPath *>(submod_dp))
						{
							if (dp->getMappedNode() != NULL)
							{
								LOG(ROUTE) << dp->getFullName() << ":" << dp->getMappedNode()->idx << ",";
								usage++;
								break;
							}
						}
					}
				}
			}

			for (RegFile *RF : currPE->allRegs)
			{
				for (int i = 0; i < RF->get_nWRPs(); ++i)
				{
					std::string wrpName = "WRP" + std::to_string(i);
					Port *wrp = RF->getInPort(wrpName);
					if (wrp->getNode() != NULL)
					{
						LOG(ROUTE) << wrp->getFullName() << ":" << wrp->getNode()->idx << ",";
						usage++;
					}
				}

				for (int i = 0; i < RF->get_nRDPs(); ++i)
				{
					std::string rdpName = "RDP" + std::to_string(i);
					Port *rdp = RF->getOutPort(rdpName);
					if (rdp->getNode() != NULL)
					{
						LOG(ROUTE) << rdp->getFullName() << ":" << rdp->getNode()->idx << ",";
						usage++;
					}
				}
			}

			if (timeslice_count <= usage - 1)
			{
				timeslice_count = usage - 1;
			}

			LOG(ROUTE) << "\n";
		}
		LOG(ROUTE) << "t=" << t << ","
			  << "timeslice=" << timeslice_count << "\n";
	}
}

bool CGRAXMLCompile::PathFinderMapper::checkDPFree(DataPath *dp, DFGNode *node, int &penalty)
{
	PE *currPE = dp->getPE();
	FU *currFU = dp->getFU();

	int numberFUs = 0;
	int numberUsedFUs = 0;
	int numberConstants = 0;
	bool memfu_found = false;
	bool memop_found = false;
	for (Module *submod_fu : currPE->subModules)
	{
		if (FU *fu = dynamic_cast<FU *>(submod_fu))
		{
			int dp_used = 0;
			if (!memfu_found)
				memfu_found = fu->isMEMFU();
			for (Module *submod_dp : fu->subModules)
			{
				if (DataPath *dp = dynamic_cast<DataPath *>(submod_dp))
				{
					if (dp->getMappedNode() != NULL)
					{
						dp_used = 1;
						if (!memop_found)
							memop_found = dp->getMappedNode()->isMemOp();
						if (dp->getMappedNode()->hasConst)
						{
							numberConstants++;
						}
					}
				}
			}
			numberUsedFUs += dp_used;
			numberFUs += 1;
		}
	}

	//increment for the current node
	numberUsedFUs++;
	if (node->hasConst)
	{
		numberConstants++;
	}

	assert(this->dfg->unmappedMemOps == this->dfg->unmappedMemOpSet.size());
	assert(this->cgra->freeMemNodes == this->cgra->freeMemNodeSet.size());

	penalty = 0;
	if (memfu_found)
	{
		int memnode_const_count = 0;
		for (DFGNode *memnode : this->dfg->unmappedMemOpSet)
		{
			if (memnode->hasConst)
			{
				memnode_const_count++;
			}
		}

		int freeMemPEs_const = 0;
		for (DataPath *memdp : this->cgra->freeMemNodeSet)
		{
			int memPEConstants = 0;
			int memUsedFUs = 0;
			PE *memPE = memdp->getPE();
			for (Module *submod_fu : memPE->subModules)
			{
				if (FU *fu = dynamic_cast<FU *>(submod_fu))
				{
					int dp_used = 0;
					for (Module *submod_dp : fu->subModules)
					{
						if (DataPath *dp = dynamic_cast<DataPath *>(submod_dp))
						{
							if (dp->getMappedNode() != NULL)
							{
								dp_used = 1;
								if (!memop_found)
									memop_found = dp->getMappedNode()->isMemOp();
								if (dp->getMappedNode()->hasConst)
								{
									memPEConstants++;
								}
							}
						}
					}
					memUsedFUs += dp_used;
				}
			}
			if (memUsedFUs + memPEConstants <= 1)
			{
				freeMemPEs_const++;
			}
		}

		if ((!node->isMemOp()) && (!memop_found))
		{
			double penalty_ratio_dbl = (double)memnode_const_count / (double)freeMemPEs_const;
			double penalty_dbl = penalty_ratio_dbl * (double)MRC;
			penalty = (int)penalty_dbl;
		}
	}

	//with current node it should be less than or equal to number of FUs
	if (numberConstants + numberUsedFUs <= numberFUs || numberFUs == 1)
	{
		if (dp->getMappedNode() == NULL)
		{
			return true;
		}
	}
	return false;
}

bool CGRAXMLCompile::PathFinderMapper::updateConflictedTimeSteps(int timeStep,
																 int conflicts)
{

	int presentConflicts = conflictedTimeStepMap[timeStep];
	if (conflicts > presentConflicts)
	{
		conflictedTimeStepMap[timeStep] = conflicts;
		return true;
	}
	return false;
}

int CGRAXMLCompile::PathFinderMapper::getTimeStepConflicts(int timeStep)
{
	return conflictedTimeStepMap[timeStep];
}

void CGRAXMLCompile::PathFinderMapper::sortBackEdgePriorityASAP()
{
	sortedNodeList.clear();

	std::stringstream output_ss;

	struct BEDist
	{
		DFGNode *parent;
		DFGNode *child;
		int dist;
		BEDist(DFGNode *parent, DFGNode *child, int dist) : parent(parent), child(child), dist(dist) {}
		bool operator<(const BEDist &other) const
		{
			if (dist == other.dist)
			{
				return true;
			}
			return dist > other.dist;
		}
		//		bool operator==(const BEDist& other) const{
		//			return parent==other.parent & child==other.child;
		//		}
	};

	std::set<BEDist> backedges;

	for (DFGNode &node : dfg->nodeList)
	{

		if (node.idx == 97)
		{
			output_ss << "node_idx:97,node_ASAP:" << node.ASAP << "\n";
		}
		for (DFGNode *child : node.children)
		{

			if (node.idx == 97)
			{
				output_ss << "child_idx:" << child->idx << "child_ASAP:" << child->ASAP << "\n";
			}

			if (child->ASAP <= node.ASAP)
			{
				output_ss << "inserting for : node=" << node.idx << ",child:" << child->idx << "\n";
				backedges.insert(BEDist(&node, child, node.ASAP - child->ASAP));
			}
		}
	}

	//populate reccycles
	output_ss << "Populate Rec Cycles!\n";
	RecCycles.clear();
	//exit(0);
	for (BEDist be : backedges)
	{
		//		std::set<DFGNode*> backedgePath;
		std::vector<DFGNode *> backedgePathVec = dfg->getAncestoryASAP(be.parent);

		output_ss << "REC_CYCLE :: BE_Parent = " << be.parent->idx << "\n";
		output_ss << "REC_CYCLE :: BE_Child = " << be.child->idx << "\n";
		output_ss<< "REC_CYCLE :: BE_Parent's ancesotry : \n";
		for (DFGNode *n : backedgePathVec)
		{
			if (RecCycles[BackEdge(be.parent, be.child)].find(n) == RecCycles[BackEdge(be.parent, be.child)].end())
			{
				output_ss << n->idx << ",";
			}
			RecCycles[BackEdge(be.parent, be.child)].insert(n);
		}
		output_ss << "REC_CYCLE :: Done!\n";
		//= dfg->getAncestoryASAP(be.parent);
		//		if(dfg->getAncestoryASAPUntil(be.parent,be.child,backedgePath)){
		//			backedgePath.insert(be.parent);
		//			RecCycles[BackEdge(be.parent,be.child)]=backedgePath;
		//		}
	}

	RecCyclesLS.clear();
	for (DFGNode &node : dfg->nodeList)
	{
		for (DFGNode *recParent : node.recParents)
		{
			BEDist be_temp(&node, recParent, node.ASAP - recParent->ASAP);

			std::vector<DFGNode *> backedgePathVec = dfg->getAncestoryASAP(be_temp.parent);

			output_ss << "REC_CYCLELS :: BE_Parent = " << be_temp.parent->idx << "\n";
			output_ss << "REC_CYCLELS :: BE_Child = " << be_temp.child->idx << "\n";
			output_ss << "REC_CYCLELS :: BE_Parent's ancesotry : \n";
			for (DFGNode *n : backedgePathVec)
			{
				if (n == be_temp.parent)
					continue;
				if (RecCyclesLS[BackEdge(be_temp.parent, be_temp.child)].find(n) == RecCyclesLS[BackEdge(be_temp.parent, be_temp.child)].end())
				{
					output_ss << n->idx << ",";
				}
				RecCyclesLS[BackEdge(be_temp.parent, be_temp.child)].insert(n);
			}
			output_ss << "REC_CYCLELS :: Done!\n";

			backedges.insert(be_temp);
		}
	}

	std::map<DFGNode *, std::vector<DFGNode *>> beparentAncestors;
	std::map<DFGNode *, std::vector<DFGNode *>> bechildAncestors;
	//	std::map<DFGNode*,std::vector<DFGNode*>> bechildAncestors;
	std::map<std::pair<DFGNode *, DFGNode *>, bool> trueBackedges;

	for (BEDist be : backedges)
	{
		output_ss << "BE PARENT = " << be.parent->idx << ",dist=" << be.dist << "\n";
		output_ss << "BE CHILD = " << be.child->idx << "\n";

		output_ss << "Ancestory : "
				  << "\n";
		beparentAncestors[be.parent] = dfg->getAncestoryASAP(be.parent);
		bechildAncestors[be.child] = dfg->getAncestoryASAP(be.child);
		output_ss << "\n";

		if (std::find(beparentAncestors[be.parent].begin(),
					  beparentAncestors[be.parent].end(),
					  be.child) == beparentAncestors[be.parent].end())
		{
			output_ss << "BE CHILD does not belong BE Parent's Ancestory\n";

			//Hack to force all backedges to be true backedges
			trueBackedges[std::make_pair(be.parent, be.child)] = false;
		}
		else
		{
			//change this be.parent if PHI nodes are not removed
			output_ss << "RecPHI inserted : " << be.child->idx << "\n";
			trueBackedges[std::make_pair(be.parent, be.child)] = false;
			//			RecPHIs.insert(be.child);
		}

		//		bechildAncestors[be.child]=dfg->getAncestory(be.child);
	}

	//	{ //true backedges children are placed high priority :MERGED
	//		std::vector<DFGNode*> mergedAncestoriesChild;
	//		std::map<DFGNode*,DFGNode*> mergedKeysChild;
	//
	//		for(BEDist be : backedges){
	//			if(trueBackedges[std::make_pair(be.parent,be.child)] == true){
	//				mergedAncestoriesChild = dfg->mergeAncestoryASAP(mergedAncestoriesChild,bechildAncestors[be.child],RecCycles);
	//			}
	//		}
	//
	//		for(DFGNode* ancestorNode : mergedAncestoriesChild){
	//			if(std::find(sortedNodeList.begin(),sortedNodeList.end(),ancestorNode) == sortedNodeList.end()){
	//				sortedNodeList.push_back(ancestorNode);
	//			}
	//		}
	//
	//	}

	std::map<DFGNode *, std::set<DFGNode *>> superiorChildren;

	//	std::vector<DFGNode*> mergedAncestory;
	std::map<DFGNode *, std::vector<DFGNode *>> mergedAncestories;
	mergedAncestories.clear();
	std::map<DFGNode *, DFGNode *> mergedKeys;
	for (BEDist be : backedges)
	{
		//		write a logic to merge ancestories where if one be's child is present in some other be's parent's ancesotory'
		bool merged = false;

		//		if(trueBackedges[std::make_pair(be.parent,be.child)] == true){
		//			// if true backede place the child first so that the parent's path will
		//			// be adjusted accordingly
		////			for(DFGNode* ancestorNode : bechildAncestors[be.child]){
		////				if(std::find(sortedNodeList.begin(),sortedNodeList.end(),ancestorNode) == sortedNodeList.end()){
		////					sortedNodeList.push_back(ancestorNode);
		////				}
		////			}
		//			superiorChildren[be.parent].insert(be.child);
		//		}

		for (std::pair<DFGNode *, std::vector<DFGNode *>> pair : mergedAncestories)
		{
			DFGNode *key = pair.first;
			//			if(trueBackedges[std::make_pair(be.parent,be.child)] == false) continue;
			if (std::find(mergedAncestories[key].begin(), mergedAncestories[key].end(), be.child) != mergedAncestories[key].end())
			{

				if (trueBackedges[std::make_pair(be.parent, be.child)] == true)
				{
					superiorChildren[key].insert(be.child);
				}

				output_ss << "Merging :: " << key->idx << ", " << be.parent->idx << "\n";
				mergedAncestories[key] = dfg->mergeAncestoryASAP(mergedAncestories[key], beparentAncestors[be.parent], RecCycles);
				merged = true;
				output_ss << "Merging Done :: " << key->idx << ", " << be.parent->idx << "\n";
				mergedKeys[be.parent] = key;
				//				break;
			}
		}
		if (!merged)
		{
			mergedAncestories[be.parent] = dfg->getAncestoryASAP(be.parent);
			mergedKeys[be.parent] = be.parent;

			if (trueBackedges[std::make_pair(be.parent, be.child)] == true)
			{
				superiorChildren[be.parent].insert(be.child);
			}
		}
	}

	for (BEDist be : backedges)
	{
		std::vector<DFGNode *> mergedSuperiorChildren;
		for (DFGNode *sChild : superiorChildren[mergedKeys[be.parent]])
		{
			mergedSuperiorChildren = dfg->mergeAncestoryASAP(mergedSuperiorChildren, bechildAncestors[sChild], RecCycles);
		}

		//		for(DFGNode* sChild : superiorChildren[mergedKeys[be.parent]]){
		//			for(DFGNode* ancestorNode : bechildAncestors[sChild]){
		for (DFGNode *ancestorNode : mergedSuperiorChildren)
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), ancestorNode) == sortedNodeList.end())
			{
				sortedNodeList.push_back(ancestorNode);
			}
		}
		//		}

		for (DFGNode *ancestorNode : mergedAncestories[mergedKeys[be.parent]])
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), ancestorNode) == sortedNodeList.end())
			{
				sortedNodeList.push_back(ancestorNode);
			}
		}
	}

	for (BEDist be : backedges)
	{
		assert(mergedKeys.find(be.parent) != mergedKeys.end());
		std::vector<DFGNode *> ancestoryNodes = mergedAncestories[mergedKeys[be.parent]];
		for (DFGNode *ancestorNode : ancestoryNodes)
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), ancestorNode) == sortedNodeList.end())
			{
				sortedNodeList.push_back(ancestorNode);
			}
		}
		output_ss << "BE PARENT = " << be.parent->idx << ",dist=" << be.dist << "\n";
		if (std::find(sortedNodeList.begin(), sortedNodeList.end(), be.parent) == sortedNodeList.end())
		{
			sortedNodeList.push_back(be.parent);
		}

		ancestoryNodes = dfg->getAncestoryASAP(be.child);
		for (DFGNode *ancestorNode : ancestoryNodes)
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), ancestorNode) == sortedNodeList.end())
			{
				sortedNodeList.push_back(ancestorNode);
			}
		}
		output_ss << "BE CHILD = " << be.child->idx << "\n";
		if (std::find(sortedNodeList.begin(), sortedNodeList.end(), be.child) == sortedNodeList.end())
		{
			sortedNodeList.push_back(be.child);
		}
	}

	std::map<int, std::vector<DFGNode *>> asapLevelNodeList;
	for (DFGNode &node : dfg->nodeList)
	{
		asapLevelNodeList[node.ASAP].push_back(&node);
	}

	int maxASAPlevel = 0;
	for (std::pair<int, std::vector<DFGNode *>> pair : asapLevelNodeList)
	{
		if (pair.first > maxASAPlevel)
		{
			maxASAPlevel = pair.first;
		}
	}

	for (int i = 0; i <= maxASAPlevel; ++i)
	{
		for (DFGNode *node : asapLevelNodeList[i])
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), node) == sortedNodeList.end())
			{
				sortedNodeList.push_back(node);
			}
		}
	}
	
	output_ss<< "***********SORTED LIST*******************\n";
	for (DFGNode *node : sortedNodeList)
	{
		output_ss << "Node=" << node->idx << ",ASAP=" << node->ASAP <<"\n";
	}
	//	assert(false);

	std::reverse(sortedNodeList.begin(), sortedNodeList.end());

	int unmappedMemNodeCount = 0;
	for (DFGNode *node : this->sortedNodeList)
	{
		if (node->isMemOp())
		{
			if (node->rootDP == NULL)
			{
				unmappedMemNodeCount++;
				dfg->unmappedMemOpSet.insert(node);
			}
		}
	}
	dfg->unmappedMemOps = unmappedMemNodeCount;
	LOG(DFG)<<output_ss.str();
}

void CGRAXMLCompile::PathFinderMapper::sortBackEdgePriorityALAP()
{

	sortedNodeList.clear();

	struct BEDist
	{
		DFGNode *parent;
		DFGNode *child;
		int dist;
		BEDist(DFGNode *parent, DFGNode *child, int dist) : parent(parent), child(child), dist(dist) {}
		bool operator<(const BEDist &other) const
		{
			if (dist == other.dist)
			{
				return true;
			}
			return dist > other.dist;
		}
		//		bool operator==(const BEDist& other) const{
		//			return parent==other.parent & child==other.child;
		//		}
	};

	std::set<BEDist> backedges;

	for (DFGNode &node : dfg->nodeList)
	{


		for (DFGNode *child : node.children)
		{

			if (node.idx == 97)
			{
				LOG(ROUTE) << "child_idx:" << child->idx << "child_ALAP:" << child->ALAP << "\n";
			}

			if (child->ALAP <= node.ALAP)
			{
				LOG(ROUTE) << "inserting for : node=" << node.idx << ",child:" << child->idx << "\n";
				backedges.insert(BEDist(&node, child, node.ALAP - child->ALAP));
			}
		}
	}

	for (DFGNode &node : dfg->nodeList)
	{
		for (DFGNode *recParent : node.recParents)
		{
			backedges.insert(BEDist(&node, recParent, node.ALAP - recParent->ALAP));
		}
	}

	std::map<DFGNode *, std::vector<DFGNode *>> beparentAncestors;
	//	std::map<DFGNode*,std::vector<DFGNode*>> bechildAncestors;

	for (BEDist be : backedges)
	{
		LOG(ROUTE) << "BE PARENT = " << be.parent->idx << ",dist=" << be.dist << "\n";
		LOG(ROUTE) << "BE CHILD = " << be.child->idx << "\n";

		LOG(ROUTE) << "Ancestory : "
				  << "\n";
		beparentAncestors[be.parent] = dfg->getAncestoryALAP(be.parent);
		LOG(ROUTE) << "\n";

		if (std::find(beparentAncestors[be.parent].begin(),
					  beparentAncestors[be.parent].end(),
					  be.child) == beparentAncestors[be.parent].end())
		{
			LOG(ROUTE) << "BE CHILD does not belong BE Parent's Ancestory\n";
		}
		else
		{
			//change this be.parent if PHI nodes are not removed
			//			RecPHIs.insert(be.parent);
		}

		//		bechildAncestors[be.child]=dfg->getAncestory(be.child);
	}

	//	std::vector<DFGNode*> mergedAncestory;
	std::map<DFGNode *, std::vector<DFGNode *>> mergedAncestories;
	mergedAncestories.clear();
	std::map<DFGNode *, DFGNode *> mergedKeys;
	for (BEDist be : backedges)
	{
		//		write a logic to merge ancestories where if one be's child is present in some other be's parent's ancesotory'
		bool merged = false;
		for (std::pair<DFGNode *, std::vector<DFGNode *>> pair : mergedAncestories)
		{
			DFGNode *key = pair.first;
			if (std::find(mergedAncestories[key].begin(), mergedAncestories[key].end(), be.child) != mergedAncestories[key].end())
			{
				LOG(ROUTE) << "Merging :: " << key->idx << ", " << be.parent->idx << "\n";
				mergedAncestories[key] = dfg->mergeAncestoryALAP(mergedAncestories[key], beparentAncestors[be.parent]);
				merged = true;
				mergedKeys[be.parent] = key;
			}
		}
		if (!merged)
		{
			mergedAncestories[be.parent] = beparentAncestors[be.parent];
			mergedKeys[be.parent] = be.parent;
		}
	}

	for (BEDist be : backedges)
	{
		assert(mergedKeys.find(be.parent) != mergedKeys.end());
		std::vector<DFGNode *> ancestoryNodes = mergedAncestories[mergedKeys[be.parent]];
		for (DFGNode *ancestorNode : ancestoryNodes)
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), ancestorNode) == sortedNodeList.end())
			{
				sortedNodeList.push_back(ancestorNode);
			}
		}
		LOG(ROUTE) << "BE PARENT = " << be.parent->idx << ",dist=" << be.dist << "\n";
		if (std::find(sortedNodeList.begin(), sortedNodeList.end(), be.parent) == sortedNodeList.end())
		{
			sortedNodeList.push_back(be.parent);
		}

		ancestoryNodes = dfg->getAncestoryALAP(be.child);
		for (DFGNode *ancestorNode : ancestoryNodes)
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), ancestorNode) == sortedNodeList.end())
			{
				sortedNodeList.push_back(ancestorNode);
			}
		}
		LOG(ROUTE) << "BE CHILD = " << be.child->idx << "\n";
		if (std::find(sortedNodeList.begin(), sortedNodeList.end(), be.child) == sortedNodeList.end())
		{
			sortedNodeList.push_back(be.child);
		}
	}

	std::map<int, std::vector<DFGNode *>> alapLevelNodeList;
	for (DFGNode &node : dfg->nodeList)
	{
		alapLevelNodeList[node.ALAP].push_back(&node);
	}

	int maxALAPlevel = 0;
	for (std::pair<int, std::vector<DFGNode *>> pair : alapLevelNodeList)
	{
		if (pair.first > maxALAPlevel)
		{
			maxALAPlevel = pair.first;
		}
	}

	for (int i = 0; i <= maxALAPlevel; ++i)
	{
		for (DFGNode *node : alapLevelNodeList[i])
		{
			if (std::find(sortedNodeList.begin(), sortedNodeList.end(), node) == sortedNodeList.end())
			{
				sortedNodeList.push_back(node);
			}
		}
	}

	LOG(ROUTE) << "***********SORTED LIST*******************\n";
	for (DFGNode *node : sortedNodeList)
	{
		LOG(ROUTE) << "Node=" << node->idx << ",ALAP=" << node->ALAP ;
	}
	//	assert(false);

	std::reverse(sortedNodeList.begin(), sortedNodeList.end());

	int unmappedMemNodeCount = 0;
	for (DFGNode *node : this->sortedNodeList)
	{
		if (node->isMemOp())
		{
			if (node->rootDP == NULL)
			{
				unmappedMemNodeCount++;
				dfg->unmappedMemOpSet.insert(node);
			}
		}
	}
	dfg->unmappedMemOps = unmappedMemNodeCount;
}

int CGRAXMLCompile::PathFinderMapper::getlatMinStartsPHI(const DFGNode *currNode,
														 const std::map<DFGNode *, std::vector<Port *>> &possibleStarts)
{

	int min;
	std::map<DFGNode *, int> minLat;

	//get minimal latency for each start
	for (std::pair<DFGNode *, std::vector<Port *>> pair : possibleStarts)
	{
		int latm = 100000000;

		for (Port *p : pair.second)
		{
			if (p->getLat() < latm)
			{
				latm = p->getLat();
			}
		}
		assert(latm != 100000000);
		minLat[pair.first] = latm;
	}

	int max = 0;
	//get the max latency among  all the candidates
	for (std::pair<DFGNode *, int> pair : minLat)
	{
		if (max < pair.second)
		{
			max = pair.second;
		}
		LOG(ROUTE) << "getlatMinStartsPHI :: minLat = " << max << "\n";
	}

	//	std::map<std::string,int> oplatencyMap;
	//	cgra->PEArr[0][0][0]->getMEMIns(oplatencyMap);

	std::unordered_map<std::string, int> oplatencyMap = cgra->getGlobalOPMinLatencyMap();

	int recphi_lat = 0;
	if (RecPHIs.find((DFGNode *)currNode) != RecPHIs.end())
	{
		LOG(ROUTE) << "RecPHI found!!!! : " << currNode->idx << "\n";

		for (DFGNode *child : currNode->children)
		{
			for (DFGNode *childparent : child->parents)
			{
				if (childparent == currNode)
					continue;

				int oplatency = oplatencyMap[childparent->op];
				for (DFGNode *parentchildparent : childparent->parents)
				{
					if (parentchildparent->rootDP != NULL)
					{
						int newlat = parentchildparent->rootDP->getLat() + oplatency;
						if (newlat > recphi_lat)
						{
							LOG(ROUTE) << "RecPhi Lat = " << newlat << "\n";
							recphi_lat = newlat;
						}
					}
				}
			}
		}
	}

	if (recphi_lat > max)
		max = recphi_lat;

	//	assert(max!=-1);
	return max;
}

std::set<CGRAXMLCompile::DFGNode *> CGRAXMLCompile::PathFinderMapper::getElders(DFGNode *node)
{
	//	std::set<DFGNode*> res;
	//
	//	std::map<int,DFGNode*> descendents;
	//	std::queue<std::set<DFGNode*>> q;
	//	std::set<DFGNode*> initLevel; initLevel.insert(node);
	//	q.push(initLevel);
	//	int level_ctr=0;
	//
	//	while(!q.empty()){
	//		std::set<DFGNode*> level = q.front(); q.pop();
	//		level_ctr++;
	//		for(DFGNode* levelnode : level){
	//			for(DFGNode* child : levelnode->children){
	//				if(levelnode->childNextIter[child] == 1) continue; //ignore backedges;
	//				if(descendents.find(child) == descendents.end()){
	//					descendents.insert(child);
	//					q.push(child);
	//				}
	//			}
	//
	//
	//		}
	//
	//
	//		for(DFGNode* child : top->children){
	//			if(top->childNextIter[child] == 1) continue; //ignore backedges
	//			if(descendents.find(child) == descendents.end()){
	//				descendents.insert(child);
	//				q.push(child);
	//			}
	//		}
	//	}
	//
	//
	//
	//	return res;
}

// I guess this is to satisfy recurrent data dependency.
int CGRAXMLCompile::PathFinderMapper::getMaxLatencyBE(DFGNode *node, std::map<DataPath *, beParentInfo> &beParentDests, int &downSteamOps)
{

	std::set<BackEdge> setBackEdges;
	LOG(ROUTE) << "getMaxLatencyBE started!\n";

	LOG(ROUTE) << "NODE ASAP = " << node->ASAP << "\n";

	for (std::pair<BackEdge, std::set<DFGNode *>> pair : RecCycles)
	{
		BackEdge be = pair.first;
		std::set<DFGNode *> rec_nodes = pair.second;
		if (rec_nodes.find(node) != rec_nodes.end())
		{
			if (be.second->rootDP != NULL)
			{
				std::stringstream ss;
				ss<< "RecSet(" << be.first->idx << "," << be.second->idx << ")"
						  << " : ";
				for (DFGNode *n : rec_nodes)
				{
					ss << n->idx << ",";
				}
				ss << "\n";
				LOG(ROUTE)<<ss.str();
				setBackEdges.insert(pair.first);
			}
		}
	}

	for (std::pair<BackEdge, std::set<DFGNode *>> pair : RecCyclesLS)
	{
		BackEdge be = pair.first;
		std::set<DFGNode *> rec_nodes = pair.second;
		if (rec_nodes.find(node) != rec_nodes.end())
		{
			if (be.second->rootDP != NULL)
			{
				std::stringstream ss;
				ss << "RecSet(" << be.first->idx << "," << be.second->idx << ")"
						  << " : ";
				for (DFGNode *n : rec_nodes)
				{
					ss << n->idx << ",";
				}
				ss << "\n";
				LOG(ROUTE)<<ss.str();
				setBackEdges.insert(pair.first);
			}
		}
	}

	// PE *samplePE = cgra->PEArr[0][0][0];
	std::unordered_map<std::string, int> OpLatency = cgra->getGlobalOPMinLatencyMap();
	// samplePE->getNonMEMIns(OpLatency);
	// samplePE->getMemOnlyIns(OpLatency);

	int maxLat = LARGE_VALUE;

	for (BackEdge be : setBackEdges)
	{
		int maxLatency = be.second->rootDP->getLat() + cgra->get_t_max();
		int noDownStreamOps = 0;
		//		maxLatency = maxLatency - OpLatency[be.first->op];
		LOG(ROUTE) << "maxLatency = " << maxLatency << "\n";
		std::map<int, std::set<DFGNode *>> asapOrder;
		std::map<int, int> asapMaxOpLat;
		std::map<int, int> asapMaxLat;

		if (RecCycles.find(be) != RecCycles.end())
		{
			//			for(DFGNode* n : RecCycles[be]){
			//				asapOrder[n->ASAP].insert(n);
			//			}
			std::vector<DFGNode *> longPath = getLongestDFGPath(node, be.first);
			for (int i = 0; i < longPath.size(); ++i)
			{
				asapOrder[longPath[i]->ASAP].insert(longPath[i]);
			}
		}

		beParentInfo bpi;
		bpi.dsMEMfound = false;

		if (RecCyclesLS.find(be) != RecCyclesLS.end())
		{
			//			for(DFGNode* n : RecCyclesLS[be]){
			//				asapOrder[n->ASAP].insert(n);
			//			}
			std::vector<DFGNode *> longPath = getLongestDFGPath(node, be.first);
			for (int i = 0; i < longPath.size(); ++i)
			{
				asapOrder[longPath[i]->ASAP].insert(longPath[i]);
			}
			maxLatency = maxLatency + 2; //the store need not to finish
			bpi.isLDST = true;
		}

		int upstreamOPs = 0;
		for (std::pair<int, std::set<DFGNode *>> pair : asapOrder)
		{
			int maxOplatency = 0;
			std::stringstream output_ss;
			output_ss<< "ops : ";
			for (DFGNode *n : pair.second)
			{
				output_ss<< "idx=" << n->idx << "[" << n->op << "]"
						  << "(" << OpLatency[n->op] << ")"
						  << ",";
				int new_lat = OpLatency[n->op];
				if (new_lat > maxOplatency)
					maxOplatency = new_lat;
			}
			output_ss << "\n";
			output_ss << "ASAP=" << pair.first << ",OPLAT=" << maxOplatency << "\n";

			if ((bpi.dsMEMfound == false) && (node->ASAP < pair.first))
			{
				if (maxOplatency == 2)
				{
					output_ss << "MEM FOUND SET TRUE!\n";
					bpi.dsMEMfound = true;
					bpi.uptoMEMops = upstreamOPs;
				}
			}

			if (node->ASAP < pair.first)
			{
				upstreamOPs++;
			}

			asapMaxOpLat[pair.first] = maxOplatency;

			LOG(ROUTE)<<output_ss.str();
		}

		std::map<int, std::set<DFGNode *>>::reverse_iterator rit = asapOrder.rbegin();

		int prevLat = maxLatency;
		while (rit != asapOrder.rend())
		{
			int asap = (*rit).first;
			asapMaxLat[asap] = prevLat - asapMaxOpLat[asap];
			prevLat = asapMaxLat[asap];

			if (asap > node->ASAP)
			{
				noDownStreamOps++;
			}

			rit++;
		}

		//		beParentInfo bpi;
		bpi.beParent = be.first;
		bpi.lat = asapMaxLat[node->ASAP];
		bpi.downStreamOps = noDownStreamOps;
		beParentDests[be.second->rootDP] = bpi;

		if (asapMaxLat[node->ASAP] < maxLat)
		{
			maxLat = asapMaxLat[node->ASAP];
			downSteamOps = noDownStreamOps;
		}
	}

	if (maxLat != LARGE_VALUE)
	{
		LOG(ROUTE) << "getMaxLatencyBE :: node=" << node->idx << " maxLat = " << maxLat << "\n";
		//		assert(false);
	}
	LOG(ROUTE) << "getMaxLatencyBE done!\n";
	return maxLat;
}

void CGRAXMLCompile::PathFinderMapper::addPseudoEdgesOrphans(DFG *dfg)
{

	std::set<int> orphanNodes;

	for (DFGNode &node : dfg->nodeList)
	{
		if (node.parents.empty())
		{
			orphanNodes.insert(node.idx);
		}
	}

	for (int nodeIdx : orphanNodes)
	{
		DFGNode *node = dfg->findNode(nodeIdx);

		std::map<int, DFGNode *> asapchild;
		for (DFGNode *child : node->children)
		{
			if (node->childNextIter[child])
				continue;
			asapchild[child->ASAP] = child;
		}

		assert(!asapchild.empty());
		DFGNode *earliestChild = (*asapchild.begin()).second;

		std::map<int, DFGNode *> asapcousin;
		for (DFGNode *parent : earliestChild->parents)
		{
			if (parent == node)
				continue;
			if (parent->childNextIter[earliestChild])
				continue;
			asapcousin[parent->ASAP] = parent;
		}

		if (!asapcousin.empty())
		{
			DFGNode *latestCousin = (*asapcousin.rbegin()).second;

			LOG(ROUTE) << "Adding Pseudo Connection :: parent=" << latestCousin->idx << ",to" << node->idx << "\n";
			latestCousin->children.push_back(node);
			latestCousin->childNextIter[node] = 0;
			latestCousin->childrenOPType[node] = "P";
			node->parents.push_back(latestCousin);
		}
	}

	assert(false);
}

std::vector<CGRAXMLCompile::DFGNode *> CGRAXMLCompile::PathFinderMapper::getLongestDFGPath(
	DFGNode *src, DFGNode *dest)
{

	std::vector<DFGNode *> result;
	if (src == dest)
	{
		result.push_back(src);
		return result;
	}

	std::set<std::pair<DFGNode *, int>> q_init;
	std::queue<std::set<std::pair<DFGNode *, int>>> q;

	// PE *samplePE = cgra->PEArr[0][0][0];
	std::unordered_map<std::string, int> oplatencyMap = cgra->getGlobalOPMinLatencyMap();
	// samplePE->getNonMEMIns(oplatencyMap);
	// samplePE->getMemOnlyIns(oplatencyMap);

	q_init.insert(std::make_pair(src, oplatencyMap[src->op]));
	std::map<DFGNode *, std::map<int, DFGNode *>> cameFrom;
	q.push(q_init);
	std::stringstream output_ss;
	while (!q.empty())
	{
		std::set<std::pair<DFGNode *, int>> curr = q.front();
		q.pop();
		std::set<std::pair<DFGNode *, int>> next;
		for (std::pair<DFGNode *, int> p1 : curr)
		{
			DFGNode *node = p1.first;
			output_ss<< node->idx << ",";
			for (DFGNode *child : node->children)
			{
				if (node->childNextIter[child] == 1)
					continue;
				int nextLat = p1.second + oplatencyMap[child->op];
				next.insert(std::make_pair(child, nextLat));
				cameFrom[child][nextLat] = node;
			}
		}
		output_ss << "\n";
		if (!next.empty())
			q.push(next);
	}

	assert(cameFrom.find(dest) != cameFrom.end());

	DFGNode *temp = dest;
	while (temp != src)
	{
		output_ss<< temp->idx << " <-- ";
		result.push_back(temp);
		temp = (*cameFrom[temp].rbegin()).second;
	}
	result.push_back(src);
	output_ss << "\n";
	//	assert(false);

	std::reverse(result.begin(), result.end());
	LOG(ROUTE)<<output_ss.str();
	return result;
}

int CGRAXMLCompile::PathFinderMapper::getFreeMEMPeDist(PE *currPE)
{
	int currT = currPE->T;

	// for (int y = 0; y < this->cgra->get_y_max(); ++y)
	// {
	// 	//		int tdiff = std::abs()
	// 	//		PE* destPE = this->cgra->PEArr
	// }
}

std::vector<CGRAXMLCompile::DataPath *> CGRAXMLCompile::PathFinderMapper::modifyMaxLatCandDest(
	std::map<DataPath *, int> candDestIn, DFGNode *node, bool &changed)
{

	std::vector<DataPath *> res;

	std::map<DataPath *, beParentInfo> beParentDests;
	int downStreamOps = 0;
	int maxLat = getMaxLatencyBE(node, beParentDests, downStreamOps);

	if (maxLat != LARGE_VALUE)
		assert(!beParentDests.empty());

	changed = false;

	bool isMeMOp = checkMEMOp(node->op);

	LOG(ROUTE) << "MaxLat = " << maxLat << "\n";
	LOG(ROUTE) << "IsMEMOp = " << isMeMOp << "\n";
	LOG(ROUTE) << "candDestIn size = " << candDestIn.size() << "\n";

	for (std::pair<DataPath *, int> pair : candDestIn)
	{

		DataPath *dp = pair.first;
		FU* fu = dp->getFU();
		PE *pe = dp->getPE();
		int offset = 0;

		if ((fu->isMEMFU()) && (isMeMOp == false))
		{
			offset = 1;
		}

		if (cgra->minLatBetweenPEs > 0)
		{
			assert(cgra->minLatBetweenPEs == 1);
			int max_dist = 0;
			//be means backedge
			for (std::pair<DataPath *, beParentInfo> pair : beParentDests)
			{
				//				if(pair.second.isLDST == false){
				PE *bePE = pair.first->getPE();
				// int dx = std::abs(bePE->X - pe->X);
				// int dy = std::abs(bePE->Y - pe->Y);
				// int dist = dx + dy;
				int dist = cgra->getQuickTimeDistBetweenPEs(bePE,pe);

				if (pair.second.isLDST == true)
				{
					dist = 0;
				}

				int dsOps = pair.second.downStreamOps;
				if (pair.second.dsMEMfound)
				{
					// dist = pe->X;
					dist = cgra->getTimeClosestMEMPE(pe);
					dsOps = pair.second.uptoMEMops;
					LOG(ROUTE) << "**MEM FOUND DOWN**\n";
				}

				if (maxLat != LARGE_VALUE)
				{
					LOG(ROUTE)<< "pe=" << pe->getName() << ",";
					LOG(ROUTE) << "dist=" << dist << ",";
					LOG(ROUTE) << "slack=" << pair.second.lat - maxLat << ",";
					LOG(ROUTE)<< "downstreamOps=" << dsOps << "\n";
				}

				int lat_slack = pair.second.lat - maxLat;
				assert(lat_slack >= 0);
				dist = dist - lat_slack - dsOps;

				if (dist > max_dist)
					max_dist = dist;
				//				}
			}

			if (max_dist > 0)
				max_dist = max_dist - 1; // can reach the neighbours in the same cycle
			offset += max_dist;
		}

		if (pair.second <= maxLat - offset)
		{
			//				LOG(ROUTE) << "pe=" << pe->getName() << ",";
			//				LOG(ROUTE) << "isMeMPE=" << pe->isMemPE << ",";
			//				LOG(ROUTE) << "Lat= " << pair.second << "\n";
			//				LOG(ROUTE) << "OK\n";
			res.push_back(pair.first);
		}
		else
		{
			changed = true;
		}
	}

	return res;
}

bool CGRAXMLCompile::PathFinderMapper::canExitCurrPE(LatPort p)
{
	//lzy: as the name shows, this is to check the  whether the port can lead a path which can exit the current PE. 
	std::set<LatPort> alreadyVisited;

	std::stack<LatPort> st;
	st.push(p);

	//Todo check currDP can execute the operation
	DataPath *dp = static_cast<DataPath *>(p.second->getMod());
	if (dp->getMappedNode() == NULL)
		return true;

	PE *srcPE = p.second->getMod()->getPE();
	assert(srcPE);

	while (!st.empty())
	{
		LatPort currPort = st.top();
		st.pop();
		PE *currPE = currPort.second->getMod()->getPE();
		assert(currPE);
		if (currPE != srcPE)
			return true;
		alreadyVisited.insert(currPort);
		std::vector<LatPort> nextPorts = currPort.second->getMod()->getNextPorts(currPort, this);
		for (LatPort lp : nextPorts)
		{
			if (alreadyVisited.find(lp) != alreadyVisited.end())
				continue;
			st.push(lp);
		}
	}
	return false;
}

bool CGRAXMLCompile::PathFinderMapper::checkMEMOp(string op)
{
	if (op.find("OLOAD") != string::npos || op.find("OSTORE") != string::npos)
	{
		return false;
	}

	if (op.find("LOAD") != string::npos || op.find("STORE") != string::npos)
	{
		return true;
	}

	return false;
}

void CGRAXMLCompile::PathFinderMapper::GetAllSupportedOPs(Module* currmod, unordered_set<string>& supp_ops, unordered_set<string>& supp_pointers){
	// cout << "GetAllSupportedOPs :: currmod = " << currmod->getFullName() << "\n";

	if(FU* fu = dynamic_cast<FU*>(currmod)){
		for(auto it = fu->supportedOPs.begin(); it != fu->supportedOPs.end(); it++){
			supp_ops.insert(it->first);
		}
	}

	if(DataPath* dp = dynamic_cast<DataPath*>(currmod)){
		for(string s : dp->accesible_memvars){
			supp_pointers.insert(s);
		}
	}

	if(CGRA* cgra_ins = dynamic_cast<CGRA*>(currmod)){
		for(Module* submod : cgra_ins->subModArr[0]){
			GetAllSupportedOPs(submod,supp_ops,supp_pointers);
		}
	}
	else{
		for(Module* submod : currmod->subModules){
			GetAllSupportedOPs(submod,supp_ops,supp_pointers);
		}
	}

}

bool CGRAXMLCompile::PathFinderMapper::Check_DFG_CGRA_Compatibility(){

	unordered_set<string> all_supp_ops;
	unordered_set<string> all_supp_pointers;

	GetAllSupportedOPs(cgra,all_supp_ops,all_supp_pointers);
	unordered_set<string> base_pointers;

	std::stringstream output_ss;
	output_ss << "all supported pointers : \n";
	for(string ptr : all_supp_pointers){
		output_ss << "\t" << ptr << "\n";
	}

	output_ss << "all required pointers : \n";
	for(auto it = dfg->pointer_sizes.begin(); it != dfg->pointer_sizes.end(); it++){
		output_ss << "\t" << it->first << ",size = " << it->second << "\n";
	}

	for(DFGNode& node : dfg->nodeList){
		string op = node.op;
		if(all_supp_ops.find(op) == all_supp_ops.end()){
			output_ss << "op=" << op << " is not supported in this CGRA, exiting....\n";
			exit(EXIT_FAILURE);
			return false;
		}
	}

	if(cgra->is_spm_modelled){
		for(auto it = dfg->ldst_pointer_sizes.begin(); it != dfg->ldst_pointer_sizes.end(); it++){
			string pointer = it->first;
			if(all_supp_pointers.find(pointer) == all_supp_pointers.end()){
				output_ss << "pointer=" << pointer << " is not present in the CGRA, exiting....\n";
				exit(EXIT_FAILURE);
				return false;
			}
		}
	}
	else{
		output_ss << "SPMs are not modelled, therefore ignoring supported pointers check.\n";
	}
	LOG(ARCH)<<output_ss.str();

	return true;
}

void CGRAXMLCompile::PathFinderMapper::UpdateVariableBaseAddr(){

	assert(cgra);
	assert(dfg);

	// unordered_map<Module*,int> spm_addr;
	// for(auto it = cgra->Variable2SPM.begin(); it != cgra->Variable2SPM.end(); it++){
	// 	string var = it->first;
	// 	Module* spm = it->second;

	// 	if(spm_addr.find(spm) == spm_addr.end()){
	// 		spm_addr[spm] = 0;
	// 	}

	// 	int size = dfg->pointer_sizes[var];
	// 	cout << "UpdateVariableBaseAddr :: var = " << var << ", spm = " << spm->getFullName() << ", base_addr = " << spm_addr[spm] << "\n";
	// 	cgra->Variable2SPMAddr[var] = spm_addr[spm];

	// 	spm_addr[spm] = spm_addr[spm] + size;
	// }


	for(DFGNode& node : dfg->nodeList){
		if(node.gep_offset != -1){
			assert(!node.base_pointer_name.empty());
			LOG(MAPPING) << "base_pointer name = " << node.base_pointer_name << "\n";
			assert(cgra->Variable2SPMAddr.find(node.base_pointer_name) != cgra->Variable2SPMAddr.end());
			node.constant = node.gep_offset + cgra->Variable2SPMAddr[node.base_pointer_name];
		}
		else if(node.op.find("OLOAD") != string::npos || node.op.find("OSTORE") != string::npos){
			//for outer loop load and stores, set the constant to the base address
			assert(!node.base_pointer_name.empty());
			assert(cgra->Variable2SPMAddr.find(node.base_pointer_name) != cgra->Variable2SPMAddr.end());
			node.constant = cgra->Variable2SPMAddr[node.base_pointer_name];
		}
	}
	// exit(EXIT_SUCCESS);
}

void CGRAXMLCompile::PathFinderMapper::printHyCUBEBinary(CGRA* cgra) {
	//maybe using 1D vector of InsFarr. And use (x,y,t) index

	std::vector<InsFormat> InsFArr;
	
	int max_index = (cgra->get_t_max() + 1) * cgra->get_x_max() * cgra->get_y_max();
	InsFArr.reserve(max_index + cgra->get_x_max() * cgra->get_y_max());
	for(int i = 0; i < max_index; i++){
		InsFArr.push_back(InsFormat{});
	}
	//  (cgra->get_t_max()+1,
	// 		std::vector<std::vector<InsFormat>>(cgra->get_y_max(),
	// 				std::vector<InsFormat>(cgra->get_x_max())
	// 		)
	// );
	// for(int t = 0; t < cgra->get_t_max(); t++){
	// 	std::vector<std::vector<InsFormat>> temp_y(cgra->get_y_max());
	// 	for(int y = 0; y < cgra->get_y_max(); y++){
	// 		std::vector<InsFormat> temp_x(cgra->get_x_max());
	// 		temp_y[y] = temp_x;
	// 	}
		
	// 	InsFArr[t] = temp_y;
	// }
	// InsFArr.resize(cgra->get_t_max());
	for (int t = 0; t < cgra->get_t_max(); ++t) {
		vector<PE *> peList = this->cgra->getSpatialPEList(t);
		//	for (int y = 0; y < cgra->get_y_max(); ++y) {
			//		for (int x = 0; x < cgra->get_x_max(); ++x) {
				int iter=0;
				for (PE *pe : peList)
				{

					Port* northo = pe->getOutPort("NORTH_O"); assert(northo);
					Port* easto = pe->getOutPort("EAST_O"); assert(easto);
					Port* westo = pe->getOutPort("WEST_O"); assert(westo);
					Port* southo = pe->getOutPort("SOUTH_O"); assert(southo);

					DFGNode* north_o_node = northo->getNode();
					DFGNode* east_o_node = easto->getNode();
					DFGNode* west_o_node = westo->getNode();
					DFGNode* south_o_node = southo->getNode();

					//RegFile* RFT = static_cast<RegFile*>(pe->getSubMod("RF0")); assert(RFT);
					FU* fu = static_cast<FU*>(pe->getSubMod("FU0")); assert(fu);
					DataPath* dp = static_cast<DataPath*>(fu->getSubMod("DP0")); assert(dp);

					DFGNode* currentMappedOP = dp->getMappedNode();
					//}

					int prev_t;
					int X = 0;
					int Y = 0;
					X = pe->X;
					Y = pe->Y;
					prev_t = (t + 2*cgra->get_t_max() - 1)%cgra->get_t_max();
					vector<PE *> prevPEList = this->cgra->getSpatialPEList(prev_t);
					//PE* prevPE = cgra->PEArr[prev_t][y][x];
					PE* prevPE = prevPEList.at(iter);
					FU* prevFU = static_cast<FU*>(prevPE->getSubMod("FU0")); assert(prevFU);
					DataPath* prevDP = static_cast<DataPath*>(prevFU->getSubMod("DP0"));
					DFGNode* mappedOP = prevDP->getMappedNode();


					iter++;
					//if(!north_o_node->op.empty())
					//Port* northcon = [northo];
					Module* mod =  westo->getMod();
					DataPath *mod_dp = static_cast<DataPath *>(mod);
					//				Port* i1_ip = fu->getInPort("DP0_I1"); assert(i1_ip);
					//				Port* i2_ip = fu->getInPort("DP0_I2"); assert(i2_ip);
					//				Port* p_ip = fu->getInPort("DP0_P"); assert(p_ip);

					Port* i1_ip = dp->getInPort("I1"); assert(i1_ip);
					Port* i2_ip = dp->getInPort("I2"); assert(i2_ip);
					Port* p_ip = dp->getInPort("P"); assert(p_ip);

					InsFormat insF;
					//PE* prevPE = pe;

					//XBar
					if(north_o_node){
						//	Port* In_n = mod->getJSONPort("NORTH_XBARI",true);
						//Port* In_n = pe->getInPort("NORTH_I");
						if(north_o_node == pe->getInternalPort("NORTH_XBARI")->getNode() &&
								northo->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
							insF.northo = "011";
						}
						else if(north_o_node == pe->getInternalPort("EAST_XBARI")->getNode() &&
								northo->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
							insF.northo = "000";
						}
						else if(north_o_node == pe->getInternalPort("WEST_XBARI")->getNode() &&
								northo->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
							insF.northo = "010";
						}
						else if(north_o_node == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
								northo->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
							insF.northo = "001";
						}
						else if(north_o_node == pe->getSingleRegPort("TREG_RI")->getNode() &&
								northo->getLat() == pe->getSingleRegPort("TREG_RI")->getLat()){
							insF.northo = "101";
						}

						else if(north_o_node == fu->getOutPort("DP0_T")->getNode() && northo->getLat() == fu->getOutPort("DP0_T")->getLat()){
							insF.northo = "100";
						}
						else{
							LOG(ROUTE) << "Port : " << northo->getFullName() << ",node = " << northo->getNode()->idx << ", source not found!\n";
							assert(false);
							insF.northo = "111";
						}
					}


					else{
						insF.northo = "111";
					}

					if(east_o_node){
						if(east_o_node == pe->getInternalPort("NORTH_XBARI")->getNode() &&
								easto->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
							insF.easto = "011";
						}
						else if(east_o_node == pe->getInternalPort("EAST_XBARI")->getNode() &&
								easto->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
							insF.easto = "000";
						}
						else if(east_o_node == pe->getInternalPort("WEST_XBARI")->getNode() &&
								easto->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
							insF.easto = "010";
						}
						else if(east_o_node == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
								easto->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
							insF.easto = "001";
						}
						else if(east_o_node == pe->getSingleRegPort("TREG_RI")->getNode() &&
								easto->getLat() == pe->getSingleRegPort("TREG_RI")->getLat()){
							insF.easto = "101";
						}
						else if(east_o_node == fu->getOutPort("DP0_T")->getNode() && easto->getLat() == fu->getOutPort("DP0_T")->getLat()){
							insF.easto = "100";
						}
						else{
							LOG(ROUTE) << "Port : " << easto->getFullName() << ",node = " << easto->getNode()->idx << ", source not found!\n";
							assert(false);
							insF.easto = "111";
						}
					}
					else{
						insF.easto = "111";
					}

					if(west_o_node){
						if(west_o_node == pe->getInternalPort("NORTH_XBARI")->getNode() &&
								westo->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
							insF.westo = "011";
						}
						else if(west_o_node == pe->getInternalPort("EAST_XBARI")->getNode() &&
								westo->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
							insF.westo = "000";
						}
						else if(west_o_node == pe->getInternalPort("WEST_XBARI")->getNode() &&
								westo->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
							insF.westo = "010";
						}
						else if(west_o_node == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
								westo->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
							insF.westo = "001";
						}
						else if(west_o_node ==  pe->getSingleRegPort("TREG_RI")->getNode() &&
								westo->getLat() ==  pe->getSingleRegPort("TREG_RI")->getLat()){
							insF.westo = "101";
						}

						else if(west_o_node == fu->getOutPort("DP0_T")->getNode() && westo->getLat() == fu->getOutPort("DP0_T")->getLat()){
							insF.westo = "100";
						}
						else{
							LOG(ROUTE) << "Port : " << westo->getFullName() << ",node = " << westo->getNode()->idx << ", source not found!\n";
							assert(false);
							insF.westo = "111";
						}
					}
					else{
						insF.westo = "111";
					}

					if(south_o_node){
						if(south_o_node == pe->getInternalPort("NORTH_XBARI")->getNode() &&
								southo->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
							insF.southo = "011";
						}
						else if(south_o_node == pe->getInternalPort("EAST_XBARI")->getNode() &&
								southo->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
							insF.southo = "000";
						}
						else if(south_o_node == pe->getInternalPort("WEST_XBARI")->getNode() &&
								southo->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
							insF.southo = "010";
						}
						else if(south_o_node == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
								southo->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
							insF.southo = "001";
						}
						else if(south_o_node == pe->getSingleRegPort("TREG_RI")->getNode() &&
								southo->getLat() == pe->getSingleRegPort("TREG_RI")->getLat()){
							insF.southo = "101";
						}
						else if(south_o_node == fu->getOutPort("DP0_T")->getNode() && southo->getLat() == fu->getOutPort("DP0_T")->getLat()){
							insF.southo = "100";
						}
						else{
							LOG(ROUTE) << "Port : " << southo->getFullName() << ",node = " << southo->getNode()->idx << ", source not found!\n";
							assert(false);
							insF.southo = "111";
						}
					}
					else{
						insF.southo = "111";
					}


					if(p_ip->getNode()){
						if(p_ip->getNode() == pe->getInternalPort("NORTH_XBARI")->getNode() &&
								p_ip->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
							insF.alu_p = "011";
						}
						else if(p_ip->getNode() == pe->getInternalPort("EAST_XBARI")->getNode() &&
								p_ip->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
							insF.alu_p = "000";
						}
						else if(p_ip->getNode() == pe->getInternalPort("WEST_XBARI")->getNode() &&
								p_ip->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
							insF.alu_p = "010";
						}
						else if(p_ip->getNode() == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
								p_ip->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
							insF.alu_p = "001";
						}
						else if(p_ip->getNode() == pe->getSingleRegPort("TREG_RI")->getNode() &&
								p_ip->getLat() == pe->getSingleRegPort("TREG_RI")->getLat()){
							insF.alu_p = "101";
						}
						else if(p_ip->getNode() == fu->getOutPort("DP0_T")->getNode() && p_ip->getLat() == fu->getOutPort("DP0_T")->getLat()){
							insF.alu_p = "100";
						}
						else if(p_ip->getNode()  == dp->getOutPort("T")->getNode() && p_ip->getLat() == dp->getOutPort("T")->getLat()){
							insF.alu_p = "100";
						}
						else{
							LOG(ROUTE) << "Port : " << p_ip->getFullName() << ",node = " << p_ip->getNode()->idx << ", source not found!\n";
							assert(false);
							insF.alu_p = "111";
						}
					}
					else{
						insF.alu_p = "111";
					}

					if(i1_ip->getNode()){
						if(i1_ip->getNode() == pe->getInternalPort("NORTH_XBARI")->getNode() &&
								i1_ip->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
							insF.alu_i1 = "011";
							if(currentMappedOP &&currentMappedOP->type_i1i2){
								insF.alu_i2 = "011";
							}
						}
						else if(i1_ip->getNode() == pe->getInternalPort("EAST_XBARI")->getNode() &&
								i1_ip->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
							insF.alu_i1 = "000";
							if(currentMappedOP && currentMappedOP->type_i1i2){
								insF.alu_i2 = "000";
							}
						}
						else if(i1_ip->getNode() == pe->getInternalPort("WEST_XBARI")->getNode() &&
								i1_ip->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
							insF.alu_i1 = "010";
							if(currentMappedOP && currentMappedOP->type_i1i2){
								insF.alu_i2 = "010";
							}
						}
						else if(i1_ip->getNode() == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
								i1_ip->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
							insF.alu_i1 = "001";
							if(currentMappedOP && currentMappedOP->type_i1i2){
								insF.alu_i2 = "001";
							}
						}
						else if(i1_ip->getNode() == pe->getSingleRegPort("TREG_RI")->getNode() &&
								i1_ip->getLat() == pe->getSingleRegPort("TREG_RI")->getLat()){
							insF.alu_i1 = "101";
							if(currentMappedOP && currentMappedOP->type_i1i2){
								insF.alu_i2 = "101";
							}
						}
						else if(i1_ip->getNode() == fu->getOutPort("DP0_T")->getNode() && i1_ip->getLat() == fu->getOutPort("DP0_T")->getLat()){
							insF.alu_i1 = "100";
							if(currentMappedOP && currentMappedOP->type_i1i2){
								insF.alu_i2 = "100";
							}
						}
						//THILINI:: check with RTl for correct config
						//					else if(i1_ip->getNode() == fu->getInPort("DP0_I1")->getNode() && i1_ip->getLat() == fu->getInPort("DP0_I1")->getLat()){
						//						insF.alu_i1 = "110";
						//					}

						else if(i1_ip->getNode() == dp->getOutPort("T")->getNode() && i1_ip->getLat() == dp->getOutPort("T")->getLat()){
							insF.alu_i1 = "100";
							if(currentMappedOP && currentMappedOP->type_i1i2){
								insF.alu_i2 = "100";
							}
						}
						else{
							LOG(ROUTE) << "Port : " << i1_ip->getFullName() << ",node = " << i1_ip->getNode()->idx << ", source not found!\n";
							assert(false);
							insF.alu_i1 = "111";
							if(currentMappedOP && currentMappedOP->type_i1i2){
								insF.alu_i2 = "111";
							}
						}
					}
					else{
						insF.alu_i1 = "111";
					}


					if(!(currentMappedOP && currentMappedOP->type_i1i2)){
					if(i2_ip->getNode()){
						if(i2_ip->getNode() == pe->getInternalPort("NORTH_XBARI")->getNode() &&
								i2_ip->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
							insF.alu_i2 = "011";
						}
						else if(i2_ip->getNode() == pe->getInternalPort("EAST_XBARI")->getNode() &&
								i2_ip->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
							insF.alu_i2 = "000";
						}
						else if(i2_ip->getNode() == pe->getInternalPort("WEST_XBARI")->getNode() &&
								i2_ip->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
							insF.alu_i2 = "010";
						}
						else if(i2_ip->getNode() == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
								i2_ip->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
							insF.alu_i2 = "001";
						}
						else if(i2_ip->getNode() == pe->getSingleRegPort("TREG_RI")->getNode() &&
								i2_ip->getLat() == pe->getSingleRegPort("TREG_RI")->getLat()){
							insF.alu_i2 = "101";
						}
						else if(i2_ip->getNode() == fu->getOutPort("DP0_T")->getNode() &&
								i2_ip->getLat() == fu->getOutPort("DP0_T")->getLat()){
							insF.alu_i2 = "100";
						}
						//THILINI:: check with RTl for correct config
						//					else if(i2_ip->getNode() == fu->getInPort("DP0_I2")->getNode() && i2_ip->getLat() == fu->getInPort("DP0_I2")->getLat()){
						//						insF.alu_i2 = "110";
						//					}
						else if(i2_ip->getNode() == dp->getOutPort("T")->getNode() && i2_ip->getLat() == dp->getOutPort("T")->getLat()){
							insF.alu_i2 = "100";
						}
						else{
							LOG(ROUTE) << "Port : " << i2_ip->getFullName() << ",node = " << i2_ip->getNode()->idx << ", source not found!\n";
							assert(false);
							insF.alu_i2 = "111";
						}
					}
					else{
						insF.alu_i2 = "111";
					}
					}

					//TREG WE
					if( pe->getSingleRegPort("TREG_RO")->getNode() &&
							fu->getOutPort("DP0_T")->getNode() &&
							pe->getSingleRegPort("TREG_RO")->getNode() == fu->getOutPort("DP0_T")->getNode() &&
							pe->getSingleRegPort("TREG_RO")->getLat() == fu->getOutPort("DP0_T")->getLat() ){
						insF.treg_we = "1";
					}
					else{
						insF.treg_we = "0";
					}

					// Register write enables

					Port* northi = pe->getInPort("NORTH_I"); assert(northi);
					Port* easti = pe->getInPort("EAST_I"); assert(easti);
					Port* westi = pe->getInPort("WEST_I"); assert(westi);
					Port* southi = pe->getInPort("SOUTH_I"); assert(southi);

					//				RegFile* RF0 = static_cast<RegFile*>(pe->getSubMod("RF0"));
					//				RegFile* RF1 = static_cast<RegFile*>(pe->getSubMod("RF1"));
					//				RegFile* RF2 = static_cast<RegFile*>(pe->getSubMod("RF2"));
					//				RegFile* RF3 = static_cast<RegFile*>(pe->getSubMod("RF3"));


					if(pe->getSingleRegPort("NR_RO")->getNode() &&
							northi->getNode() &&
							pe->getSingleRegPort("NR_RO")->getNode() == northi->getNode() &&
							pe->getSingleRegPort("NR_RO")->getLat() == northi->getLat()){
						insF.north_reg_we = "1";
					}
					else{
						insF.north_reg_we = "0";
					}
					//THILINI:: check with RTL
					/*		if(RF0->getInPort("WP1")->getNode() &&
				   northi->getNode() &&
				   RF0->getInPort("WP1")->getNode() == northi->getNode()){
					insF.north_reg_we = "1";
				}
				else{
					insF.north_reg_we = "0";
				}*/

					/*THILINI:: There are WP1 port as wess(two port RF) how to handle that??*/

					if(pe->getSingleRegPort("ER_RO")->getNode() &&
							easti->getNode() &&
							pe->getSingleRegPort("ER_RO")->getNode() == easti->getNode() &&
							pe->getSingleRegPort("ER_RO")->getLat() == easti->getLat()){
						insF.east_reg_we = "1";
					}
					else{
						insF.east_reg_we = "0";
					}

					if(pe->getSingleRegPort("WR_RO")->getNode() &&
							westi->getNode() &&
							pe->getSingleRegPort("WR_RO")->getNode() == westi->getNode() &&
							pe->getSingleRegPort("WR_RO")->getLat() == westi->getLat()){
						insF.west_reg_we = "1";
					}
					else{
						insF.west_reg_we = "0";
					}

					if(pe->getSingleRegPort("SR_RO")->getNode() &&
							southi->getNode() &&
							pe->getSingleRegPort("SR_RO")->getNode() == southi->getNode() &&
							pe->getSingleRegPort("SR_RO")->getLat() == southi->getLat()){
						insF.south_reg_we = "1";
					}
					else{
						insF.south_reg_we = "0";
					}


					//setting bypass bits
					DFGNode* northi_node = northi->getNode();
					DFGNode* easti_node = easti->getNode();
					DFGNode* westi_node = westi->getNode();
					DFGNode* southi_node = southi->getNode();


					if(northi_node &&
							northi_node == pe->getInternalPort("NORTH_XBARI")->getNode() && northi->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()){
						if(pe->getSingleRegPort("NR_RI")->getNode()){
							//LOG(ROUTE) << "pe=" << pe->getName() << ",node=" << pe->getSingleRegPort("NR_RI")->getNode()->idx << ",portnode=" << northi_node->idx << "\n";
							assert(!(pe->getSingleRegPort("NR_RI")->getNode() == pe->getInternalPort("NORTH_XBARI")->getNode() &&
									pe->getSingleRegPort("NR_RI")->getLat() == pe->getInternalPort("NORTH_XBARI")->getLat()));
						}
						insF.north_reg_bypass = "0";
					}
					else{
						insF.north_reg_bypass = "1";
					}

					if(easti_node &&
							easti_node == pe->getInternalPort("EAST_XBARI")->getNode() && easti->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()){
						if(pe->getSingleRegPort("ER_RI")->getNode()){
							//LOG(ROUTE) << "pe=" << pe->getName() << ",node=" << pe->getSingleRegPort("ER_RI")->getNode()->idx << ",portnode=" << easti_node->idx << "\n";
							assert(!(pe->getSingleRegPort("ER_RI")->getNode() == pe->getInternalPort("EAST_XBARI")->getNode() &&
									pe->getSingleRegPort("ER_RI")->getLat() == pe->getInternalPort("EAST_XBARI")->getLat()));
						}
						insF.east_reg_bypass = "0";
					}
					else{
						insF.east_reg_bypass = "1";
					}

					if(westi_node &&
							westi_node == pe->getInternalPort("WEST_XBARI")->getNode() && westi->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()){
						if(pe->getSingleRegPort("WR_RI")->getNode()){
							//LOG(ROUTE) << "pe=" << pe->getName() << ",node=" << pe->getSingleRegPort("WR_RI")->getNode()->idx << ",portnode=" << westi_node->idx << "\n";
							assert(!(pe->getSingleRegPort("WR_RI")->getNode() == pe->getInternalPort("WEST_XBARI")->getNode() &&
									pe->getSingleRegPort("WR_RI")->getLat() == pe->getInternalPort("WEST_XBARI")->getLat()));
						}
						insF.west_reg_bypass = "0";
					}
					else{
						insF.west_reg_bypass = "1";
					}

					if(southi_node &&
							southi_node == pe->getInternalPort("SOUTH_XBARI")->getNode() && southi->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()){
						if(pe->getSingleRegPort("SR_RI")->getNode()){
							//LOG(ROUTE) << "pe=" << pe->getName() << ",node=" << pe->getSingleRegPort("SR_RI")->getNode()->idx << ",portnode=" << southi_node->idx << "\n";
							assert(!(pe->getSingleRegPort("SR_RI")->getNode() == pe->getInternalPort("SOUTH_XBARI")->getNode() &&
									pe->getSingleRegPort("SR_RI")->getLat() == pe->getInternalPort("SOUTH_XBARI")->getLat()));
						}
						insF.south_reg_bypass = "0";
					}
					else{
						insF.south_reg_bypass = "1";
					}



					if(mappedOP){
						insF.opcode = mappedOP->getBinaryString();
						if(mappedOP->npb){
							insF.negated_predicate = "1";
						}
					}
					else{
						insF.opcode = "00000";
					}

					if(mappedOP && mappedOP->hasConst){
						insF.constant_valid = "1";
						insF.constant = mappedOP->get27bitConstantBinaryString();
					}else if(insF.opcode == "00000"){
						// if nop, select constant 1 to enable power gating.
					    insF.constant_valid = "1";
						insF.constant = "000000000000000000000000001";

					}
					else{
						insF.constant_valid = "0";
						//					insF.constant = "123456789012345678901234567";
						insF.constant = "000000000000000000000000000";
					}

					if( mappedOP && mappedOP->npb){
						insF.negated_predicate = "1";
						//					assert(false);
					}
					else{
						insF.negated_predicate = "0";
					}
					if (getenv("EMITDBG")) { std::cout << "EMITDBG node=" << (currentMappedOP ? currentMappedOP->idx : -1) << " pe=(" << X << "," << Y << ") t=" << t << " i1=" << ((i1_ip && i1_ip->getNode()) ? i1_ip->getNode()->idx : -1) << " i2=" << ((i2_ip && i2_ip->getNode()) ? i2_ip->getNode()->idx : -1) << " p=" << ((p_ip && p_ip->getNode()) ? p_ip->getNode()->idx : -1) << " alu_i1=" << insF.alu_i1 << " alu_i2=" << insF.alu_i2 << " alu_p=" << insF.alu_p << " opcode=" << insF.opcode << " i1i2=" << ((currentMappedOP && currentMappedOP->type_i1i2) ? 1 : 0) << std::endl; } // EMITDBG
					InsFArr[getIndexOfBin(t+1, Y, X)] = insF;
 					// InsFArr[t+1][Y][X] = insF;

					//		}
					//	}
				}
	}


	for (int t = 0; t < this->cgra->get_t_max(); ++t)
	{
		// the code to count continuous nop
		vector<PE *> PEList = this->cgra->getSpatialPEList(t);
		
		for (PE *currPE : PEList)
		{
			int x = currPE->X;
			int y = currPE->Y;	
			
			InsFormat & tempIns  = InsFArr[getIndexOfBin(t,y,x)];
			if(tempIns.opcode != "00000"){
				continue;
			}

			int nop_count  = 1;
			int temp_t = t + 1;
			while( temp_t <=  cgra->get_t_max()){
				if(InsFArr[getIndexOfBin(temp_t, y ,x)].opcode == "00000"){
					nop_count++;
					temp_t++;
				}else{
					break;
				}
			}
			tempIns.constant = std::bitset<27>(nop_count).to_string();;
		}
	}
	// Start loop execution at MRRG phase t_op=0 (PC=2 when II>1, PC=1 when II==1)
	// because InsFArr[t+1] executes mappedOP of prev_t=(t-1) mod II. Starting at
	// PC=1 runs t_op=II-1 first, firing root nodes at lat=II-1 (e.g. LOADB loopstart)
	// ahead of earlier roots (e.g. OLOAD at lat<II-1) on cold start.
	int ii = cgra->get_t_max();
	int start_pc = (ii > 1) ? 2 : 1;
	int prev_pc = (start_pc == 1) ? ii : (start_pc - 1);
	InsFormat jumpl;
	jumpl.negated_predicate = "0";
	jumpl.constant_valid = "1";
	jumpl.constant = "000000000000" + std::bitset<5>(start_pc).to_string() + std::bitset<5>(ii).to_string() + std::bitset<5>(1).to_string();
	assert(jumpl.constant.size() == 27);
	jumpl.opcode = "11110";
	jumpl.north_reg_we = "0";
	jumpl.east_reg_we = "0";
	jumpl.west_reg_we = "0";
	jumpl.south_reg_we = "0";
	jumpl.treg_we = "0";
	jumpl.north_reg_bypass = "0";
	jumpl.east_reg_bypass = "0";
	jumpl.west_reg_bypass = "0";
	jumpl.south_reg_bypass = "0";
	jumpl.alu_p = "111";
	jumpl.alu_i1 = "111";
	jumpl.alu_i2 = "111";
	jumpl.northo = "111";
	jumpl.easto = "111";
	jumpl.westo = "111";
	jumpl.southo = "111";
	//cout << "THILINI2  " <<  cgra->get_t_max() << "\n" ;

	int x;
	int y;
	vector<PE *> peList = this->cgra->getSpatialPEList(0);
	for (PE *pe : peList)
	{
		//for (int y = 0; y < Y; ++y) {
		//	for (int x = 0; x < X; ++x) {
		x = pe->X;
		y = pe->Y;
		
		jumpl.alu_p = InsFArr[getIndexOfBin(prev_pc, y, x)].alu_p;
		jumpl.alu_i1 = InsFArr[getIndexOfBin(prev_pc, y, x)].alu_i1;
		jumpl.alu_i2 = InsFArr[getIndexOfBin(prev_pc, y, x)].alu_i2;
		jumpl.northo = InsFArr[getIndexOfBin(prev_pc, y, x)].northo;
		jumpl.easto = InsFArr[getIndexOfBin(prev_pc, y, x)].easto;
		jumpl.westo = InsFArr[getIndexOfBin(prev_pc, y, x)].westo;
		jumpl.southo = InsFArr[getIndexOfBin(prev_pc, y, x)].southo;
		///cout << "THILINI::" << jumpl.alu_p << jumpl.alu_i1 << jumpl.alu_i2 << "\n";
		InsFArr[getIndexOfBin(0, y, x)] = jumpl;
		// InsFArr[0][y][x] = jumpl;
	}

	//std::string binFName = fNameLog1 + cgra->peType + "_DP" + std::to_string(this->cgra->numberofDPs)  + "_XDim=" + std::to_string(this->cgra->get_x_max()) + "_YDim=" + std::to_string(this->cgra->get_y_max()) + "_II=" + std::to_string(cgra->get_t_max()) + "_MTP=" + std::to_string(enableMutexPaths) + "_binary.bin";
	//printBinFile(InsFArr,binFName,cgra);
	//cout << "THILINI3  " <<  cgra->get_y_max() << "\n" ;
	std::string binFName = fNameLog1 + cgra->peType + "_DP" + std::to_string(this->cgra->numberofDPs)  + "_XDim=" + std::to_string(this->cgra->get_x_max()) + "_YDim=" + std::to_string(this->cgra->get_y_max()) + "_II=" + std::to_string(cgra->get_t_max()) + "_MTP=" + std::to_string(enableMutexPaths) + "_binary.bin";
	printBinFile(InsFArr,binFName,cgra);



}


void CGRAXMLCompile::PathFinderMapper::printBinFile(
		const std::vector<InsFormat >& insFArr,
		std::string fName, CGRA* cgra) {

	std::ofstream binFile(fName.c_str());
	int t_max = cgra->get_t_max() + 1;
	int y_max = cgra->get_y_max();
	int x_max = cgra->get_x_max();
	//int y_max = 4;
	//int x_max = 4;
	binFile << "NPB,CONSTVALID,CONST,OPCODE,REGWEN,TREGWEN,REGBYPASS,PRED,OP1,OP2,NORTH,WEST,SOUTH,EAST\n";
	//JUMPL Header
	//cout << x_max << y_max << "\n";
	//cout << "THILINI  " <<  cgra->get_y_max() << "\n" ;

	for(int y = 0 ; y < y_max ; y++){
		for(int x = 0 ; x < x_max ; x++){

		}
	}



	for(int t = 0 ; t < t_max ; t++){
		binFile << t << "\n";
		for(int y = 0 ; y < y_max ; y++){
			for(int x = 0 ; x < x_max ; x++){

				binFile << "Y=" << y << " X=" << x << ",";
				binFile << insFArr[getIndexOfBin(t, y, x)].negated_predicate;
				binFile << insFArr[getIndexOfBin(t, y, x)].constant_valid;
				binFile << insFArr[getIndexOfBin(t, y, x)].constant;
				binFile << insFArr[getIndexOfBin(t, y, x)].opcode;
				binFile << insFArr[getIndexOfBin(t, y, x)].north_reg_we;
				binFile << insFArr[getIndexOfBin(t, y, x)].west_reg_we;
				binFile << insFArr[getIndexOfBin(t, y, x)].south_reg_we;
				binFile << insFArr[getIndexOfBin(t, y, x)].east_reg_we;
				binFile << insFArr[getIndexOfBin(t, y, x)].treg_we;
				binFile << insFArr[getIndexOfBin(t, y, x)].south_reg_bypass;
				binFile << insFArr[getIndexOfBin(t, y, x)].north_reg_bypass;
				binFile << insFArr[getIndexOfBin(t, y, x)].west_reg_bypass;
				binFile << insFArr[getIndexOfBin(t, y, x)].east_reg_bypass;

				binFile << insFArr[getIndexOfBin(t, y, x)].alu_p;
				binFile << insFArr[getIndexOfBin(t, y, x)].alu_i2;
				binFile << insFArr[getIndexOfBin(t, y, x)].alu_i1;
				binFile << insFArr[getIndexOfBin(t, y, x)].northo;
				binFile << insFArr[getIndexOfBin(t, y, x)].westo;
				binFile << insFArr[getIndexOfBin(t, y, x)].southo;
				binFile << insFArr[getIndexOfBin(t, y, x)].easto;

				binFile << "\n";
			}
		}
		binFile << "\n";
	}


	binFile.close();
}
