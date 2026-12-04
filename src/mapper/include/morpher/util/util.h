#include <morpher/util/argparse.h>
#include <morpher/dfg/DFG.h>
#include <morpher/arch/CGRA.h>
#include <morpher/arch/Module.h>
#include <morpher/arch/Port.h>


#include <iostream>
#include <chrono>
#include <math.h>
#include <set>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#pragma once

#ifndef MAPPER_UTIL_H_
#define MAPPER_UTIL_H_


struct lisa_arguments{
	bool lisa_eval_routing_priority = false;
	bool training = false;
	int max_training_iteration  = 5;
	std::string arch_name = "";
	std::string dfg_id = "none";
};

struct arguments
{
	string dfg_filename;
	int xdim = -1;
	int ydim = -1;
	string PEType;
	string json_file_name;
	int userII = 0;
	bool noMutexPaths=false;
	int backtracklimit = 0; // for PathFinderMapper, do not set this for a high number.  
	bool use_json = false;
	int ndps = 1;
	int maxiter = 30;  // for PathFinderMapper,
	int max_hops = 4;  // for HyCUBE
	int mapping_method = 0; // 0: PathFinderMapper, 1: SAMapper (SimulatedAnnealing),  HeuristicMapper will not be used
	int max_II = 32;
	std::string arch_name = "";
	lisa_arguments lisa_arg;
	// External placement. Method 3 reads evo's JSON pins (1 strict, 2 repair);
	// the PINHOOK path reads "idx x y t" text (0 off, 1/2/3/4, 6 inject, 7 pin-only).
	std::string pins_file = "";
	int pins_mode = 0;
	std::string report_file = "";
	int inject_busy = 0;         // INJECT_BUSY: occupancy check for the inject A*
	// ROUTEGUIDE: external routing corridors (see tools/ilp/routes_to_guide.py)
	std::string routes_file = "";
	std::string route_path_file = ""; // ROUTEPATH: exact (PE, phase) sequence per edge
	std::string port_path_file = ""; // PORTPATH: exact port chain per edge
};

inline arguments old_parse_arguments(int argn, char *argc[])
{
	arguments ret;

	int aflag = 0;
	int bflag = 0;
	char *cvalue = NULL;
	int index;
	int c;

	opterr = 0;

	while ((c = getopt(argn, argc, "d:x:y:t:j:i:eb:m:r:h:")) != -1)
		switch (c)
		{
		case 'd':
			ret.dfg_filename = string(optarg);
			break;
		case 'x':
			ret.xdim = atoi(optarg);
			break;
		case 'y':
			ret.ydim = atoi(optarg);
			break;
		case 't':
			ret.PEType = string(optarg);
			break;
		case 'n':
			ret.ndps = atoi(optarg);
			break;
		case 'j':
			ret.json_file_name = string(optarg);
			ret.use_json = true;
			break;
		case 'i':
			ret.userII = atoi(optarg);
			break;
		case 'e':
			ret.noMutexPaths = true;
			break;
		case 'b':
			ret.backtracklimit = atoi(optarg);
			break;
		case 'r':
			ret.maxiter = atoi(optarg);
		case 'm':
			ret.mapping_method = atoi(optarg);
			break;
		case 'h':
			ret.max_hops = atoi(optarg);
			break;
		case '?':
			if (optopt == 'c')
				fprintf(stderr, "Option -%c requires an argument.\n", optopt);
			else if (isprint(optopt))
				fprintf(stderr, "Unknown option `-%c'.\n", optopt);
			else
				fprintf(stderr,
						"Unknown option character `\\x%x'.\n",
						optopt);
		default:
			abort();
		}
		return ret;
};

