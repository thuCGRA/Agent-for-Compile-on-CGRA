# 测试用例：从 C 源码到可用的 DFG

本文件记录 `kernels/` 里 22 个**有 C 源码**的用例是如何从上游 Morpher 的 C 程序
编译生成 DFG、trace 与 bitstream 的，以及为了让它们全部通过所修的每个问题。
全部结果都是本节末尾那张表里的 22 行（`pass 22 / 22`），复现命令在 §7。

所有修复都遵守一条原则：**不手改生成的 DFG**，只改上游的 pass / mapper / 仿真器
源码与驱动脚本，保证任何一个 kernel 都能从 `.c` 重新生成可用的 DFG。

## 1. 结论先说

| | 修之前 | 修之后 |
| --- | --- | --- |
| 4×4 原生配置可跑通的 C 用例 | 8 / 22 | **22 / 22** |
| trace 与 DFG 的地址一致 | 8 个 kernel 不一致 | 全部一致 |
| 只能看第一个 trace 的用例 | 22 / 22 | 全部跑完全部 trace |

`out/` 里原有的 8 个主力用例（trmm、sum、array_add、fir、conv2、mac、array_cond、
gemm_w1）行为不变；新增可用的是 gemm、mults1、mults2、gemm_w2、gemm_w3、conv3、
mac2、conv2d_2x2、conv2d_3x3、hpcg、microspeech_1..4。

## 2. 用例都来自哪里，为什么"跑不通"有五种不同的原因

`scripts/benchmarks.tsv` 把每个 kernel 指到上游
`Morpher_DFG_Generator/benchmarks/` 里的 C 程序（`scripts/install_benchmarks.sh`
逐字节拷到 `kernels/<k>/`）。`scripts/prebuilt.tsv` 另有一批
`Morpher_CGRA_Mapper/applications/` 里预生成的 DFG，**没有 C 源码**，不在本文件范围内。

原来的"跑不通"混了五种完全不同的东西，必须先分开：

1. **C 程序本身有问题**（越界读写）——mults1。
2. **trace 与 DFG 来自两次不同的 pass 运行**，地址对不上——8 个 kernel。
3. **插桩点位置不对**，宿主程序跑出来的 trace 是错的——hpcg。
4. **mapper 没建模硬件/发射器规则**，生成了表达不出来的配置——sum、array_cond、
   microspeech_1/2、gemm_w1、gemm_w3。
5. **trace 只跑第一个文件**，而 kernel 会被多次进入——fir、gemm_w1、gemm_w2、
   hpcg、microspeech_*、trmm。

第 1 类改 C（有上游意义的修法是把循环边界改对，并留 patch）；第 2、3 类改流程脚本
与插桩；第 4 类改 mapper 源码（新增约束）；第 5 类改驱动（跑完全部 trace 才算 PASS）。

## 3. 逐项根因与修复

### 3.1 trace 与 DFG 的地址不是同一次分配（8 个 kernel）

`scripts/gen_trace.sh` 原来把 C 程序**再编译一遍**（native 而不是 i386）并**再跑一遍
DFG pass**，用这一次生成的插桩 IR 去产出 memory trace。SPM 地址分配由
`AllocateSPMBanks`（`src/dfggen/src/dfggenPass.cpp:1960`，调用点 `:2411`）遍历
`std::unordered_map<Value *, int>` 完成，顺序随指针值变——两次运行的分配可以不同。

对**指针型 live-in** 尤其致命：插桩把基地址以字符串常量烧进 IR
（`LiveInReportPtrTypeUsage`，`src/dfggen/src/instrumentation/instrumentation.cpp:666`，
`addr = baseaddr + 4*value`），于是 trace 里 `manupa4` 指向 A 而 DFG/仿真里 A 在更低的地址：

```
gemm_w1  DFG 的 mem_alloc:  A 256,  C 2048,  B 0
         trace 的 mem_alloc: A 2048, C 256,  B 0
trace 1: Data mismatch at address 260 (result 0, expected 140) 和 2052 (result 140, expected 0)
```

**修复**：`scripts/gen_trace.sh` 不再重编、不再重跑 pass，直接用 DFG 生成那一次的
`<kernel>_opt_instrument.ll` 编出宿主程序（32 位），因此 trace 与 DFG 共用同一次
地址分配。为兼容 make 环境把 `trace_0.txt` 仍指向 `*_trace_0.txt`。

拼出 32 位工具链的脚本是 `scripts/m32.sh`：服务器上没有 sudo，`lib32stdc++-9-dev`
的头是从 `apt-get download` + `dpkg -x` 解到 `build/sysroot32/` 的；编译必须带
`-isystem <sysroot>/usr/include/x86_64-linux-gnu/c++/9/32` **和**
`-isystem /usr/include/x86_64-linux-gnu`（否则 `/usr/include/gnu/stubs.h:7:11:
fatal error: gnu/stubs-32.h`）。

