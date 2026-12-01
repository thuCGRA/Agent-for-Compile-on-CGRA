# 两阶段映射流水线（placing / routing）

`tools/pipe/` 把"映射"拆成两个可独立替换的阶段，中间只传一个 `cgra-solution/1`
对象。上一版的问题是六套私有格式、`t` 有三种含义、II 有时是输入有时是输出；
本文档定义唯一的接缝。

```
Problem ──> placing ──> Solution(freedom=L0|L1) ──> routing ──> Solution(L2) ──> evaluate ──> Report
             │                                        │
             └ baseline / ilp / spread / file          └ delegate / mrrg
```

## 1. 唯一的 IR 就是 `Solution`

没有"中间格式"再转一次：`Solution` 同时是放置阶段的输出、布线阶段的输入、
进化算法的基因型、evaluate 的入参、`solution.json` 的全部内容。

```json
{
  "schema": "cgra-solution/1",
  "kernel": "array_add", "arch": "arch.json", "xdim": 4, "ydim": 4,
  "freedom": "L2", "ii": 4,
  "placement": [{"node": 11, "x": 0, "y": 1, "t": 2}, ...],
  "routing":   [{"src": 4, "dst": 5, "operand": "I2",
                 "path": [[2,0,2,"FU0.DP0_T"], [2,0,2,"TREG_RO"], ...]}],
  "metrics": {"hops": 28, "regs": 13}, "provenance": {"solver": "baseline"}
}
```

三条不变量（`tools/sol/schema.py::Solution.validate`）：

| freedom | `t` | `routing` | 含义 |
| --- | --- | --- | --- |
| `L0` | 全部 `-1` | 必须为空 | 只定了 PE，相位与 II 都还没定 |
| `L1` | 全部 `>=0` | 必须为空 | 相位已定，**II 因此也是定的** |
| `L2` | 全部 `>=0` | 每条边一条端口链 | 连值怎么走都定了 |

## 2. 阶段契约

**placing** 输入 `Problem`（kernel 目录解析一次：dfg/arch/xdim/ydim/mem/节点与 op），
输出 `Solution`，`freedom` 只能是 `L0` 或 `L1`。

**routing** 输入 `Solution`（`L0` 或 `L1`），输出 `L2` 或者 `None`：

- 返回 `None` 表示 **delegate**：布线交给 mapper 自己的 A*；若放置是 `L0`，
  相位也由 mapper 的估计器定。这是唯一允许"下游决定相位"的形态。
- 返回 `Solution` 表示显式布线。**router 不能凭空造相位**：拿到 `L0` 就报
  `RouteError`，因为 `t` 是放置阶段的答案，router 补不出来。

**evaluate** 把 freedom 翻成注入方式，跑 mapper + 仿真器，返回 `cgra-report/1`：

| freedom | mapper 注入 |
| --- | --- |
| `L0` | `--pins p.txt --pins_mode 2`（只比 x,y） |
| `L1` | `--pins p.txt --pins_mode 6`（落位+定相位，mapper 只布线） |
| `L2` | `--pins_mode 6 --port-path pp.txt`（连布线一起给） |

fail-fast 保证"给定的解只在这个 II 上有效"：注入模式下 mapper 不再 `II++` 重试，
而是打印 `FAILFAST: infeasible at II = N, not retrying` 并 `return 2`。
因此 **II 的扫描责任从 mapper 移到流水线驱动方** —— 这正是"II 到底是谁的输出"
这个老问题的答案。

## 3. 后端注册表

`tools/pipe/placing.py::PLACERS` 与 `tools/pipe/routing.py::ROUTERS` 都是
`name -> callable(prob, sol, **kw)` 的字典，加一个后端就是加一个函数：

| placing | 策略 | 输出 |
| --- | --- | --- |
| `baseline` | 从 mapper 自己的 `*.routeInfo.log` 抬进 IR | `L1` |
| `ilp` | CP-SAT（`tools/ilp/ilp_mapper.py`） | `L1`，`--spatial` 时 `L0` |
| `spread` | 哑放置：mem op 进 x=0 列，其余轮转 | `L0`（用来证明接口能吃任何输入） |
| `file` | 读 `solution.json`（**进化算法的入口**） | 随文件 |

