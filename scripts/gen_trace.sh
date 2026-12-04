#!/usr/bin/env bash
# 生成数据存储器 trace（仿真器的激励 + 期望值）
# 用法: scripts/gen_trace.sh <kernel>
# 产物: out/<kernel>/trace_build/memtraces/*_trace_<n>.txt（循环每进入一次一个文件）
#       out/<kernel>/trace_0.txt（第 0 次进入的那个，给只要一个 trace 的脚本用）
#
# 原理（与上游 run_morpher.py 相同）：gen_dfg.sh 里 DFG pass 生成 DFG 的**同一次运行**
# 顺手把循环的入口/出口插了桩（<f>_opt_instrument.ll）。把这份 IR 编成 32 位程序、链接
# instrumentation.cpp 的桩函数、在 host 上真跑一遍，每进入一次被映射的循环就写出一个
# trace：循环前后各变量在 CGRA 数据存储器里的字节值。
#
# 必须用 gen_dfg.sh 那一次 pass 运行产出的 IR，不能另跑一遍 pass：
#   * 变量到 bank 的分配（mem_alloc.txt）是 pass 遍历 unordered_map<Value*> 得到的，
#     两次运行给出的地址可能不同；
#   * 指针型 live-in（LiveInReportPtrTypeUsage）把 CGRA 侧的基地址**烧进插桩 IR 里**。
#   以前这里用 native 目标重编 + 重跑 pass，于是 trace 里的地址来自第二次分配、DFG 用的是
#   第一次分配：gemm_w1 的 64 个 trace 里只有第 0 个碰巧对得上（见 docs/15-cases.md）。
source "$(dirname "$0")/lib.sh"
activate_tc
source "$ROOT/scripts/m32.sh"

k="${1:?用法: gen_trace.sh <kernel>}"
f="$(kfunc "$k")"
W="$(kdir "$k")"
IR="$W/${f}_opt_instrument.ll"
[ -f "$IR" ] || { echo "先跑 gen_dfg.sh $k（缺 $IR）" >&2; exit 2; }

T="$W/trace_build"; rm -rf "$T"; mkdir -p "$T"; cd "$T"
# 有些 benchmark 运行时还要读外部数据：microspeech 要 param_conv.txt / param_fc.txt
# （同目录）以及源码里写死的 ../microspeech_test_data/。把 kernels/<k>/ 下除 .c 以外的
# 东西都拷进来，测试数据目录链到 $W 下，二进制在 $T 里跑时 "../microspeech_test_data/"
# 正好指向 $W 里那份。
shopt -s nullglob
aux=("$KERNELS/$k"/*)
shopt -u nullglob
for a in "${aux[@]}"; do
  [ -f "$a" ] || continue
  case "$a" in *.c) continue ;; esac
  cp "$a" "$T/"
done
if [ -d "$KERNELS/microspeech_test_data" ]; then
  ln -sfn "$KERNELS/microspeech_test_data" "$W/microspeech_test_data"
fi

banner "[$k] 1/3 插桩 runtime（32 位）"
m32_setup
"$M32_GXX" -m32 -std=c++14 -w $M32_INC -c "$SRC/dfggen/src/instrumentation/instrumentation.cpp" \
       -I"$SRC/dfggen/include" -o instrumentation.o

banner "[$k] 2/3 插桩 IR（gen_dfg.sh 那次 pass 的产物）-> 32 位可执行文件"
llc -filetype=obj "$IR" -o inst.o
"$M32_GCC" -m32 -no-pie inst.o instrumentation.o $M32_LIBS -o final

banner "[$k] 3/3 运行插桩程序，写出 trace"
rm -rf memtraces; mkdir -p memtraces
# 注意 set -e：直接写 `timeout ... ./final` 会在程序非 0 退出时把整个脚本带走，
# 所以用 if/else 接住退出码。
if timeout 300 ./final > final_log.txt 2> final_err_log.txt; then rc=0; else rc=$?; fi
# benchmark 的 main 常常 return 一个校验和，非 0 退出是正常的；只看有没有 trace。
echo "  插桩程序退出码 $rc（非 0 正常）"
shopt -s nullglob
files=(memtraces/*_trace_0.txt)
all=(memtraces/*.txt)
shopt -u nullglob
if [ ${#files[@]} -eq 0 ]; then
  echo "没生成 trace" >&2; tail -5 final_err_log.txt; exit 3
fi
echo "  trace 文件数: ${#all[@]}"
cp "${files[0]}" "$W/trace_0.txt"
echo "trace: $W/trace_0.txt  ($(wc -l < "$W/trace_0.txt") 行)"