inline arguments parse_arguments(int argn, char *argc[]){

	

	arguments ret;
	lisa_arguments lisa_arg ;

	d:x:y:t:j:i:eb:m:r:h:
	auto args = util::argparser("CGRA mapper argument parser.");
	args.set_program_name("mapper")
        .add_help_option()
        .add_option<int>("-x", "--xdim", "the x dimension of CGRA", -1)
		.add_option<int>("-y", "--ydim", "the x dimension of CGRA", -1)
		.add_option<std::string>("-j", "--json_arch", "architcture file in json", "")
		.add_option<std::string>("-d", "--dfg", "dfg file", "")
		.add_option<std::string>("-t", "--petype", "PE type", "")
		.add_option<int>("-i", "--ii", "initial II", 0)
		.add_option<int>("-m", "--mapping", "mapping method", 0)
		.add_option<int>("-n", "--datapath_number", "datapath_number", 1)
		.add_option<int>("-r", "--max_iter", "max iteration", 30)
		.add_option<int>("-h", "--hops", "hops for hycube", 4)
		.add_option<bool>("-e", "--noMutexPaths", "noMutexPaths", false)
		.add_option<int>("-b", "--backtrack_limit", "back track limit", 0)
		.add_option<int>("", "--max_II", "max II", 32)
		.add_option<std::string>("", "--arch_name", "architecture name", "")
		.add_option<bool>("", "--lisa_training", "lisa training", false)
		.add_option<std::string>("", "--pins", "placement pins (m3: JSON; PINHOOK: idx x y t text)", "")
		.add_option<int>("", "--pins_mode", "m3: 1 strict,2 repair; PINHOOK: 0 off,1 strict,2 spatial,3 prefer,4 repair,6 inject,7 pin-only", 0)
		.add_option<std::string>("", "--report", "machine readable result json", "")
		.add_option<std::string>("", "--dfg_id", "the dfg id used to generate training data", "none")
		.add_option<int>("", "--inject_busy", "inject A*: 0 ignore occupancy,1 same cycle,2 same phase", 0)
		.add_option<std::string>("", "--routes", "routing guide file (src dst max_hops n x y ...)", "")
		.add_option<std::string>("", "--port-path", "exact per-edge port chain (see tools/ilp/mrrg_router.py)", "")
		.add_option<std::string>("", "--route-path", "exact per-edge (PE, phase) sequence (see tools/ilp/routes_to_path.py)", "")
        .parse(argn, argc);

	ret.dfg_filename = args.get_option<std::string>("--dfg");
	ret.xdim = args.get_option<int>("--xdim");
	ret.ydim = args.get_option<int>("--ydim");
	ret.PEType = args.get_option<std::string>("--petype");
	ret.json_file_name = args.get_option<std::string>("--json_arch");
	ret.userII = args.get_option<int>("--ii");
	ret.noMutexPaths = args.get_option<bool>("--noMutexPaths");
	ret.backtracklimit = args.get_option<int>("--backtrack_limit");
	ret.ndps =  args.get_option<int>("--datapath_number");
	ret.maxiter = args.get_option<int>("--max_iter");
	ret.max_hops =  args.get_option<int>("--hops");
	ret.mapping_method = args.get_option<int>("--mapping");
	ret.max_II = args.get_option<int>("--max_II");
	ret.use_json = true;
	ret.arch_name = args.get_option<std::string>("--arch_name");
	lisa_arg.arch_name = args.get_option<std::string>("--arch_name");
	lisa_arg.training = args.get_option<bool>("--lisa_training");
	ret.pins_file = args.get_option<std::string>("--pins");
	ret.pins_mode = args.get_option<int>("--pins_mode");
	ret.report_file = args.get_option<std::string>("--report");
	lisa_arg.dfg_id = args.get_option<std::string>("--dfg_id");
	ret.inject_busy = args.get_option<int>("--inject_busy"); // INJECT_BUSY:
	ret.routes_file = args.get_option<std::string>("--routes");
	ret.route_path_file = args.get_option<std::string>("--route-path");	ret.port_path_file = args.get_option<std::string>("--port-path");

	ret.lisa_arg = lisa_arg;
	assert(ret.dfg_filename!= "");
	assert(ret.json_file_name!= "");
	args.print_as_ini(std::cout);

	return ret;

}




#endif /* LISAMAPPER_H_ */