| routing | 策略 | 输出 |
| --- | --- | --- |
| `delegate` | 不做，交 mapper 的 A* | `None` |
| `mrrg` | CP-SAT 端口级 MRRG（`tools/ilp/mrrg_router.py`） | `L2`（同 PE 同拍折叠成 sink 端口） |

## 4. 实测（array_add，20 节点，II=4）

| placing | routing | 注入 | 结果 |
| --- | --- | --- | --- |
| `baseline` | `delegate` | L1 | `223/20` |
| `baseline` | `mrrg` | L2 | `223/20` |
| `ilp` | `delegate` | L1 | `223/20` |
| `ilp --spatial` | `delegate` | L0 | **`243/0` PASS**（mapper 用了 168 s） |
| `ilp` | `mrrg` | L2 | `mrrg_router INFEASIBLE edges=23` |
| `spread` | `delegate` | L0 | mapper 拒绝（哑放置本就该被拒） |

五 kernel 的 `baseline` 组合：

| kernel | `delegate`(L1) | `mrrg`(L2) |
| --- | --- | --- |
| array_add | 223/20 | 223/20 |
| mac | 165/2 | 仿真超时 |
| fir | `infeasible at II = 4` | 仿真超时 |
| conv2 | 153/10 | `mrrg_router INFEASIBLE` |
| trmm | 5/0 PASS | 5/0 PASS |

## 5. 结论：可行，但耦合点是 `(t, II)` 而不是文件格式

1. **接口本身已经打通**：同一个 `Solution` 在四种 placing、两种 routing、三种注入
   之间自由组合，每一段失败都能定位到具体阶段（`stage=placement|route|inject|sim`）。
2. **唯一 PASS 的臂是 L0**：放置只给 `(x,y)`、相位留给 mapper 的 A*。
   一旦把相位写死（L1），同一份基线放置 + 基线路线，mapper 自己反而布不出来
   （`223/20`）——说明瓶颈是 A* 的贪心，不是 IR 的表达力。
3. **`L1` 会锁死 II**：fir 在 II=4 注入失败，而它自己的基线解在 II=4 是可布的
   （基线 routeInfo 就是 II=4 的解）。所以"解在 II=4 存在"不等于"A* 能在 II=4 找到"。
   要在 L1 上搜，必须由驱动方扫 II，并且放置阶段就要按目标 II 求解。
4. **`L2` 的布线正确性仍是未解问题**：`mrrg` 能复现基线的端口与相位，却仍在
   array_add 上算出 20 个错值（交叉开关抢占 / `ALU_I` 语义），fir/mac 的 bin 会让
   仿真器不收敛。这不是接口问题，是模型保真度问题。

## 6. 给进化算法的用法

placing 与 routing 可以分别进化，因为两者之间的交换物就是一个 JSON：

```
# 只进化 placing：给 (x,y)，相位与 II 由 mapper 决定（慢，但最难出错）
python tools/pipe/run.py --placer file --place cand.json --router delegate --out-dir runs/c1

# 固定 placing 与相位，只进化 routing（快，mrrg 出解后仿真）
python tools/pipe/run.py --placer file --place cand.json --router mrrg --ii 4
```

- 基因型 = `Solution.placement`（`(x,y)` 或 `(x,y,t)`），突变必须保持 invariable：
  `L0` 不许出现 `t>=0`，`L1` 不许改 `ii`。
- 适应度只读 `report.fitness`（字典序 `(correctness, ii_used, lat, regs, hops, wall_total)`），
  不要自己拿 stdout 再拼一套。
- 一次评估 = 一次 `run.py`；失败不重试（fail-fast 已经把"这个解不行"变成确定的事实）。

## 7. 缺口

- `lat` 目前恒为 `None`（仿真器不报延迟）。
- `L0` 的 mapper 搜索可以到分钟级（array_add 168 s），进化迭代前必须做缓存/剪枝。
- `mrrg` 的 `--allow-long` 会让 mapper 接受寄存器步数超过 `II-1` 的边，但仿真可能不收敛。
- 8×8 架构的注入回放在 `resolvePort` 上段错误（未修）。
- `spread` 只作接口烟测，不代表任何有意义的放置质量。

