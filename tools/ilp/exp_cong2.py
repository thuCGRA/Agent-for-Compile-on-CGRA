import os
import sys
import json
import subprocess

sys.path.insert(0, "tools/ilp")
from mrrg_router import solve as route_solve, build_specs
from ilp_mapper import parse_dfg

KERNELS = sys.argv[1].split(",") if len(sys.argv) > 1 else ["array_add", "mac"]
CONFIGS = [
    ("cols3", {"ILP_MIN_COLUMNS": "3"}),
    ("cols3+pp3", {"ILP_MIN_COLUMNS": "3", "ILP_MAX_PER_PE": "3"}),
    ("pp2", {"ILP_MAX_PER_PE": "2"}),
    ("cols2+pp2", {"ILP_MIN_COLUMNS": "2", "ILP_MAX_PER_PE": "2"}),
    ("all", {"ILP_OUT_EXCL": "1", "ILP_MIN_COLUMNS": "3", "ILP_MAX_PER_PE": "3"}),
]

print("kernel\tconfig\txmax\tpes\thops\tcap1\tstat")
for k in KERNELS:
    arch_raw = json.load(open("out/%s/arch.json" % k))
    arch = arch_raw.get("ARCH", arch_raw)
    dfg = parse_dfg("out/%s/dfg.xml" % k)
    for name, env in CONFIGS:
        pins_path = "/tmp/%s.%s.pins" % (k, name)
        if os.path.exists(pins_path):
            os.unlink(pins_path)
        e = dict(os.environ)
        e.update(env)
        e.update({"CP_SAT_THREADS": "1", "CP_SAT_SEED": "0"})
        cmd = [".venv/bin/python", "tools/ilp/ilp_mapper.py",
               "--dfg", "out/%s/dfg.xml" % k,
               "--arch", "out/%s/arch.json" % k,
               "--ii", "4", "--time-limit", "25", "-o", pins_path]
        p = subprocess.run(cmd, env=e, capture_output=True, text=True)
        tail = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()
        stat = next((l for l in tail if l.startswith("II = ")), tail[-1] if tail else "no output")
        if not os.path.isfile(pins_path):
            print("%s\t%s\t-\t-\t-\t-\t%s" % (k, name, stat))
            sys.stdout.flush()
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
        hops = sum(s["min_hops"] for s in build_specs(dfg, arch, pins, 4))
        os.environ["MRRG_CAP"] = "1"
        r1 = route_solve("out/%s/dfg.xml" % k, "out/%s/arch.json" % k,
                         pins, 4, slack=1, time_limit=25)
        print("%s\t%s\t%d\t%d\t%d\t%s\t%s" % (
            k, name, xmax, pes, hops, r1["status"], stat.replace("\t", " ")))
        sys.stdout.flush()
