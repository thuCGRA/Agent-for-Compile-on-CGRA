#!/usr/bin/env bash
# Build the mapper that can route a handed-over placement the way the joint
# run routes its own (docs/16-split.md).  Needs build/ported/mapper, i.e. run
# scripts/port_upstream.sh first.  Without --pins the result maps exactly like
# runs/casefix/bin_up (tools/casefix/split_hist.sh checks that byte for byte).
#   bash scripts/build_split.sh      ->  runs/casefix/bin_split/
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/scripts/lib.sh"; activate_tc
set -euo pipefail
cd "$ROOT"
[ -d build/ported/mapper ] || { echo "run scripts/port_upstream.sh first" >&2; exit 2; }
[ -d runs/casefix/bin_up ] || { echo "runs/casefix/bin_up is missing; run scripts/port_upstream.sh" >&2; exit 2; }
rm -rf build/split/mapper build/split/b-mapper
mkdir -p build/split runs/casefix/bin_split
cp -a build/ported/mapper build/split/mapper
python3 tools/casefix/patch_split_route.py build/split/mapper
cmake -S build/split/mapper -B build/split/b-mapper -DCMAKE_BUILD_TYPE=Debug \
  -DCMAKE_C_COMPILER="$GCC" -DCMAKE_CXX_COMPILER="$GXX" \
  -DCMAKE_CXX_FLAGS="-B/usr/bin -O2" -DCMAKE_POLICY_VERSION_MINIMUM=3.5 > build/split/cmake.log 2>&1
cmake --build build/split/b-mapper -j8 >> build/split/cmake.log 2>&1 || { grep -n "error" -A6 build/split/cmake.log | head -60; exit 1; }
cp build/split/b-mapper/src/cgra_xml_mapper runs/casefix/bin_split/
cp runs/casefix/bin_up/hycube_simulator runs/casefix/bin_up/libdfggenPass.so runs/casefix/bin_split/
sha256sum runs/casefix/bin_split/* | sed 's/^\(.\{16\}\)[0-9a-f]*/\1/'
