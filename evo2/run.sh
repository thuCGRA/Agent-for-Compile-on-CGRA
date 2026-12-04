#!/usr/bin/env bash
# Run famou over evo2 (the CP-SAT policy search).
#
#   bash evo2/run.sh                 # config.yaml from config.example.yaml
#   bash evo2/run.sh --regen         # regenerate config.yaml from the template
#   bash evo2/run.sh -r famou_data_evo2/<exp>          # resume
#   EVO2_CONC=2 bash evo2/run.sh     # kernels solved at once (default 3)
#
# Endpoint and key come from ~/.config/cgra_agent/credentials.env
# (CGRA_LLM_BASE_URL / CGRA_LLM_MODEL / CGRA_LLM_API_KEY), the same file the
# rest of the tree uses.  config.yaml is gitignored: it holds the key.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# pypi.org is unreachable from this machine; famou still tries to pip install
# whatever it believes the evaluator needs, so point pip somewhere real.
export PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
E="$ROOT/evo2"
FAMOU_HOME="${FAMOU_HOME:-$HOME/famou-v2}"
FAMOU_PY="${FAMOU_PY:-$HOME/miniconda3/envs/famou/bin/python}"
CREDS="${CREDS:-$HOME/.config/cgra_agent/credentials.env}"

[ -x "$FAMOU_PY" ] || { echo "no $FAMOU_PY (see evo/README.md for the famou env)" >&2; exit 1; }
[ -f "$FAMOU_HOME/run_famou.py" ] || { echo "no $FAMOU_HOME/run_famou.py" >&2; exit 1; }
[ -f "$E/init.py" ] || { echo "no $E/init.py" >&2; exit 1; }

REGEN=0; ARGS=()
for a in "$@"; do
  case "$a" in
    --regen)      REGEN=1 ;;                 # only regenerate config.yaml, then exit
    --regen-run)  REGEN=1; RUN=1 ;;          # regenerate, then start the experiment
    *)            ARGS+=("$a") ;;
  esac
done
RUN="${RUN:-0}"
[ "$REGEN" = "1" ] && [ "$RUN" = "0" ] && [ ${#ARGS[@]} -eq 0 ] && RUN="regen-only"

if [ "$REGEN" = "1" ] || [ ! -f "$E/config.yaml" ]; then
  [ -f "$CREDS" ] || { echo "no $CREDS" >&2; exit 1; }
  "$FAMOU_PY" - "$E/config.example.yaml" "$E/config.yaml" "$CREDS" <<'PY'
import re, sys
example, out, creds = sys.argv[1], sys.argv[2], sys.argv[3]
env = {}
for line in open(creds):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
base = env["CGRA_LLM_BASE_URL"].rstrip("/")
if not re.search(r"://[^/]+/.+", base):
    base += "/v1"
text = open(example, encoding="utf-8").read()
text = re.sub(r"(?m)^    api_base:.*$", "    api_base: %s" % base, text)
text = re.sub(r"(?m)^    model:.*$", "    model: %s" % env["CGRA_LLM_MODEL"], text)
text = re.sub(r"(?m)^    api_key:.*$", "    api_key: %s" % env["CGRA_LLM_API_KEY"], text)
open(out, "w", encoding="utf-8").write(text)
print("wrote %s (model=%s)" % (out, env["CGRA_LLM_MODEL"]))
PY
fi

if [ "$RUN" = "regen-only" ]; then
  echo "config.yaml regenerated; run \`bash evo2/run.sh\` to start"
  exit 0
fi

cd "$ROOT"
exec "$FAMOU_PY" "$FAMOU_HOME/run_famou.py" \
  -c "$E/config.yaml" -p "$E/init.py" -e "$E/evaluator.py" "${ARGS[@]+"${ARGS[@]}"}"