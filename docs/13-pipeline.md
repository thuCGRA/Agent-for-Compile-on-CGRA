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
