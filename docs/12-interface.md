# 12 - 映射方案的标准化接口

> 目的：让"映射结果"只有一个定义。任何一个求解器——PathFinder、SA、ILP 放置、
> ILP 布线、人、LLM、进化算法——都产同一份 `Solution`；任何一个候选都只经过
> 同一个 `evaluate.py` 判定；进化的适应度只读那份报告。

## 1. 为什么需要这一层

改造前，工程里同时存在六种"解"的表示：

| 生产者 | 产物 | 路径字段 | 目标函数 |
|---|---|---|---|
| `tools/ilp/ilp_mapper.py` | 文本 `idx x y t` | 无 | `10*hops + delay` |
| `tools/ilp/ilp_router.py` | `routes.json` | **字符串** `"x,y,t3"` | `hops` |
| `tools/ilp/mrrg_router.py` | `routes.json` | **列表** `[x,y,t,port]` | `bypass + regs + xbar` |
| `tools/ilp/cegis.py` | pins + guide + routes 三合一 | 两种 | 同上一行 |
| mapper 基线 | `*.routeInfo.log` | 文本端口链 | 无（它是结果不是候选） |
| `evo/harness.py` | `{"pins":[{node,x,y,t:-1}]}` | 无 | 仿真分 + 映射分 |

同名 `routes.json` 在两个 router 里 schema 不同；`t = -1` 在一条命令里有三种含义；
II 在 Plan A 里是输出、在 Plan B 里是输入。**这些差异不能靠"写个说明"消化，
必须让数据结构本身只允许一种解读。**

## 2. 三个自由度：L0 / L1 / L2

`Solution.freedom` 是唯一的开关，决定"谁拥有哪些决策"：

| 层 | `x, y` | `t` | `II` | 布线 | 注入方式 |
|---|---|---|---|---|---|
| **L0** | 求解器 | mapper | mapper | mapper | `--pins pins.txt --pins_mode 2` |
| **L1** | 求解器 | 求解器 | 求解器 | mapper | `--pins pins.txt --pins_mode 6` |
| **L2** | 求解器 | 求解器 | 求解器 | 求解器 | `--pins_mode 6 --port-path portpath.txt` |

三条不变量（`tools/sol/schema.py:Solution.validate()`）：

- `L0` 的每个 placement 必须 `t < 0`（空间锚点，相位留给 mapper）；
- `L1`/`L2` 的每个 placement 必须 `t >= 0`（相位由求解器负责）；
- `L2` 必须有 routing，且每一步是 `(x, y, t, port)` 四元组。

**为什么必须分层**：`--pins_mode 6`（inject）会跳过一次 `estimateRouting`，
所以给 L1/L2 喂一个它自己没算过相位的放置，结果是"值对不上但不报错"。
反过来 L0 走 `--pins_mode 2`，mapper 拿到空间锚点后自己排相位、自己搜 II，
这条路在五个 kernel 上都保持 II=4（见 §6）。

## 3. Solution 文件（`cgra-solution/1`）

```json
{
 "schema": "cgra-solution/1",
 "kernel": "array_add",
 "arch": "arch.json",
 "xdim": 4, "ydim": 4,
 "freedom": "L2",
 "ii": 4,
 "placement": [{"node": 0, "x": 1, "y": 2, "t": 3}, "..."],
 "routing": [{"src": 11, "dst": 12,
              "path": [[0,2,2,"FU0.DP0_T"], [0,2,2,"EAST_O"], "..."], "...]],
 "metrics": {"edges": 23, "hops": 28, "regs": 13},
 "provenance": {"source": "baseline", "log": "...", "mapper_sha": "7c8ac3eb50eab495"}
}
```

- `placement` 的 `node` 是 DFG 的 `idx`；`t < 0` 只在 L0 出现。
- `routing` 只在 L2 出现，`path` 的端口拼写与 `routeInfo.log` 完全一致
  （`FU0.DP0_T`、`EAST_XBARI`、`WR_RO`、`FU0.DP0.I1`），因为它们最终要写进
  `--port-path`，而 mapper 用 `resolvePort()` 按这套拼写查找。
- `metrics` 是求解器自报的代价（`hops` = 相邻步曼哈顿和，`regs` = 名字以
  `TREG/NR/ER/WR/SR` + `_RO` 结尾的步数），供进化算法当先验，**不作为判据**。

## 4. 评价器（`cgra-report/1`）

`tools/sol/evaluate.py` 是唯一入口：把 solution 物化到临时目录、跑真 mapper、
跑真仿真器、写一份固定字段的报告。

