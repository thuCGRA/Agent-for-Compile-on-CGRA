#!/usr/bin/env bash
# Start (or resume) an evolution run on the frozen PathFinder backend.
#
#   bash evo3/run.sh --regen              regenerate config.yaml from credentials
#   bash evo3/run.sh                      run with the four seed policies
#   bash evo3/run.sh --seeds 0,2          only seeds 0 and 2
#   bash evo3/run.sh -r famou_data/<exp>  resume an experiment
#
# Pin the CP-SAT threads and the hash seed: the score must not depend on how
# many threads the box happens to give ortools, or every measurement is a single
# sample dressed up as a verdict.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FAMOU_ROOT="${FAMOU_ROOT:-$HOME/famou-v2}"
FAMOU_PY="${FAMOU_PY:-$HOME/miniconda3/envs/famou/bin/python}"
CONF="$ROOT/evo3/config.yaml"
CREDS="${CREDS:-$HOME/.config/cgra_agent/credentials.env}"

export CP_SAT_THREADS="${CP_SAT_THREADS:-1}"
export CP_SAT_INTERLEAVE="${CP_SAT_INTERLEAVE:-0}"
export PYTHONHASHSEED="${PYTHONHASHSEED:-0}"

SEEDS=(seed_static_balanced seed_static_hillclimb seed_static_adaptive seed_pin_mem)

regen() {
  set +u
  # shellcheck disable=SC1090
  source "$CREDS"
  set -u
  local base="${CGRA_LLM_BASE_URL:?CGRA_LLM_BASE_URL missing in $CREDS}"
  case "$base" in */v1) ;; *) base="${base%/}/v1" ;; esac
  sed -e "s|__API_BASE__|$base|" \
      -e "s|__MODEL__|${CGRA_LLM_MODEL:-deepseek-v4.1-flash}|" \
      -e "s|__API_KEY__|${CGRA_LLM_API_KEY:?CGRA_LLM_API_KEY missing}|" \
      "$ROOT/evo3/config.example.yaml" > "$CONF"
  chmod 600 "$CONF"
  echo "wrote $CONF"
}

ARGS=()
RESUME=""
PICK=""
while [ $# -gt 0 ]; do
  case "$1" in
    --regen) regen; shift ;;
    --seeds) PICK="$2"; shift 2 ;;
    -r|--resume) RESUME="$2"; shift 2 ;;
    *) ARGS+=("$1"); shift ;;
  esac
done

[ -f "$CONF" ] || regen

PROGS=()
if [ -z "$PICK" ]; then
  for s in "${SEEDS[@]}"; do PROGS+=("$ROOT/evo3/seeds/$s.py"); done
else
  IFS=',' read -ra IDX <<< "$PICK"
  for i in "${IDX[@]}"; do PROGS+=("$ROOT/evo3/seeds/${SEEDS[$i]}.py"); done
fi

cd "$ROOT"
if [ -n "$RESUME" ]; then
  exec "$FAMOU_PY" "$FAMOU_ROOT/run_famou.py" --resume "$RESUME" \
       -c "$CONF" -e "$ROOT/evo3/evaluator.py" "${ARGS[@]}"
else
  exec "$FAMOU_PY" "$FAMOU_ROOT/run_famou.py" -c "$CONF" \
       -p "${PROGS[@]}" -e "$ROOT/evo3/evaluator.py" "${ARGS[@]}"
fi