#!/usr/bin/env bash
# Run the native flow for one kernel in a scratch output root, so experiments never touch out/.
# usage: case_try.sh <tag> <kernel> [dims=4x4] [banks=2] [banksize=2048]
# env:   EXTRA_CFLAGS, MAPT (mapper timeout, s), NTR (traces to simulate, default 5)
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
tag=$1; k=$2; DIMS=${3:-4x4}; NB=${4:-2}; BS=${5:-2048}
export ACC_OUT="$ROOT/runs/casefix/$tag"
mkdir -p "$ACC_OUT"
for b in libdfggenPass.so cgra_xml_mapper hycube_simulator; do ln -sfn "${BINDIR:-$ROOT/out}/$b" "$ACC_OUT/$b"; done
W="$ACC_OUT/$k"; rm -rf "$W"
X=${DIMS%x*}; Y=${DIMS#*x}
if ! bash "$ROOT/scripts/gen_dfg.sh" "$k" "$NB" "$BS" > "$ACC_OUT/$k.dfg.log" 2>&1; then
  echo "[$k] DFG FAILED: $(grep -o 'Assertion.*' "$ACC_OUT/$k.dfg.log" | head -1)"; exit 2; fi
n=$(grep -c '<Node ' "$W/dfg.xml")
bash "$ROOT/scripts/inject_mem.sh" "$k" "$NB" "$BS" "$DIMS" > "$ACC_OUT/$k.inj.log" 2>&1 || { echo "[$k] inject_mem FAILED"; tail -2 "$ACC_OUT/$k.inj.log"; exit 3; }
bash "$ROOT/scripts/gen_trace.sh" "$k" "$NB" "$BS" > "$ACC_OUT/$k.trace.log" 2>&1 || { echo "[$k] nodes=$n TRACE FAILED"; tail -2 "$ACC_OUT/$k.trace.log"; exit 4; }
nt=$(ls "$W/trace_build/memtraces" | wc -l)
if ! timeout "${MAPT:-900}" bash "$ROOT/scripts/map.sh" "$k" 0 0 "$X" "$Y" > "$ACC_OUT/$k.map.log" 2>&1; then
  echo "[$k] nodes=$n traces=$nt MAP FAILED ($DIMS)  $(grep -o 'Initial target II.*' "$ACC_OUT/$k.map.log" | head -1)"; exit 5; fi
II=$(grep -o 'Map Success with II = [0-9]*' "$ACC_OUT/$k.map.log" | head -1 | grep -o '[0-9]*$')
R="$W/m0"; [ -d "$R" ] || R="$W/m0_${X}x${Y}"
BIN=$(ls "$R"/*.bin | head -1)
SIDE=1; [ "$DIMS" = 8x8 ] && SIDE=2
tm=0; tmm=0; bad=0; i=0
for t in $(ls "$W/trace_build/memtraces" | sort -t_ -k3 -n | sed 's/.*_trace_\([0-9]*\)\.txt/\1 &/' | sort -n | cut -d' ' -f2 | head -"${NTR:-5}"); do
  out=$(SIMCAP=2000000 timeout 300 "$ACC_OUT/hycube_simulator" -c "$BIN" -d "$W/trace_build/memtraces/$t" -a "$W/mem_alloc.txt" -m $((NB*BS)) -x "$X" -y "$Y" -t "$SIDE" 2>&1)
  r=$(echo "$out" | grep -o 'Matches::[0-9]*, Mismatches::[0-9]*' | tail -1)
  if [ -z "$r" ]; then bad=$((bad+1)); why=$(echo "$out" | grep -o 'Assertion.*failed\|SIMCAP.*' | head -1);
  else a=${r#Matches::}; a=${a%%,*}; b=${r##*::}; tm=$((tm+a)); tmm=$((tmm+b)); fi
  i=$((i+1))
done
v=FAIL; [ $bad -eq 0 ] && [ $tmm -eq 0 ] && [ $tm -gt 0 ] && v=PASS
echo "[$k] $DIMS banks=${NB}x$BS nodes=$n II=$II traces=$nt run=$i matches=$tm mismatches=$tmm no_result=$bad ${why:-} $v"