```bash
.venv/bin/python tools/sol/evaluate.py --kernel out/array_add \
    --sol /tmp/sol_aa_l2.json -o /tmp/rep.json
```

| 字段 | 含义 |
|---|---|
| `ok` / `stage` | `stage ∈ setup/materialise/map/route/inject/emit/nosim/sim/done` |
| `ii_asked` / `ii_used` / `retried` | 请求的 II、实际通过的 II、是否发生过 II++ |
| `matches` / `mismatches` | 仿真逐地址比对结果 |
| `lat` / `regs` / `hops` / `edges` | 代价与规模 |
| `pins_total` / `pins_applied` | mapper 读到的 pin 数、inject 实际落位数 |
| `wall_map` / `wall_sim` / `wall_total` | 三段墙钟 |
| `mapper_sha` / `sim_sha` | 前 16 位 sha256（防止"改了没重编"） |
| `fitness` | 下面 §5 的字典序键，直接给进化算法用 |
| `exit` | 进程退出码 |

**退出码**：`0` 干净通过；`1` 被 mapper 拒绝（infeasible）；`2` 映射成功但值错；
`3` 基础设施问题（缺二进制、缺 dfg、超时）。

**fail-fast**（`tools/pins/patch_failfast.py`）：只要给了 inject 类输入
（`--pins_mode 6` / `--port-path` / `--route-path`），失败就不再有 "Increasing II"，
而是打印 `FAILFAST: infeasible at II = N, not retrying` 并 `return 2`。
理由：注入的解只在它被求出来的那个 II 上成立，`II++` 之后"通过"其实是另一个问题。

## 5. 适应度（`tools/sol/fitness.py`）

字典序，越小越好：

```
(correctness, ii_used, lat, regs, hops, wall_total, len(error))
```

`correctness`：`0` 通过、`1` 值错、`2` 不可行、`3` 基础设施问题。
先按正确性分档，再比 II，再比延迟/寄存器/跳数/时间。
`lat` 目前恒为 `None`（mapper 只在 `LOG(ROUTE)` 下打印），因此退化为常量 1e9 占位；
这一点写在 §7 的缺口里，不假装有了。

## 6. 适配器（`tools/sol/adapt.py`）

| 子命令 | 作用 |
|---|---|
| `baseline --kernel out/<k>` | `routeInfo.log` → L2 solution（唯一可信 seed 来源） |
| `project <sol> --freedom L0\|L1` | 降级/升级自由度（L0 丢弃相位与布线） |
| `pins --pins p.txt --freedom L0` | 外部 pins → solution |
| `portpath <sol> -o p.txt` | L2 → `--port-path` 文件 |
| `evoplace <sol> -o e.json` | → `evo/harness.py` 的 `place()` 字典 `{node: [x,y]}` |
| `pins-text` / `pins-json` | → mapper pins 文本 / evo pins JSON |
| `show <sol>` | 打印摘要 |

`from_baseline` 的可靠性来自实测：把基线 `routeInfo.log` 转成 `--port-path`
再喂回 mapper，二进制**逐字节相同**、仿真 `243/0`。
所以"以现有方案为起点"不是比喻，是真的能原位复现。

选择哪个 `routeInfo.log` 有讲究：同一目录下常有失败尝试（空文件）与重试成功的
两份（`mac` 的 `Iter=0` 是空的、`Iter=1` 有 22 个节点），所以排序键是
`(是否在 m0/ 下, -放置节点数, 路径深度)`。II 不在日志文件名里，从同目录
`map.log` 的 `Map Success with II =` 或 `Initial target II =` 里取。

## 7. 给进化算法的入口（推荐用法）

1. **起点**：`adapt.py baseline` → `project --freedom L0` → `evoplace`，
   得到 `{node: [x, y]}`，与 `evo/harness.py` 的 `place()` 同构，不需要改它的代码。
2. **评价**：只调 `evaluate.py`，读报告里的 `fitness` 与 `ok`。
   **不要**自己解析 mapper stdout——那是内部实现，字段随时会变。
3. **变异范围**：L0 只动 `(x, y)`；要动相位就得升 L1，要动布线就得升 L2。
   升层等于把责任从 mapper 转移给求解器，同时把 II 变成输入而不是输出。
4. **II 必须一起进化**：L1/L2 下 mapper 不再搜 II（fail-fast），
   所以 II 是候选的一部分；L0 下 II 是 mapper 的输出，候选里只写初始目标。
5. **失败即返回**：`exit != 0` 的候选不要重试，重试会掩盖真实失败原因。