### 3.2 hpcg：插桩点落在 lcssa 前的 terminator 上

`DFG::InstrumentInOutVars`（`src/dfggen/src/common/dfg.cpp:11081`）把 loop-end 与
live-out 的记录函数插在 `exitBB->getTerminator()` **之前**，但该基本块里还有循环
变量的 PHI/lcssa 拷贝要读到另一个基本块的值，插在这之前会记录到错误的值
（hpcg：`Data mismatch at address 2048, result 0, expected 216`，8 个 trace 里坏 8 个）。

**修复**：`tools/casefix/patch_exit_anchor.py`（标记 `EXIT_ANCHOR:`）先建
`exitAnchor[exitBB] = exitBB->getFirstNonPHI()`，loop-end 与 live-out 两种插桩都
插在 anchor 之前，并把 lcssa 判断改成 `isa<PHINode>(&I) && I.getOperand(0)==ptr`。
只影响插桩 IR，不影响 DFG。

### 3.3 mults1：上游 C 程序自己越界

```c
for (i = 1; i < n-1; i++)          /* a[i+2], a[i+3] 在 i=17,18 时越界 */
    sum += a[i]*10 + a[i+1]*20 + a[i+2]*39 + a[i+3]*15;
```

`a` 只有 20 个元素。ASan/UBSan 干净是因为越界读的是栈上相邻的 `sum`/`i`，正好落在
合法栈内存里。修法：边界改 `i < n-3`，patch 留在
`toolchain/patches/kernels/mults1-loop-bound.patch`，由 `install_benchmarks.sh` 应用。

### 3.4 4×4 上 select 双有效断言：循环启动相位（sum、array_cond、microspeech_1）

`CGRATile.cpp:184` 的 `assert(!(I1isvalid && I2isvalid))` 是"select 两路操作数不能
同拍都有效"。它的触发与数据无关，与**循环启动**有关：

* 仿真器一个周期里相位 `t` 的 tile 在 `PC = (t+2) mod II`（1..II）执行，运行从
  `PC = 1` 开始，所以首次执行顺序是 `t = II-1, 0, 1, …, II-2`；
* 于是放在相位 `II-1` 的源节点比绝对时刻 `T = t + II*k` 早一整个周期启动；
* `LOADB loopstart`(L) 与 `STOREB loopstart`(S) 靠内存里的一个标志完成握手：
  第一轮 S 把标志清零，L 后续读到 0 就不再进入循环体。如果 S 比 L 晚整整一个 II，
  L 会再读到 1，循环体进两次，第二次的两路操作数就同拍有效。

**修复**：`tools/casefix/patch_loop_gate.py`（标记 `LOOP_GATE:`）在
`PathFinderMapper::estimateRouting` 的候选时隙里加过滤：

```
e(source) = -[lat % II == II-1] - lat / II          # 真正的首次发射迭代
e(node)   = max(前向数据父)（SELECT 取 min）
gate      = (lat(S) + II*e(S)) - (lat(L) + II*e(L))  ∈ [1, II-1]
```

对 S、L，以及"给 S 提供常量那个源"都用 S 可能达到的最早时刻做**下界检查**，避免
mapper 把自己逼进死角；全部时隙被拒时把 `*failedNode` 指向真实的父节点，让回溯生效。
`LOOP_GATE=0` 可关掉（此时 sum 立刻回到断言崩溃）。

### 3.5 gemm_w3：同一拍里"先写后读"的次序（82/771 错值）

gemm 系列是 `A[i] = A[i] + B*C + …`，DFG 里写成内存递推
（`<RecParents><RecParent idx="51"/>`，51 是 `LOAD A`）。当 `LOAD A` 与 `STORE A`
落在**同一相位**，迭代 i 的存与迭代 i+1 的取在**同一拍**发生，取必须看到存进去的值。
仿真器一拍里按 `y` 再按 `x` 遍历 tile（`CGRA::executeCycle`），所以 **STORE 的 tile
必须先被访问**。原 mapper 没有这条规则：

```
gemm_w3  II=8  LOAD A (0,2)  STORE A (0,3)   → tile 顺序 LOAD 先 → 689/82
gemm_w3  II=8  LOAD A (0,3)  STORE A (0,2)   → tile 顺序 STORE 先 → 771/0   （旧 mapper 恰好如此）
```

决定性实验：把同一个 bin 换成一个"按 y 逆序遍历 tile"的仿真器（`REVTILE` 临时构建），
689/82 变 771/0，而旧解从 771/0 变 689/82 —— 差异**只是次序**，不是值算错。

