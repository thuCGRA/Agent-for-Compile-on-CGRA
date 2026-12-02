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

### 3.5 gemm_w3：下一次迭代的读必须看到这一次迭代的写（82/771 错值）

gemm 系列是 `A[i] = A[i] + B*C + …`，DFG 里写成内存递推
（`STORE A` 上的 `<RecParents><RecParent idx="51"/>`，51 是 `LOAD A`）：迭代 i+1 的
`LOAD` 必须读到迭代 i 的 `STORE` 写进去的值。

**哪些信息在 DFG 里，哪些不在。** 依赖关系本身在 DFG 里。两个算子落在哪一拍是
mapper 的输出。仿真器里 load/store 都在算子执行的那一拍直接访问存储器
（`CGRATile::execute` 里调 `load()`/`store()`，访存 PE 的 2 拍延迟只推迟输出值），
所以用 mapper 的绝对时刻 `lat` 写出来就是

```
gap = lat(STORE) - lat(LOAD) < II        迭代 i 的写早于迭代 i+1 的读
gap = II                                  两者同一拍
```

`gap = II` 时读到新值还是旧值，DFG 和架构描述里都没有，取决于存储器对同拍读写的
处理。仿真器一拍里按 `y` 再按 `x` 遍历 tile（`CGRA::executeCycle`），所以在仿真器里
是"STORE 的 tile 先被访问就读到新值"。真实硬件上是哪一种没有查过。

决定性实验：把同一个 bin 换成一个"按 y 逆序遍历 tile"的仿真器（`REVTILE` 临时构建），
689/82 变 771/0，而旧解从 771/0 变 689/82，差异只是次序。

**规则**（`tools/casefix/patch_mem_order.py`，标记 `MEMORD:`，在候选时隙过滤处生效），
由环境变量 `MEM_ORDER` 选择：

| `MEM_ORDER` | 规则 | 依赖什么 |
| --- | --- | --- |
| `0` | 不检查（上游行为） | — |
| `1`（默认） | `gap ≡ 0 (mod II)` 时要求 `(y_S, x_S) < (y_L, x_L)` | 仿真器的 tile 遍历顺序 |
| `2` | `gap < II` | 只用 DFG 与调度 |

每次映射成功，mapper 对每个递推对打印一行
`### MEMORD pair store= load= latS= latL= gap= ii= keyS= keyL= mode=`，
不用反推调度就能核对。

**三种规则的对照**（同一份 `dfg.xml`/`arch.json`，只换 `MEM_ORDER`，每格跑两次，
两次结果逐项相同；`runs/casefix/mo/results.csv`）。22 个用例里有内存递推对的是下面
9 个，其余 13 个三种规则下结果相同。`gap_min` 是只从 DFG 算出的下界
（`tools/casefix/mem_gap_bound.py`：LOAD 到 STORE 最长路径上的算子延迟之和）。

| kernel | gap_min | `0` | `1` | `2` |
| --- | --- | --- | --- | --- |
| fir | 3 | II 4，gap 3 | 同左 | 同左 |
| gemm | 3 | II 9，gap 3 | 同左 | 同左 |
| gemm_w1 | 3 | II 5，gap 4 | II 5，gap 4 | II 5，gap 3 |
| gemm_w2 | 6 | II 7，gap 6 | 同左 | 同左 |
| gemm_w3 | 6 | II 8，gap 8 = II，LOAD 先 → **689/82** | II 9，gap 9 = II，STORE 先 → 771/0 | **没有映射**（见下） |
| microspeech_1 | 3 | II 4，gap 4 = II，STORE 先 → 通过 | II 6，gap 3 | II 5，gap 4 |
| microspeech_2 | 6 | II 10，gap 6 | II 10，gap 6 | **3600 s 内没有结果** |
| microspeech_3 | 6 | II 8，gap 6 | 同左 | 同左 |
| microspeech_4 | 3 | II 8，gap 3 | 同左 | 同左 |

除标出的两格外全部 `Mismatches::0`。读法：

* 不加规则时，同拍读写只出现在 gemm_w3 与 microspeech_1。前者 LOAD 先，82 个错值；
  后者 STORE 先，结果是对的，但那是位置碰巧。
* 默认规则 `1` 下 gemm_w3 的映射**仍然是同拍**（gap 9 = II 9），它通过靠的是 tile
  顺序。也就是说 §4 表里 gemm_w3 这一行只对这个仿真器成立。
* 规则 `2` 在 7 个用例上 II 与 `1` 相同或更小（microspeech_1：5 对 6），映射出来的
  结果都通过，且不依赖位置。
* 规则 `2` 在 gemm_w3 上：II=8 被规则拒绝；II=9 跑了 30 轮（约 23 分钟）没有收敛，
  然后驱动因 `upperbound II reached : 9` 停止，没有再试 II=10。直接给 `-i 10` 则
  43 s 映射成功，gap 8，`771/0`；`-i 11` 同样通过。II=10 找到的 gap 是 8，小于 9，
  所以 II=9 下未必没有解，是 PathFinder 没找到：规则只在放第二个算子时过滤候选，
  对搜索没有引导。