## 8. 组合矩阵：placing × routing（5 个 kernel，30 格）

`tools/pipe/matrix.py` 把 `{placing} × {routing} × {kernel}` 一次跑完，每格都走同一个
`evaluate.py`，所以数字可比。每个 kernel 先跑一行 `native`——把 mapper 自己的解按 L2 回放，
它是"这条路本身能通"的参照。

```bash
export CP_SAT_THREADS=1 CP_SAT_SEED=0 SA_SEED=0      # 见 §8.3：不固定这两个就不可复现
.venv/bin/python tools/pipe/matrix.py \
    --kernels array_add mac fir conv2 trmm \
    --placers astar sa ilp --routers delegate mrrg \
    --solve-time 60 --out runs/matrix
```

### 8.1 新增两个 placing 后端

| 名字 | 是什么 | 输出自由度 |
| --- | --- | --- |
| `astar` | 用 mapper 自己的 PathFinder 跑一遍 `-m 0`，把它的 `routeInfo.log` 读回 IR；相位是它估出来的 | L1 |
| `sa` | 用 C++ 退火器跑一遍 `-m 1` | L1 |

`SAMap()` 一旦初始映射合法就直接 `return true`，**一条 log 都不写**（`*-SA.routeInfo.log`
永远是 0 字节）。所以这个树给它加了 `dumpSAPlacement()`，在成功返回前把
`dfg_node_placement` 打到 stdout：

```
### SAPIN 20 20 20          # 条数 / sortedNodeList / dfg 节点数
SAPIN 5 PE_MEM_X0_Y0-T3 11  # node / PE 名 / 绝对 latency
```

PE 名字有两种形态：memory PE 是 `PE_MEM_X0_Y1-T3`，ALU PE 是 `PE_X2|_Y0|-T1`。
**必须先把 `|` 剥掉**再读 x/y；否则只能解析到 memory 节点（第一版矩阵就这样得出
"SA 只映射 7/20"的错误结论，实际是 20/20）。

### 8.2 结果（确定性设置）

`PASS 数字 = matches/mismatches`；`inf` = 注入不可行（fail-fast 拒绝）；`TO` = 仿真超时
（90 s）；`ref` = 注入被接受但 mapper 拒绝布线。带 `*` 的两格来自 8 线程那轮（该 kernel
没进确定性重跑）。

| kernel (nodes) | native | astar+d | astar+m | sa+d | sa+m | ilp+d | ilp+m |
| --- | --- | --- | --- | --- | --- | --- | --- |
| trmm (11) | 5/0 | 5/0 | 5/0 | 5/0 | 5/0 | 5/0 | 5/0 |
| array_add (20) | 243/0 | 223/20 | 242/1 | 223/20 | inf | 223/20 | inf |
| mac (22) | 167/0 | 165/2 | TO | 165/2 (II=5) | ref | 165/2 | 165/2 |
| conv2 (22) | 163/0 | 153/10 | inf | 153/10 | inf | TO* | inf* |
| fir (21) | 391/0 | inf | TO | inf | TO | **391/0** | **391/0** |

30 格流水线里只有 8 格 PASS：trmm 六格全过，加上 fir 的 `ilp × {d, m}`。参考行 5/5 PASS、
每格 0.2 s。

### 8.3 同样参数跑两遍，6 个格子会翻转

第一轮与第二轮（`CP_SAT_THREADS=8` 默认、`--solve-time 45`）同参不同果：

| 格子 | 第一轮 | 第二轮 |
| --- | --- | --- |
| array_add astar+m | 223/20 | mapper 拒绝布线 |
| array_add ilp+d | 223/20 | 仿真器无输出 |
| mac astar+m | 165/2 | 仿真超时 |
| mac sa+d | infeasible@4 | mapper 拒绝 |
| mac sa+m | infeasible@4 | mrrg UNKNOWN |
| fir ilp+d | **391/0 PASS** | infeasible@4 |

两个来源：