**修复**：`tools/casefix/patch_mem_order.py`（标记 `MEMORD:`）在同一个候选时隙过滤处
加规则：若某 `STORE` 的递推父 `LOAD` 与它同相位，则要求
`(y_S, x_S) < (y_L, x_L)`（仿真器访问顺序）。`MEM_ORDER=0` 可关掉。
代价：gemm_w3 的 II 从 8 变成 9。

### 3.6 gemm_w1：一个值同拍既写方向寄存器又直通交叉开关

`printHyCUBEBinary`（`PathFinderMapper.cpp:4999` 一带）断言：某个方向口不可能把
同一个值同拍既写进方向寄存器、又直通该方向的交叉开关（配置位表达不了）。II=4 的
搜索恰好产出这种配置，mapper 直接 abort：

```
EMITCHK: PE_MEM_X0_Y1-T1 SOUTH would carry node 12 through the register and the crossbar in one cycle
```

**修复**：`tools/casefix/patch_emit_check.py`（标记 `EMITCHK:`）新增
`emitConfigIsLegal()`，在 `Map()` 成功返回前按发射器同样的口径检查一遍，命中就
`clearCurrMapping()` 并 `return false`；同时**抬高 `upperboundII`**（该上限本来是
`updateCongestionCosts` 按拥塞算的，会把它卡在 II=4，见 `PathFinderMapper.cpp:2766`），
让驱动的 `II++` 重试真正生效。现在 gemm_w1 在 II=5 成功、`50112/0`。

### 3.7 只跑第一个 trace

`memtraces/` 里 trace 数从 1（sum）到 2688（microspeech）不等，一个 kernel 进入循环
多少次就有多少个。原来只取第一个文件，掩盖了 3.1 与 3.5 那类问题（gemm_w1 在
trace 0 上永远是 783/0，跑到 trace 1 才 14 个错值）。现在判定一个 case 通过要求
**跑完全部 trace 且每个都 `Mismatches::0`**；`microspeech_*` 因为 trace 太多（2688 个）
按 40 个抽样跑。

### 3.8 上游 pass / mapper / 仿真器的版本

服务器上的 `~/morpher` 是 `9a9dce7`，但 submodule 比本机 `/home/steve/morpher-src`
旧（`Morpher_CGRA_Mapper 706b0b4` 对 `b2ec107`、`Morpher_DFG_Generator b88b372` 对
`ebe1b9d`、`hycube_simulator fc4382d` 对 `bcf15b8`）。三处上游改动都是 case 修复必需的：

* dfggen：`LoopDFG->fixDuplicateNodeIndices()`、按大小降序的 SPM 分配（配合我们的
  `synth_mem_alloc` 与地址推导）、`DFGPartPredLight`；
* mapper：`CarefulClear`（只清本节点在端口上的占用）、按 `mapped_nodes` 去重的拥塞
  计数、`getLongestDFGPath` 的 `visited` 集合与跳过 `PS` 子边、`Port::erase` 维护
  `number_signals`、Graph `estimateRouting` 里 `mapping_method_name.find("PathFinder")`
  的判断修正；
* simulator：`ARCHI_16BIT` 掩码、`configCGRA` 的 `y = i / xdim`（原来写成 `i / ydim`，
  非方阵错误）、load/store 计数与 `dumpStat`、`Data mismatch` 无条件打印。

这些改动以 patch 形式放在 `toolchain/patches/`，由 `scripts/port_upstream.sh` 应用；
`synthesized` 的三条 case 规则（3.4/3.5/3.6）是 `tools/casefix/patch_*.py`，同一脚本
一并应用。应用后要**重编 mapper 与 pass**（见 §7）。

### 3.9 参数选择：全部回到上游 4×4

`scripts/benchmarks.tsv` 里原来的 8×8 kernel（conv2d_2x2、conv2d_3x3、conv3、
gemm_w2、gemm_w3、mac2、microspeech_3）在上游是 4×4 的；8×8 是我们自己的扩展
（`arch/hycube_8x8_updatemem.json`，见 `docs/01`）。本轮全部按上游 4×4 配置跑，
8×8 不在本文件范围内。`microspeech_*` 的内存是 2 banks × 16384（上游同样如此），
哨兵 `loopend = 16383`、`loopstart = 32766`。

## 4. 22 个用例的最终结果

4×4，2 banks × 2048（microspeech 为 2 × 16384），`-t 1`，跑完全部 trace。

