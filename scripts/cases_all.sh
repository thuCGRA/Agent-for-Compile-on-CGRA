#!/usr/bin/env bash
# All 22 C cases, upstream configuration (4x4, 2 banks), every trace simulated
# (microspeech: the first 40 of 251 / 2688).
#
#   bash scripts/port_upstream.sh                      # once: builds runs/casefix/bin_up
#   bash scripts/cases_all.sh [tag]                    # default tag: all
#   MEM_ORDER=2 bash scripts/cases_all.sh strict       # see docs/15-cases.md 3.5
#
# env: BINDIR (default runs/casefix/bin_up), JOBS (default 8), MAPT (mapper timeout, default 1800 s)
# out: runs/casefix/<tag>.log, one line per kernel; runs/casefix/<tag>/<kernel>/ holds the artefacts
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
TAG="${1:-all}"
export BINDIR="${BINDIR:-$ROOT/runs/casefix/bin_up}" MAPT="${MAPT:-1800}"
export EXTRA_CFLAGS="${EXTRA_CFLAGS:--fno-slp-vectorize}"
export TAG LOGF="$ROOT/runs/casefix/$TAG.log"
[ -x "$BINDIR/cgra_xml_mapper" ] || { echo "no binaries in $BINDIR - run scripts/port_upstream.sh first" >&2; exit 2; }
mkdir -p "$ROOT/runs/casefix"
one() { k=$1; nb=$2; bs=$3; ntr=$4; NTR=$ntr bash scripts/case_try.sh "$TAG" "$k" 4x4 "$nb" "$bs" 2>&1 | grep "^\[$k\]" | tail -1 >> "$LOGF"; }
export -f one
: > "$LOGF"
{
for k in trmm sum array_add fir conv2 mac array_cond gemm_w1 hpcg mults1 mults2 gemm conv3 mac2 conv2d_2x2 conv2d_3x3 gemm_w2 gemm_w3; do echo "$k 2 2048 100000"; done
for k in microspeech_1 microspeech_2 microspeech_3 microspeech_4; do echo "$k 2 16384 40"; done
} | xargs -P "${JOBS:-8}" -L 1 bash -c 'one $0 $1 $2 $3'
echo "pass $(grep -c ' PASS$' "$LOGF") / $(grep -c '^\[' "$LOGF")"
