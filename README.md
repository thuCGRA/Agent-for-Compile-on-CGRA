# acc-thu：CGRA 编译器的可信最小骨架

把 [Morpher](https://github.com/ecolab-nus/morpher)（开源的 CGRA 编译 + 仿真框架）里**属于上游原版**的三件东西，
裁成一个自包含、可端到端跑通、约 4 MB 源码的工程：

| 阶段 | 组件 | 作用 |
|---|---|---|
| 前端 | **DFG 生成**（LLVM pass）| C 内核 → 数据流图 XML + 变量基址表 |
| 中端 | **映射**（mapper）| DFG + 硬件描述 → 布局布线 → 配置包（bitstream）|
| 后端 | **仿真**（simulator）| 配置包 + 数据 trace → 逐周期执行 → 与参考数据比对 |

**不包含**：LLM 映射、QuickMapper、`PartPredLight`、应用集（applications/）、AES/pedometer 等
演示工程。这些都不在上游 9a9dce7 里，或者不属于编译器主线，见 [PROVENANCE.md](PROVENANCE.md)。

## 快速开始

```bash
bash scripts/build.sh        # 编译三件套 → out/
bash scripts/run_all.sh                    # kernels.tsv 里全部 48 个
bash scripts/run_all.sh array_add mac trmm  # 只跑指定的几个（约 22 s）
```

`run_all.sh` 的输出（在 `sutong_103:~/acc-thu` 上实测）：

```
kernel     nodes  II   map        sim
array_add  20     4    ok         PASS
mac        22     4    ok         PASS
trmm       11     4    ok         PASS

全部通过
```

## 目录

```
acc-thu/
├── src/
│   ├── dfggen/          LLVM pass：C → DFG（上游 Morpher_DFG_Generator，去掉 benchmarks）
│   ├── mapper/          布局布线（上游 Morpher_CGRA_Mapper，去掉 applications/json_arch）
│   └── simulator/       周期级仿真器（上游 hycube_simulator/src）
├── arch/                硬件描述（ADL JSON）        → docs/01-architecture.md
├── kernels/             48 个上游 testcase + benchmarks.tsv / kernels.tsv
├── scripts/             全流程 bash，每个脚本只做一件事
├── tools/
│   ├── sol/             标准化层：Solution / evaluate / adapt    → docs/12-interface.md
│   ├── pins/            往 mapper 里注入放置（--pins/--pins_mode，含 fail-fast）
│   └── ilp/             CP-SAT 放置与端口级布线（不进主流程，实验用）
├── toolchain/
│   ├── patches/         对上游源码的全部改动（目前只有 1 个 2 行的 patch）
│   └── include32/       32 位 glibc 头的空壳（见 docs/02-dfg.md）
├── out/                 所有产物（每个 kernel 一个目录）
└── docs/                四篇说明
```

## 脚本

按流水线顺序，每个都能单独跑、单独调：

| 脚本 | 用法 | 输入 → 输出 |
|---|---|---|
| `build.sh` | `bash scripts/build.sh` | 源码 → `out/{libdfggenPass.so,cgra_xml_mapper,hycube_simulator}` |
| `gen_dfg.sh` | `bash scripts/gen_dfg.sh <k> [banks] [banksize]` | `kernels/<k>/<k>.c` → `out/<k>/{dfg.xml,mem_alloc.txt,*.dot}` |
| `inject_mem.sh` | `bash scripts/inject_mem.sh <k> [banks] [banksize]` | `mem_alloc.txt` + `arch/hycube_4x4_updatemem.json` → `out/<k>/arch.json` |
| `gen_trace.sh` | `bash scripts/gen_trace.sh <k>` | `kernel.c` → `out/<k>/trace_0.txt`（真跑一遍程序记录访存） |
| `case_try.sh` | `BINDIR=… NTR=… bash scripts/case_try.sh <tag> <k> <grid> <nb> <bs>` | 用指定二进制组跑一个用例并仿真前 N 个 trace |
| `m32.sh` | `source scripts/m32.sh && m32_setup` | 32 位宿主工具链（缺 `lib32stdc++-9-dev` 时自动取头文件到 `build/sysroot32/`） |
| `port_upstream.sh` | `bash scripts/port_upstream.sh` | 从 `src/` 重建修好用例的三件套，输出到 `runs/casefix/bin_up`（不动 `out/`） |
| `build_split.sh` | `bash scripts/build_split.sh` | 在上一步之上打「分步布线」补丁，输出到 `runs/casefix/bin_split`（不带 pin 时行为与 `bin_up` 相同） |
| `map.sh` | `bash scripts/map.sh <k> [method] [II] [x] [y]` | `dfg.xml` + `arch.json` → `out/<k>/m<method>/`（含 `.bin`） |
| `sim.sh` | `bash scripts/sim.sh <k> [method] [mem]` | `.bin` + `trace_0.txt` → `Matches/Mismatches` |
| `run_all.sh` | `bash scripts/run_all.sh [k...]` | 以上串起来，打表 |
| `eval.sh` | `bash scripts/eval.sh <k...>` 或 `--all-m0` | 唯一判定入口：`tools/sol/evaluate.py`，L2/L0 各跑一遍 |

环境变量：`METHOD=1` 换模拟退火（`METHOD=1 bash scripts/run_all.sh mac`），`CONDA_ENV=xxx` 换 conda 环境，
`FREEDOMS="L2"` 只跑一种自由度。

`scripts/e2e_plan_a.sh` / `e2e_plan_b.sh` 是历史脚本（II 一个是输入、一个是输出），
判据不统一，已被 `eval.sh` + `tools/sol` 取代，保留只为对照。

## kernel 清单

上游 Morpher 的全部 testcase 都已装进来：**48 个**（按内容 sha256 去重后的数量；
`polybench/trmm/` 下 12 个是 `polybench/` 根目录同名文件的逐字节副本，已略去）。

* `scripts/benchmarks.tsv` —— 权威清单，三列 `kernel<TAB>函数名<TAB>上游相对路径`，
  并标了每个 case 属于哪一组（cgrame / morpher / opencgra / pace / woset）。
* `scripts/kernels.tsv` —— 由它生成的、`run_all.sh` 实际迭代的两列表。
* `bash scripts/install_benchmarks.sh` —— 按清单从上游重新拷一遍（幂等）。

| 组 | kernel | 说明 |
|---|---|---|
| morpher_benchmarks | `array_add` `array_cond` `hpcg` `trmm` | 上游 `run_all.sh` 的四个主力 |
| cgrame_microbench | `mac` `mac2` `sum` `conv2` `conv3` `mults1` `mults2` | 循环都写在 `main` 里，所以 `-fn main` |
| opencgra_benchmarks | `fir` | 源文件叫 `kernel.c`，函数名 `kernel` |
| pace_benchmarks | `gemm` `conv2d_2x2` `conv2d_3x3` | `conv2d` 的两个滤波尺寸是两份不同源文件 |
| woset / gemm | `gemm_w1` `gemm_w2` `gemm_w3` | 三档 SIZE，源文件都叫 `gemm.c` |
| woset / microspeech | `microspeech_1..4` | 要 `param_conv.txt` / `param_fc.txt` 和 `kernels/microspeech_test_data/` |
| woset / polybench | `pb_2mm` … `pb_trmm_u`（26 个） | **上游 DFG pass 不支持**，见下 |

`kernels/<k>/<k>.c` 与上游 `Morpher_DFG_Generator/benchmarks/` 下的文件逐字节相同
（`install_benchmarks.sh` 只做拷贝，不改内容）。

### 实测：22 个能跑通 DFG，16 个端到端零失配

`bash scripts/run_all.sh` 在 48 个 case 上的实测（II 由 mapper 从 RecMinII 起搜，
method 0 = 上游 PathFinder）：

| 结果 | 数量 | kernel |
|---|---|---|
| 端到端通过（`Mismatches::0`） | **16** | array_add array_cond trmm mac mac2 sum conv2 conv3 mults2 fir gemm conv2d_2x2 conv2d_3x3 gemm_w1 gemm_w2 gemm_w3 |
| DFG/映射通过、仿真有失配 | 5 | hpcg(1) mults1(4) microspeech_1(无结果行) microspeech_2(4) microspeech_4(502) |
| 映射失败 | 1 | microspeech_3 |
| **DFG pass 不支持** | **26** | 全部 `pb_*`（polybench） |

polybench 那 26 个的源码用 `volatile int **A; A[i][k]` 这种二级指针，而上游 DFG pass
假定每次访存的基址都是"命名数组上的 GEP"，遇到 `int**` 会在
`DFG::UpdateSPMAllocation` 里对空指针解引用。本工程把那里改成 `report_fatal_error`
并给出可读提示（而不是段错误），同时保留 `DFG::getTransferVariables` /
`DFG::SetBasePointers` 里的空指针防御。**这不是把 polybench 跑通**：静态 SPM 地址模型
本来就没法表达动态二级指针。要用 polybench 得先把数组展平成一维（`int *A`）。

## 标准化接口（tools/sol）

映射结果现在只有一种定义：`cgra-solution/1`（`tools/sol/schema.py`），带三种自由度。

| 自由度 | 解里有什么 | 怎么注入 | 谁定 II |
|---|---|---|---|
| L0 | 只有 `(x,y)` | `--pins_mode 2` | mapper |
| L1 | `(x,y,t)` 相位 | `--pins_mode 6` | 求解器 |
| L2 | `(x,y,t)` + 端口级布线 | `--pins_mode 6 --port-path` | 求解器 |

判定也只有一个入口：`tools/sol/evaluate.py`（输出 `cgra-report/1`，退出码 0 通过 / 1 被拒 /
2 值错 / 3 环境问题）。注入了解就**不再 `II++` 重试**（`tools/pins/patch_failfast.py`），
失败原因会显式打出来，不会被后续轮次掩盖。

```
bash scripts/eval.sh array_add mac                                  # L2 与 L0 各跑一遍
.venv/bin/python tools/sol/adapt.py baseline --kernel out/array_add -o seed.json
.venv/bin/python tools/sol/adapt.py project seed.json --freedom L0 -o seed_l0.json
.venv/bin/python tools/sol/adapt.py evoplace seed_l0.json -o place.json
```

实测：5 个主力 kernel（array_add/mac/fir/conv2/trmm）两种自由度全 PASS；
`out/*/m0` 下 15 个 4×4 kernel 里 10 个的 `routeInfo.log` 能回放成自己的结果，
5 个不能——**seed 必须逐个验证**，否则进化算法会从错的起点出发。
细节见 [docs/12-interface.md](docs/12-interface.md)。

## 两阶段流水线（tools/pipe）

映射拆成 placing 与 routing 两段，中间只传 `cgra-solution/1`（即
[tools/sol](tools/sol) 的 `Solution`）。详细契约见 [docs/13-pipeline.md](docs/13-pipeline.md)。

```
python tools/pipe/run.py --kernel out/array_add --placer ilp --router delegate --spatial --ii 4
python tools/pipe/run.py --kernel out/array_add --placer file --place cand.json --router mrrg --ii 4
```

| 阶段 | 可选后端 | 输出 freedom |
| --- | --- | --- |
| placing | `baseline` / `astar` / `sa` / `ilp` / `spread` / `file` | `L0`（只有 x,y）或 `L1`（x,y,t） |
| routing | `delegate`（交 mapper 的 A*） / `mrrg`（CP-SAT 端口级布线） | `L2` |

实测（array_add, II=4）：`ilp --spatial + delegate`（L0）得 `243/0` PASS；
把相位写死（L1）或自己布线（L2）都退化成 `223/20`。原因与结论见 docs/13 §5。

组合矩阵（5 kernel × 3 placing × 2 routing）一条命令跑完，每格都走同一个判定器：

```bash
export CP_SAT_THREADS=1 CP_SAT_SEED=0 SA_SEED=0   # 不固定这两个就不可复现
python tools/pipe/matrix.py --kernels array_add mac fir conv2 trmm \
    --placers astar sa ilp --routers delegate mrrg --solve-time 60 --out runs/matrix
```

结果见 [docs/13-pipeline.md](docs/13-pipeline.md) §8。三个要点：`astar` 与 `sa` 的放置逐节点
相同（SA 在初始映射合法时直接退出，退火没启动，所以要拿它当独立基线得先修这件事）；
`delegate` 会自己重解相位，因此测不出 placing 的好坏；`mrrg` 是唯一能改进 A\* 的布线器
（array_add `223/20` → `242/1`）。

## 测试用例

`kernels/` 的 22 个 C 用例全部可以从源码编译、映射、仿真通过（判据 `Mismatches::0` 且
`Matches` 非 0），见 [docs/15-cases.md](docs/15-cases.md)。

```bash
bash scripts/install_benchmarks.sh        # 从上游拷 .c，并打已知源码修复（mults1 越界）
bash scripts/gen_dfg.sh <k> && bash scripts/gen_trace.sh <k>
bash scripts/map.sh <k> && bash scripts/sim.sh <k>
```

五条规则是跑通用例的前提，已做进代码与脚本，可用环境变量关掉做对照：

| 规则 | 位置 | 开关 | 解决的现象 |
| --- | --- | --- | --- |
| trace 必须用生成 DFG 那次 pass 的插桩 IR | `scripts/gen_trace.sh` | — | 地址错位（指针型 live-in 的基地址烧在 IR 里） |
| live-out / loopEnd 插在退出块入口 | `src/dfggen/src/common/dfg.cpp`（`EXIT_ANCHOR`） | — | hpcg 记录到错误的后运行数据 |
| 下一次迭代的 LOAD 必须看到这一次迭代的 STORE | `src/mapper`（`MEMORD`） | `MEM_ORDER=0` 关；`1`（默认）同拍时按仿真器的 tile 顺序；`2` 禁止同拍 | gemm_w3 同拍先读后写。默认规则依赖仿真器的遍历顺序，`2` 不依赖但有两个用例映射不出来，见 docs/15-cases.md 3.5 |
| 同一值不能同拍既写方向寄存器又直通该方向交叉开关 | `src/mapper`（`EMITCHK`） | — | 发射器断言失败（gemm_w1、microspeech_2） |
| 循环启动相位（首周期是相位 II-1） | `src/mapper`（`LOOP_GATE`） | `LOOP_GATE=0` | sum 的 SELECT 两操作数同拍有效 |

`microspeech_*` 用 2 banks × 16384 字（其余 2 × 2048）。`scripts/lib.sh` 的 `OUT` 现可由
`ACC_OUT` 覆盖，新旧二进制组可以共存。

## 放置与布线分两步做（PathFinder）

PathFinder 一趟做完放置和布线是 22/22。把它自己的放置拿出来、布线单独做一步，补之前只有 4/22；
现在是 **22/22、II 相同、0 错值，13 个比特流逐字节相同**。差在哪、怎么补的见
[docs/16-split.md](docs/16-split.md)。

```bash
bash scripts/build_split.sh               # → runs/casefix/bin_split/
# 第一步：放置。PLACEDUMP=1 让 mapper 打印它的放置（### PLACE node x y t lat）
# 第二步：布线。放置文件每行 `node x y t [lat]`，不含任何走线
runs/casefix/bin_split/cgra_xml_mapper -d dfg.xml -j arch.json -x 4 -y 4 -i <II> \
    -t HyCUBE_4REG -m 0 --pins pins.txt --pins_mode 7
```

| 布线这一步缺的东西 | 补法 | 影响的用例 |
| --- | --- | --- |
| 多轮协商（原来每条边只布一次） | `--pins_mode 7`：照用原生的估计 + 布线 + 协商循环，只把每个节点的候选收窄到给定位置 | 4/22 → 20/22 |
| A\* 每个（端口, 拍）只留最便宜的标签，绕路的走法先把每拍 4 跳的预算用光 | 失败后按"跳数优先"重搜一遍（`SPLIT_HOPSAFE=0` 可关） | gemm |
| 发射器合法性检查不参与协商 | 检查不过时给冲突端口加历史代价、再来一轮（`SPLIT_EMITNEG=0` 可关） | fir |
| 放置失败时悄悄 II+1 重做 | 所有 pin 都带相位时失败即停，不换 II | fir、gemm（补之前"成功"在 II 5、10 上） |

交接必须带相位：只给 `x y` 是 17/22（4 个升了 II、1 个出错值）；绝对时刻 `lat` 可给可不给，
22 个比特流相同。剩下 9 个比特流不同的用例，是一起做在最终 II 上协商过两轮的那些；把那一轮留下的
1–6 个端口的历史代价读回来（`HISTLOAD`，实验开关，不属于交接格式）就 22/22 逐字节相同。
放置来自别的算法（CP-SAT、SA）时这条布线通路能不能同样 22/22，还没测。

## 布局 × 布线的六种组合（22 个用例）

布局 {PathFinder, SA, CP-SAT} × 布线 {PathFinder（`--pins_mode 7`）, MRRG}，交接只含 `节点 x y 相位`，II 由布局决定。脚本 `tools/pipe/grid22.py`，结果 `runs/grid22/table.csv`（长表）与 `runs/grid22/table_wide.csv`（每用例一行），完整实验说明与表格见 [exp/2026-12-03-place-route-grid/README.md](exp/2026-12-03-place-route-grid/README.md)。

| 组合 | 通过 | 失败的去向 |
|---|---|---|
| PF + PF | 22/22 | |
| SA + PF | 22/22 | |
| PF + MRRG | 13/22 | 9 个布线 900 s 内无解 |
| SA + MRRG | 13/22 | 9 个布线 900 s 内无解 |
| CP-SAT + PF | 7/22 | 14 个布不通，1 个有错值 |
| CP-SAT + MRRG | 14/22 | 5 个证明无解，2 个超时，1 个有错值 |

每格 1 次，6 个用例并行，时间只能比量级；≥49 节点的 7 个用例只有 PF 布线能过。

## 三件套版本

| 组件 | 编译者 | 版本 | 为什么是这个 |
|---|---|---|---|
| dfggen | conda `clang` | LLVM/Clang 10.0.1 | pass 与 `opt` 必须同一个 LLVM 版本 |
| mapper | conda GCC | 7.5.0 | GCC 13 编出来解析 ADL 时踩 latent UB，直接 SIGSEGV |
| simulator | conda GCC | 7.5.0 | 同上；且必须保留 `assert`（Release 的 `-DNDEBUG` 会删掉带副作用的断言 → 死循环）|

`build.sh` 顶部有一段注释解释每个选择的来历，改动前先读它。
整套环境可以用 `conda env create -f toolchain/environment.yml` 复现（name 为 `cgra-tc`）。
生成 trace 还需要系统装 32 位 glibc 头：`sudo apt-get install -y gcc-multilib libc6-dev-i386`。

## 已知限制

1. **只能 4x4 的 HyCUBE 形状**：`src/mapper` 的 bitstream 生成（`printHyCUBEBinary`）硬编码了
   FU0/DP0 与 HyCUBE 的端口名，换架构要先改那里。
2. **ADL 表达力不足**：现有 ADL 无法描述阵列级共享寄存器堆、位置相关的多跳路由码、
   配置包模型、多周期 EX。见 `docs/01-architecture.md` 末节。
3. **bank 连线缺失**：`update_mem_alloc.py` 只往 ADL 里写 `DATA_LAYOUT`，不写 PE→bank 的连线，
   所以"哪个 PE 能访问哪个 bank"在 ADL 里其实没有权威描述。
4. **trace 是 native 生成的**：i386 目标的 C++ 标准库头在 conda 里没有，所以插桩程序用 host
   g++ 编。trace 只记 4 字节数据值，与字宽无关，但对指针运算敏感的 kernel 需复核。

## 许可

`src/` 下三个组件来自 Morpher，MIT License，Copyright (c) 2021/2023 ecolab-nus。
本工程对上游的改动全部记录在 [PROVENANCE.md](PROVENANCE.md) 与 `toolchain/patches/`。

端口级文件已升级为 `cgra-portpath/2`：每步同时记录模 II 相位 `t` 与绝对周期
`cycle`，mapper 不再倒推 wrap。旧 v1 仍兼容。折叠不变量与五 kernel 回放可运行：

```bash
.venv/bin/python tools/ilp/latency_audit.py --check --sim
```
