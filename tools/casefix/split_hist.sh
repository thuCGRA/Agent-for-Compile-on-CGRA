#!/usr/bin/env bash
# Why does a split run (placement handed over, routing done on its own) not
# always give the joint run's bitstream byte for byte?
#
# For each kernel: rerun the joint mapping with the split binary (it behaves
# like the stock one without pins) and let it print its placement (PLACEDUMP)
# and the congestion history it ended with (HISTDUMP).  Then route that
# placement on its own twice: once from a clean slate, once starting from the
# joint run's history (HISTLOAD).  The history is NOT placement information;
# loading it is an experiment, not a hand-over format.
#
#   split_hist.sh <out-dir> <kernel> [kernel ...]
# env: ROOT_CASES (runs/casefix/all22), BINDIR (runs/casefix/bin_split)
# output: one line per kernel on stdout and <out-dir>/table.csv
cd "$(dirname "$0")/../.." || exit 1
ROOT="$PWD"
CASES="${ROOT_CASES:-$ROOT/runs/casefix/all22}"
BIN="${BINDIR:-$ROOT/runs/casefix/bin_split}"
OUT="${1:?usage: split_hist.sh <out-dir> <kernel> ...}"; shift
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
[ -f "$OUT/table.csv" ] || echo "kernel,ii_joint,rounds_joint,joint_rerun_same,hist_ports,clean_ii,clean_rounds,clean_same,hist_ii,hist_rounds,hist_same" > "$OUT/table.csv"

rounds() { ls "$1" | sed -n 's/.*_Iter=\([0-9]*\)\.routeInfo\.log$/\1/p' | sort -n | tail -1 | awk '{print $1+1}'; }
iiof()   { grep -o 'Map Success with II = [0-9]*' "$1/map.log" | head -1 | grep -o '[0-9]*$'; }
same()   { local b; b="$(ls "$1"/*.bin 2>/dev/null | head -1)"; [ -n "$b" ] && cmp -s "$b" "$2" && echo yes || echo no; }

one() {
  local k="$1" src="$CASES/$1" w="$OUT/$1"
  read -r X Y _ _ < "$src/dims"
  local ref; ref="$(ls "$src"/m0/*.bin | head -1)"
  rm -rf "$w"; mkdir -p "$w/joint" "$w/clean" "$w/hist"
  for d in joint clean hist; do cp "$src/dfg.xml" "$src/arch.json" "$w/$d/"; done
  ( cd "$w/joint" && PLACEDUMP=1 HISTDUMP=1 timeout 3000 "$BIN/cgra_xml_mapper" -d dfg.xml -j arch.json \
      -x "$X" -y "$Y" -i 0 -t HyCUBE_4REG -m 0 > map.log 2>&1 )
  local ii; ii="$(iiof "$w/joint")"
  [ -n "$ii" ] || { echo "$k,,,joint rerun failed,,,,,,," | tee -a "$OUT/table.csv"; return; }
  { echo "# node x y t lat"; sed -n 's/^### PLACE //p' "$w/joint/map.log"; } > "$w/pins.txt"
  sed -n 's/^### HIST //p' "$w/joint/map.log" > "$w/hist.txt"
  ( cd "$w/clean" && timeout 900 "$BIN/cgra_xml_mapper" -d dfg.xml -j arch.json -x "$X" -y "$Y" -i "$ii" \
      -t HyCUBE_4REG -m 0 --pins ../pins.txt --pins_mode 7 > map.log 2>&1 )
  ( cd "$w/hist" && HISTLOAD="$w/hist.txt" timeout 900 "$BIN/cgra_xml_mapper" -d dfg.xml -j arch.json -x "$X" -y "$Y" -i "$ii" \
      -t HyCUBE_4REG -m 0 --pins ../pins.txt --pins_mode 7 > map.log 2>&1 )
  local jb; jb="$(ls "$w"/joint/*.bin | head -1)"
  echo "$k,$ii,$(rounds "$w/joint"),$(cmp -s "$jb" "$ref" && echo yes || echo no),$(wc -l < "$w/hist.txt"),$(iiof "$w/clean"),$(rounds "$w/clean"),$(same "$w/clean" "$jb"),$(iiof "$w/hist"),$(rounds "$w/hist"),$(same "$w/hist" "$jb")" | tee -a "$OUT/table.csv"
}

for k in "$@"; do one "$k" & while [ "$(jobs -r | wc -l)" -ge "${JOBS:-8}" ]; do sleep 1; done; done
wait
