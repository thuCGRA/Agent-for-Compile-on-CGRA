#!/bin/bash
# Build the toolchain that makes all 22 C cases work, from a clean tree.
#
#   bash scripts/port_upstream.sh                 # -> runs/casefix/bin_up
#   TARGET=$PWD/out bash scripts/port_upstream.sh # -> replace out/ (see the warning below)
#
# It applies, in order:
#   1. the three upstream submodule updates (toolchain/patches/*-upstream.patch)
#   2. tools/casefix/patch_exit_anchor.py   EXIT_ANCHOR  (already in src/dfggen)
#   3. tools/casefix/patch_time_steps.py    TS30
#      tools/casefix/patch_loop_gate.py     LOOP_GATE
#   4. tools/casefix/patch_mem_order.py     MEMORD
#   5. tools/casefix/patch_emit_check.py    EMITCHK
# and rebuilds libdfggenPass.so, cgra_xml_mapper and hycube_simulator into TARGET.
#
# NOTE: out/ currently holds the binaries used by the ILP branch's regression
# scripts (docs/14).  Porting the mapper changes the emitted binary, so the
# routeInfo replays behind tools/ilp/latency_audit.py have to be re-checked
# before out/ is replaced.  The default target is therefore a separate dir.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/src"
PATCHES="$ROOT/toolchain/patches"
TARGET="${TARGET:-$ROOT/runs/casefix/bin_up}"
WORK="$ROOT/build/ported"

banner() { printf '\n=== %s\n' "$*"; }

banner "1/4 工作副本 $WORK"
rm -rf "$WORK"
mkdir -p "$WORK"
cp -a "$SRC/dfggen" "$WORK/dfggen"
cp -a "$SRC/mapper" "$WORK/mapper"
cp -a "$SRC/simulator" "$WORK/simulator"

apply() { # apply <dir> <patch> [strip]
  local dir="$1" patch="$2" strip="${3:-1}"
  if patch -p"$strip" -d "$dir" --forward --batch < "$patch" > "$WORK/$(basename "$patch").log" 2>&1; then
    echo "   ok   $(basename "$patch")"
  else
    echo "   CHECK $(basename "$patch") -> $WORK/$(basename "$patch").log (rejects are expected: finish_mapper_port.py fixes them)"
  fi
}

banner "2/4 上游三件套"
apply "$WORK/dfggen" "$PATCHES/dfggen-upstream.patch"
apply "$WORK/mapper" "$PATCHES/mapper-upstream.patch"
apply "$WORK/simulator" "$PATCHES/simulator-upstream.patch" 2
python3 "$ROOT/tools/casefix/finish_mapper_port.py" "$WORK/mapper" \
        "$PATCHES/mapper-upstream-SimulatedAnnealingMapper.cpp"
python3 "$ROOT/tools/casefix/fix_mapper_rejects.py" "$WORK/mapper"

banner "3/4 case 规则"
python3 "$ROOT/tools/casefix/patch_time_steps.py" "$WORK/mapper"
python3 "$ROOT/tools/casefix/patch_loop_gate.py" "$WORK/mapper"
python3 "$ROOT/tools/casefix/patch_mem_order.py" "$WORK/mapper"
python3 "$ROOT/tools/casefix/patch_emit_check.py" "$WORK/mapper"

banner "4/4 构建 -> $TARGET"
# same activation as every other script (conda is not on PATH in a non-interactive shell)
source "$ROOT/scripts/lib.sh"
activate_tc
set -euo pipefail
CMAKE_NEWER=(-DCMAKE_POLICY_VERSION_MINIMUM=3.5)
cmake -S "$WORK/dfggen" -B "$WORK/b-dfggen" \
      -DLLVM_DIR="$CONDA_PREFIX/lib/cmake/llvm" \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_C_COMPILER="$CONDA_PREFIX/bin/clang" \
      -DCMAKE_CXX_COMPILER="$ROOT/build/clang++-wrapper" \
      -DCMAKE_C_FLAGS="-B/usr/bin" \
      -DCMAKE_CXX_FLAGS="-frtti -B/usr/bin -D_GLIBCXX_USE_CXX11_ABI=1" \
      -DCMAKE_CXX_FLAGS_RELEASE="-O2" -DCMAKE_C_FLAGS_RELEASE="-O2" \
      "${CMAKE_NEWER[@]}" > "$WORK/cmake-dfggen.log"
cmake --build "$WORK/b-dfggen" -j8 >> "$WORK/cmake-dfggen.log"

HOSTFLAGS="-B/usr/bin -O2"
cmake -S "$WORK/mapper" -B "$WORK/b-mapper" \
      -DCMAKE_BUILD_TYPE=Debug -DCMAKE_C_COMPILER="$GCC" -DCMAKE_CXX_COMPILER="$GXX" \
      -DCMAKE_CXX_FLAGS="$HOSTFLAGS" \
      "${CMAKE_NEWER[@]}" > "$WORK/cmake-mapper.log"
cmake --build "$WORK/b-mapper" -j8 >> "$WORK/cmake-mapper.log"

cmake -S "$WORK/simulator" -B "$WORK/b-sim" \
      -DCMAKE_BUILD_TYPE=Debug -DCMAKE_C_COMPILER="$GCC" -DCMAKE_CXX_COMPILER="$GXX" \
      -DCMAKE_CXX_FLAGS="$HOSTFLAGS" \
      "${CMAKE_NEWER[@]}" > "$WORK/cmake-sim.log"
cmake --build "$WORK/b-sim" -j8 >> "$WORK/cmake-sim.log"

mkdir -p "$TARGET"
cp "$WORK/b-dfggen/src/libdfggenPass.so" "$TARGET/"
cp "$WORK/b-mapper/src/cgra_xml_mapper" "$TARGET/"
cp "$WORK/b-sim/hycube_simulator" "$TARGET/"
for f in "$TARGET"/*; do printf '%s  %s\n' "$(sha256sum "$f" | cut -c1-16)" "$(basename "$f")"; done
echo
echo "现在可以用它跑用例："
echo "  BINDIR=$TARGET NTR=100000 EXTRA_CFLAGS=-fno-slp-vectorize bash scripts/case_try.sh out sum 4x4 2 2048"