* 规则 `2` 在 microspeech_2 上：两次都在 1800 s 的上限内没有结果。把上限放到 3600 s
  再跑一次（`runs/casefix/mo/microspeech_2/m2_long`）：II=7、II=8 被规则拒绝
  （gap_min 是 6，所以这两处不是下界不允许，是搜索到放 STORE 时已经没有合规的时隙），
  II=9 的第一轮跑了约 60 分钟没有结束，被超时杀掉。没有试过直接给更大的 II。

所以默认值保持 `1`（§4 的 22/22 是用它测的）。`2` 是更干净的条件，但现在的搜索在
两个用例上用不了它；要换成默认值，先要解决这两处（规则拒绝后放开 II 上限、让搜索
在放 LOAD 时就考虑 STORE 的时刻）。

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

上游还把 `PathFinderMapper::estimateRouting` 里的 `allowed_time_steps_for_connection`
从 30 改成了 5；移植时保留 30（`tools/casefix/patch_time_steps.py`，标记 `TS30:`），
§4 的结果是用 30 测的。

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

II 是 mapper 自己选的（`-i 0`）。这张表是 `runs/casefix/batch9.log` 那一次运行。

**表里有两类数字不是每次都一样。**

* `scripts/port_upstream.sh` 从干净的树重建后重跑全部 22 个
  （`scripts/cases_all.sh`，`runs/casefix/batch11.log`）：22/22 通过，21 行与上表逐项
  相同，microspeech_2 的 II 是 9 而不是 8。
* 原因是 DFG pass 对 microspeech_1/2/4 的输出**不是确定的**：同一份 C 源码两次
  `gen_dfg.sh` 得到不同的 `dfg.xml`（microspeech_1：常量即基地址不同；microspeech_2：
  基地址与节点顺序都不同；microspeech_4：只有基本块名不同），节点数、边数、算子
  构成都相同。其余 19 个用例的 `dfg.xml` 在四次运行里逐字节相同。microspeech_2 在
  五次独立运行里：默认规则下 II = 8、9、10，规则 `2` 下 II = 10，不加规则的那一次
  mapper 在 1800 s 上限内没有跑完（五次的 `dfg.xml` 各不相同，所以这些数不能用来
  比较规则）。同一份 `dfg.xml` 上 mapper 是确定的（26 组重复，逐项
  相同）。这个不确定性没有修。

II 相对旧结果变大的几处是 3.4/3.5/3.6 的代价：正确性约束收紧，`PathFinder` 要多
一拍才布得开。microspeech_1 的 6 是规则 `MEM_ORDER=1` 的代价（不加规则是 4，
规则 `2` 是 5，见 3.5）。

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
tools/casefix/mem_order_report.py           MEMORD 三种规则的对照表（3.5）
tools/casefix/mem_gap_bound.py              只从 DFG 算 STORE-LOAD 间隔的下界（3.5）
tools/casefix/patch_time_steps.py           TS30（3.8）
scripts/cases_all.sh                        新：全部 22 个用例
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
bash scripts/port_upstream.sh          # 上游三件套 + TS30/LOOP_GATE/MEMORD/EMITCHK，
                                       # 编到 runs/casefix/bin_up（不动 out/）
bash scripts/cases_all.sh              # 全部 22 个，日志 runs/casefix/all.log
.venv/bin/python tools/casefix/case_table.py /tmp/cases.csv runs/casefix/all.log

# 单个 case：
BINDIR=$PWD/runs/casefix/bin_up NTR=100000 EXTRA_CFLAGS=-fno-slp-vectorize \
  bash scripts/case_try.sh one sum 4x4 2 2048

# MEM_ORDER 三种规则（3.5）：
MEM_ORDER=2 bash scripts/cases_all.sh strict
.venv/bin/python tools/casefix/mem_gap_bound.py runs/casefix/all
```

`port_upstream.sh` 的产物已核对：它生成的源码树与测出 §4 那张表的树逐文件相同
（`diff -rq` 无输出，唯一差别是 3.5 里新加的 `MEM_ORDER=2` 分支与核对行），用它编出
的二进制重跑是 22/22。二进制的哈希与旧的不同，因为调试信息里记了构建目录。

判定：`Matches::N, Mismatches::0` 且每个 trace 都跑出结果才算 PASS；
`no_result` 表示仿真器没打印结果行（断言、超时或死循环）。

## 8. 还没做的

* **8×8**：本文件全部按 4×4 跑；8×8 的 inject 回放段错误、仿真 180 s 不收敛是另一
  条线（见 `docs/14`）。
* **26 个 polybench stub**：`applications/` 里没有 C 源码的那批，`pb_*` 的 `.c` 是
  残缺 stub（`volatile int **A;`、循环变量从未赋值），要重写成可编译的真实程序才能
  进入本文件的口径。
* **`-t 2`（两侧内存口）**：本轮全用 `-t 1`。
* **DFG pass 对 microspeech_1/2/4 不确定**（§4）：同一份源码两次生成的 `dfg.xml`
  不同，microspeech_2 的 II 因此在 8 到 10 之间变化，有一次 1800 s 内没有映射出来。
* **`MEM_ORDER=2`**（3.5）：gemm_w3 与 microspeech_2 在现有搜索下映射不出来；
  默认规则 `1` 下 gemm_w3 的通过依赖仿真器的 tile 遍历顺序，真实硬件上同拍读写
  的结果没有查过。