1. `tools/ilp/ilp_mapper.py`、`tools/ilp/mrrg_router.py` 默认 `CP_SAT_THREADS=8`；
   多 worker 的 CP-SAT 解不唯一，`random_seed` 也不保证。`CP_SAT_THREADS=1 CP_SAT_SEED=0`
   后同一格稳定。
2. `SimulatedAnnealingMapper.cpp:419/463` 用 `std::random_device` 播种、`:903` 用
   `std::chrono::system_clock::now()`，**SA 本身不可复现**，mac 上还会让 mapper 直接
   SIGABRT（`-m 1` rc=-6）。已加 `saSeed()`：`SA_SEED=<n>` 固定，不设保持原行为。
   `SA_SEED=0` 连跑两次 SAPIN md5 相同（`853da19b27da`），不设两次不同。

### 8.4 怎么读这张表

1. **评测通路没问题**：`native` 5/5 PASS、0.2 s，说明 `routeInfo → IR → --port-path → 仿真`
   这条链是逐字节忠实的。
2. **`astar` 与 `sa` 不是两个独立基线**：四个 kernel 上逐节点完全相同，mac 上只有 7 个
   节点差 `(x,y)`、4 个差 `t`。原因就是 §8.1 那句——初始映射合法时退火根本没启动。
   想要真退火，得先让它无效启动（改 `isCurrMappingValid` 的判据或强制跑温度链）。
3. **相位被钉死后，A\* 布线复现不出自己原来的布线**：array_add `223/20`、conv2 `153/10`、
   mac `165/2`，三次运行逐字相同。不是随机，是 A\* 在给定 `(x,y,t)` 下选的路与它自己
   原来的路不同，而 TREG 停车圈数本身是语义的一部分（多一圈少一圈都坏）。
4. **`mrrg` 是唯一能改进 A\* 的布线器**：array_add 上 `242/1`，比 A\* 布线的 `223/20`
   少 19 个错值；trmm 全通。但 conv2/array_add 的 ilp 放置注入仍然 INFEASIBLE。
5. **只有 trmm（11 节点）全组合通过，fir 只被 ILP placing 救回来**（391/0，两个 router
   都过）。II=4 下资源太紧是主因，不是接口。

### 8.5 对"placing / routing 分别进化"的含义

- 接口成立：一个 JSON 进、一个 report 出，30 格没有一格是格式错误。
- 但两个臂今天不独立：`routing=delegate` 会自己重解相位（等于忽略 IR 里的 `t`），所以
  "进化 placing + A\* 布线"这条臂测的是 A\* 的重解能力，不是进化出来的放置。
- 要做真正的组合搜索：routing 必须用 `mrrg`（尊重 IR），fitness 用
  `(mismatches, ii_used, regs)`，一次评估一次调用。
- 先决条件：固定 `CP_SAT_THREADS/SEED` 与 `SA_SEED`；II 要么扫一遍定下来，要么让它和
  放置一起进基因型；把超时也当成一次确定的评估结果。

### 附：`native` 与 `PF+PF` 不是同一个算法

`native` 是"放置与布线耦合"的原始流程：`t` 由布线前视决定。`PF+PF` 是"先固定
`(x,y,t)`，再重解布线"，两者在 6 个 kernel 上放置逐点相同、II 相同，但 `PF+PF`
丢失了每条边"在寄存器里等几个整 II"的信息（15 个 kernel 中 9 个、32 条边）。
因此二者不能并列比较 II，只能比较"同一布线后端下的放置质量"。详见
`docs/14-ilp-diagnosis.md` §15。

### 附：`native` 与 `PF+PF` 不是同一个算法

`native` 是"放置与布线耦合"的原始流程：`t` 由布线前视决定。`PF+PF` 是"先固定
`(x,y,t)`，再重解布线"，两者在 6 个 kernel 上放置逐点相同、II 相同，但 `PF+PF`
丢失了每条边"在寄存器里等几个整 II"的信息（15 个 kernel 中 9 个、32 条边）。
因此二者不能并列比较 II，只能比较"同一布线后端下的放置质量"。详见
`docs/14-ilp-diagnosis.md` §15。
