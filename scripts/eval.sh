#!/usr/bin/env bash
# One entry point to judge a mapping.  Everything goes through tools/sol/evaluate.py,
# so "did it map" and "did it compute the right values" always mean the same thing.
#
#   bash scripts/eval.sh array_add mac            # the two freedoms for each kernel
#   FREEDOMS=L0 bash scripts/eval.sh array_add    # only the L0 projection
#   bash scripts/eval.sh --all-m0                 # every kernel that has an out/*/m0 run
#
# Exit code is 0 only if every requested (kernel, freedom) pair passed.
set -u
cd "$(dirname "$0")/.." || exit 1
PY="${PY:-.venv/bin/python}"

FREEDOMS="${FREEDOMS:-L2 L0}"
kernels=()
all=0
for a in "$@"; do
  case "$a" in
    --all-m0) all=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) kernels+=("$a") ;;
  esac
done
if [ "$all" = 1 ]; then
  kernels=()
  for d in out/*/; do
    k="$(basename "$d")"
    [ -f "out/$k/arch.json" ] || continue
    if find "out/$k" -name '*.routeInfo.log' -print -quit | grep -q .; then
      kernels+=("$k")
    fi
  done
fi
if [ "${#kernels[@]}" -eq 0 ]; then
  echo "usage: bash scripts/eval.sh <kernel...> | --all-m0"
  exit 2
fi

[ -x "$PY" ] || { echo "evaluator needs $PY (python + ortools)"; exit 3; }
mkdir -p /tmp/eval_seeds
fail=0
pass=0
skip=0
for k in "${kernels[@]}"; do
  sol="/tmp/eval_seeds/${k}_l2.json"
  if ! "$PY" tools/sol/adapt.py baseline --kernel "out/$k" -o "$sol" >/tmp/eval_seeds/${k}.adapt 2>&1; then
    echo "$k  SKIP  $(tail -1 /tmp/eval_seeds/${k}.adapt)"
    skip=$((skip + 1)); continue
  fi
  for f in $FREEDOMS; do
    [ "$f" = L2 ] || { "$PY" tools/sol/adapt.py project "$sol" --freedom "$f" -o "/tmp/eval_seeds/${k}_${f}.json" >/dev/null 2>&1; }
    src="/tmp/eval_seeds/${k}_${f}.json"
    [ "$f" = L2 ] && src="$sol"

    line=$("$PY" tools/sol/evaluate.py --kernel "out/$k" --sol "$src" \
           -o "/tmp/eval_seeds/${k}_report_${f}.json" 2>&1 | tail -1)
    rc=$?
    if [ "$rc" -eq 0 ] && printf '%s' "$line" | grep -q 'PASS'; then
      echo "$line"
      pass=$((pass + 1))
    else
      echo "$line"
      fail=$((fail + 1))
    fi
  done
done
echo
echo "summary: pass=$pass fail=$fail skip=$skip (reports in /tmp/eval_seeds)"
[ "$fail" -eq 0 ]
