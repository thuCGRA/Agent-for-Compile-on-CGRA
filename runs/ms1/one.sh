#!/bin/bash
# one.sh <kernel> <seed>      CP-SAT placement + MRRG routing at the native II, one seed
cd ~/acc-thu-ilp
export CP_SAT_SEED=$2 CP_SAT_THREADS=4 SA_SEED=$2 OMP_NUM_THREADS=1 SIMCAP=200000
.venv/bin/python tools/pipe/long_solve.py --kernel $1 --stage place-route --out runs/ms1 \
  --time-limit 900 --workers 4 --interleave 0 --tag s$2 > runs/ms1/logs/$1__s$2.log 2>&1