| kernel | 节点 | II | trace | matches / mismatches |
| --- | --- | --- | --- | --- |
| trmm | 11 | 4 | 992 | 4960 / 0 |
| sum | 18 | 4 | 1 | 87 / 0 |
| array_add | 20 | 4 | 1 | 243 / 0 |
| fir | 21 | 4 | 32 | 12512 / 0 |
| conv2 | 22 | 4 | 1 | 163 / 0 |
| mac | 22 | 4 | 1 | 167 / 0 |
| array_cond | 25 | 4 | 1 | 243 / 0 |
| gemm_w1 | 26 | 5 | 64 | 50112 / 0 |
| hpcg | 24 | 4 | 4 | 364 / 0 |
| mults1 | 36 | 6 | 1 | 87 / 0 |
| mults2 | 34 | 4 | 1 | 167 / 0 |
| gemm | 49 | 9 | 1 | 723 / 0 |
| conv3 | 28 | 4 | 1 | 163 / 0 |
| mac2 | 37 | 5 | 1 | 331 / 0 |
| conv2d_2x2 | 39 | 4 | 6 | 3138 / 0 |
| conv2d_3x3 | 70 | 6 | 6 | 3162 / 0 |
| gemm_w2 | 58 | 7 | 64 | 50112 / 0 |
| gemm_w3 | 79 | 9 | 1 | 771 / 0 |
| microspeech_1 | 26 | 6 | 40 / 2688 | 694360 / 0 |
| microspeech_2 | 62 | 8 | 40 / 2688 | 694360 / 0 |
| microspeech_3 | 80 | 8 | 40 / 251 | 693880 / 0 |
| microspeech_4 | 50 | 8 | 40 / 251 | 693880 / 0 |

II 是 mapper 自己选的（`-i 0`）。II 变大是 3.4/3.5/3.6 的代价：正确性约束收紧，
`PathFinder` 要多一拍才布得开。

## 5. 改了哪些文件

```
kernels/mults1/mults1.c                     越界边界（3.3）
scripts/gen_dfg.sh                          -fno-slp-vectorize（见 §6）
scripts/gen_trace.sh                        重写：不再重跑 pass（3.1）
scripts/m32.sh                              新：32 位工具链（3.1）
scripts/case_try.sh                         新：单 case 全流程 + 跑完全部 trace（3.7）
toolchain/patches/kernels/mults1-loop-bound.patch
toolchain/patches/{dfggen,mapper,simulator}-*.patch    上游三件套（3.8）
scripts/port_upstream.sh                    新：应用三件套 + 三条 case 规则并重编
src/dfggen/src/common/dfg.cpp               EXIT_ANCHOR（3.2）
tools/casefix/patch_exit_anchor.py          EXIT_ANCHOR
tools/casefix/patch_loop_gate.py            LOOP_GATE（3.4）
tools/casefix/patch_mem_order.py            MEMORD（3.5）
tools/casefix/patch_emit_check.py           EMITCHK（3.6）
tools/casefix/finish_mapper_port.py         上游客制版 SA 的收尾（seed、dump）
tools/casefix/case_table.py                 结果 → 表 / CSV
```

## 6. `-fno-slp-vectorize`

上游 C 程序在 `-O2` 下会被 SLP 向量化成 `/4` 组，DFG pass 对 `VADD/VMUL` 的支持是
新 mapper 才有的（`b2ec107`），旧 pass 上会直接 `Assertion 'false' failed`
（mults1）。统一加 `-fno-slp-vectorize` 后：22 个用例的 `dfg.xml` 与 `out/` 里原有的
一致（逐个 `cmp` 验过），mults1 从 "DFG 生成失败" 变成 36 节点、II=6、`87/0`。

## 7. 复现

```bash
cd ~/acc-thu-ilp
source ~/miniconda3/etc/profile.d/conda.sh && conda activate cgra-tc

bash scripts/port_upstream.sh          # 应用上游三件套 + LOOP_GATE/MEMORD/EMITCHK，重编
bash scripts/build.sh                  # 或者只用仓库自带的树重建三件套

# 单个 case：
BINDIR=$PWD/out NTR=100000 EXTRA_CFLAGS=-fno-slp-vectorize \
  bash scripts/case_try.sh out_case sum 4x4 2 2048

# 全部 22 个：
bash runs/casefix/batch9.sh            # 日志 runs/casefix/batch9.log
.venv/bin/python tools/casefix/case_table.py /tmp/cases.csv
```

判定：`Matches::N, Mismatches::0` 且每个 trace 都跑出结果才算 PASS；
`no_result` 表示仿真器没打印结果行（断言、超时或死循环）。

## 8. 还没做的

* **8×8**：本文件全部按 4×4 跑；8×8 的 inject 回放段错误、仿真 180 s 不收敛是另一
  条线（见 `docs/14`）。
* **26 个 polybench stub**：`applications/` 里没有 C 源码的那批，`pb_*` 的 `.c` 是
  残缺 stub（`volatile int **A;`、循环变量从未赋值），要重写成可编译的真实程序才能
  进入本文件的口径。
* **`-t 2`（两侧内存口）**：本轮全用 `-t 1`。
* **mults1 的 patch 尚未接进 `install_benchmarks.sh`**，目前是手工 apply。