## 8. 实测（本轮）

**五个主力 kernel，两种自由度都跑**：

| kernel | L2（回放基线） | L0（只给空间锚点） |
|---|---|---|
| array_add | PASS II=4 243/0 | PASS II=4 243/0 |
| mac | PASS II=4 167/0 | PASS II=4 167/0 |
| fir | PASS II=4 391/0 | PASS II=4 391/0 |
| conv2 | PASS II=4 163/0 | PASS II=4 163/0 |
| trmm | PASS II=4 5/0 | PASS II=4 5/0 |

L0 的 II 没有被抬高，说明"空间锚点 + mapper 自己排相位"这条路本身是干净的；
它和 Plan A（`--pins_mode 7`）的区别是 mode 7 连布线也交给 mapper 但只在候选
DataPath 里挑，历史上会把 II 从 4 抬到 5/7/8。

**把 `out/*/m0` 下所有 4×4 kernel 过一遍（`seed` 库体检）**：

| 结果 | kernel |
|---|---|
| PASS（10） | `array_add` 243/0, `array_cond` 243/0, `conv2` 163/0, `fir` 391/0, `gemm` II=9 723/0, `gemm_w1` II=4 783/0, `mac` 167/0, `mults2` 167/0, `sum` 87/0, `trmm` 5/0 |
| FAIL（5） | `hpcg` 90/1、`mults1` 84/3、`microspeech_2` 17355/4（回放有残差）；`microspeech_1` 撞 `assert(!(I1isvalid && I2isvalid))`（`CGRATile.cpp:184`）；`microspeech_4` 仿真器直接报错 |
| 超出范围（7） | `conv2d_2x2`、`conv2d_3x3`、`conv3`、`gemm_w2`、`gemm_w3`、`mac2`、`microspeech_3` —— 它们的 `arch.json` 是 8×8，8×8 的 inject 回放和仿真本身还没通（给对 `-m 16384` 后仿 180 s 不收敛） |

这就是"**seed 必须逐个验证**"的实证：15 个 4×4 kernel 里有 5 个的
`routeInfo.log` 回放不出自己的结果，如果不验就直接当起点，进化算法会从
一个已经错的点上出发。`evaluate.py` 的作用就是把这件事变成一次可复现的调用。

## 9. 已知缺口

- `lat` 未采集（`mappingwithlatency.txt` 在多数 kernel 上是 0 字节）。要精确的
  延迟代价，需要改 mapper 打印或在 `routeInfo.log` 里带绝对拍号。
  因此 `fitness` 的第二、三位实际只有 `ii_used` 在起作用，`lat` 是常量占位。
- **单 PE 同拍多步的折叠**：mapper 自己的 `routeInfo.log` 把"没跨 PE、没等拍"
  的边走法记成一个裸 sink 端口，而 `adapt.to_portpath` 默认发完整走法。
  `PORTPATH_COLLAPSE=1` 可以切到折叠形态，但折叠形态在多个 kernel 上让 mapper
  段错误（`resolvePort` 取到无效端口，rc=139），所以默认关闭。这解释了
  `microspeech_1` 回放时撞 `I1isvalid && I2isvalid` 断言：`ALU_I` 判定依赖
  端口归属，而回放把归属改掉了。
- **5 个 4×4 kernel 的 seed 不自洽**（§8），原因未逐个定位；在定位之前它们的
  `routeInfo.log` 只能当"曾经跑通过"的证据，不能当进化起点。
- **8×8 一律排除**：inject 回放段错误，仿真在 `-m 16384` 下 180 s 不收敛。
  混在 `out/` 里的 8×8 目录靠 `m0/` 优先 + `arch.json` 里的 `DIMS` 区分。
- evo 分支目前只消费空间放置（L0），L1/L2 的 seed 还没有接进它的 harness。

## 10. port-path v2：显式绝对周期

`--port-path` 现在优先使用带版本的格式：

```text
# cgra-portpath/2
# src dst nsteps x y t cycle port ...
```

`cycle` 是每条边内部的绝对周期，`t` 仍是模 II 相位。mapper 以消费者拍对齐后
直接使用 `cycle`，不再从相位差猜 wrap 数；旧 v1 文件仍可回放。折叠只允许把
完整 same-slot walk 折成最后 sink，由 `tools/sol/portpath.py` 统一实现并断言。

五 kernel 的确定性回归：

```bash
.venv/bin/python tools/ilp/latency_audit.py --check --sim
```

该命令还会做负对照：篡改一个 `cycle` 而保持 `t` 不变，mapper 必须拒绝。
