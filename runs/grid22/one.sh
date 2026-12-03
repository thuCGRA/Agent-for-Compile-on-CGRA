#!/bin/bash
# one.sh <kernel>: every placer x every router for one kernel
cd /home/sutong/acc-thu-ilp
.venv/bin/python tools/pipe/grid22.py run "$1" --out runs/grid22 \
  --time-limit 900 --ii-span 2 --threads 4 --seed 0 > runs/grid22/logs/$1.log 2>&1
