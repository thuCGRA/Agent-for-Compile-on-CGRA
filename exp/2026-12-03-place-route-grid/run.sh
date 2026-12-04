#!/usr/bin/env bash
# Reproduce the archived run. This rebuilds binaries and regenerates the 22 inputs.
set -euo pipefail
cd "$(dirname "$0")/../.."
bash scripts/port_upstream.sh
bash scripts/build_split.sh
MEM_ORDER=1 bash scripts/cases_all.sh all22
# Run this once per kernel; independent kernels may run in parallel.
# .venv/bin/python tools/pipe/grid22.py run trmm --out runs/grid22 \
#   --time-limit 900 --ii-span 2 --threads 4 --seed 0
.venv/bin/python tools/pipe/grid22.py report --out runs/grid22
.venv/bin/python tools/pipe/grid22_pivot.py runs/grid22/table.csv \
  runs/grid22/pivot.md runs/grid22/table_wide.csv
