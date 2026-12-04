import os
import sys
import json
import time
import subprocess

sys.path.insert(0, "tools/ilp")
from mrrg_router import solve as route_solve, build_specs
from ilp_mapper import parse_dfg

KERNELS = ["array_add", "mac"]
CONFIGS = [
    ("off", {}),
    ("outexcl", {"ILP_OUT_EXCL": "1"}),
    ("cols3", {"ILP_MIN_COLUMNS": "3"}),
    ("perpe3", {"ILP_MAX_PER_PE": "3"}),
    ("all", {"ILP_OUT_EXCL": "1", "ILP_MIN_COLUMNS": "3", "ILP_MAX_PER_PE": "3"}),
]

print("kernel\tconfig\tilp\txmax\tpes\thops\tcap1\tcap2")
for k in KERNELS:
    arch_raw = json.load(open("out/%s/arch.json" % k))
    arch = arch_raw.get("ARCH", arch_raw)
    dfg = parse_dfg("out/%s/dfg.xml" % k)
    for name, env in CONFIGS:
        pins_path = "/tmp/%s.%s.pins" % (k, name)
        e = dict(os.environ)
        e.update(env)
        e.update({"CP_SAT_THREADS": "1", "CP_SAT_SEED": "0"})
        cmd = [".venv/bin/python", "tools/ilp/ilp_mapper.py",
               "--dfg", "out/%s/dfg.xml" % k,
               "--arch", "out/%s/arch.json" % k,
               "--ii", "4", "--time-limit", "25", "-o", pins_path]
        p = subprocess.run(cmd, env=e, capture_output=True, text=True)
        lines = [l for l in (p.stdout or "").strip().splitlines()
                 if l.startswith("II = ") or l.startswith("no feasible")]
        stat = lines[-1] if lines else (p.stdout or p.stderr).strip()[-90:]
        if not os.path.isfile(pins_path):
            print("%s\t%s\tNO-PINS\t-\t-\t-\t-\t-\t%s" % (k, name, stat))
            continue
        pins = {}
        for ln in open(pins_path):
            ln = ln.split("#")[0].strip()
            if not ln:
                continue
            f = ln.split()
            pins[int(f[0])] = (int(f[1]), int(f[2]), int(f[3]))
        xmax = max(v[0] for v in pins.values())
        pes = len({(v[0], v[1]) for v in pins.values()})
        specs = build_specs(dfg, arch, pins, 4)
        hops = sum(s["min_hops"] for s in specs)
        out = [k, name, stat.replace("\t", " ")]
        os.environ["MRRG_CAP"] = "1"
        r1 = route_solve("out/%s/dfg.xml" % k, "out/%s/arch.json" % k,
                         pins, 4, slack=1, time_limit=25)
        os.environ["MRRG_CAP"] = "2"
        r2 = route_solve("out/%s/dfg.xml" % k, "out/%s/arch.json" % k,
                         pins, 4, slack=1, time_limit=25)
        print("%s\t%d\t%d\t%d\t%s\t%s\t%s" % (
            k, xmax, pes, hops, r1["status"], r2["status"],
            " | ".join(out[2:])) if False else
            "%s\t%s\t%s\t%d\t%d\t%d\t%s\t%s" % (
                k, name, stat.replace("\t", " "), xmax, pes, hops,
                r1["status"], r2["status"]))
        sys.stdout.flush()
