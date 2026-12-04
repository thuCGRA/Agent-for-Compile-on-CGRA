# 18 · 亲手跑一遍：换 key、跑进化、设初始解

这份文档假设你在 `sutong_103` 上，工作目录 `~/acc-thu`，分支 `evo-mapper`。
三条命令能跑起来的完整路径在 §1–§3，剩下的都是解释。

## 0. 三十秒版

    ssh sutong_103
    cd ~/acc-thu
    vi ~/.config/cgra_agent/credentials.env      # 换 API_KEY
    bash evo2/run.sh --regen                     # 用新 key 只重新生成 config.yaml
    bash evo2/run.sh                             # 开跑

## 1. 换 key 在哪

**只有一个地方**：`~/.config/cgra_agent/credentials.env`（`chmod 600`，不在仓库里）。
三个字段，全树共用（`~/cac` 的 agent 那条线也读同一个文件）：

    CGRA_LLM_BASE_URL=https://v2.cloudmist.cloud
    CGRA_LLM_MODEL=deepseek-v4.1-flash
    CGRA_LLM_API_KEY=sk-...

坑：`CGRA_LLM_BASE_URL` **不要带 `/v1`**。`evo2/run.sh` 生成 `config.yaml` 时会自己补
（`re.search(r"://[^/]+/.+", base)` 判有没有路径段）。带上了就变成 `/v1/v1`。

改完必须 `--regen`，否则 `config.yaml` 里还是旧 key。两个开关别搞混：

    bash evo2/run.sh --regen        # 只重新生成 config.yaml，然后退出
    bash evo2/run.sh --regen-run    # 重新生成，然后接着跑

    grep -E "api_base|model:" evo2/config.yaml     # 确认

**只想验 key 通不通，不必跑进化**：

    set -a; . ~/.config/cgra_agent/credentials.env; set +a
    curl -s -o /dev/null -w "%{http_code}\n" "$CGRA_LLM_BASE_URL/v1/chat/completions" \
      -H "Authorization: Bearer $CGRA_LLM_API_KEY" -H "Content-Type: application/json" \
      -d '{"model":"'"$CGRA_LLM_MODEL"'","max_tokens":8,"messages":[{"role":"user","content":"hi"}]}'

`200` 才通。`403` 且正文带 `pre-consumed quota` 就是余额不足（当前状态）；
`401` 是 key 错。

## 2. 怎么跑进化

    cd ~/acc-thu

    # 先不带 LLM 验流水线（provider: mock，2 轮，约 5 分钟）
    bash evo2/run.sh -c evo2/config.mock.yaml

    # 真跑
    bash evo2/run.sh

    # 断点续跑（同一个实验目录，从最新 checkpoint 起）
    bash evo2/run.sh -r famou_data_evo2/cgra_policy_fit14_<时间戳>_<hash>

    # 注意：断点续跑不要带 --regen，否则配置被重写

    # 从第 N 轮续
    bash evo2/run.sh -r <exp_dir> -i 4

`run.sh` 是个薄壳：读凭据 → 生成 `config.yaml` → `exec run_famou.py -c -p -e`。
所有参数原样透传，所以 `-r` / `-i` / 多个 `-p` 都能用。

### 看什么

    D=$(ls -d famou_data_evo2/*/ | tail -1)
    tail -f "$D/experiment.log"                    # 每轮的分数与 delta
    ls "$D/programs"                               # 入库的程序
    grep -E "Metrics|Best" "$D/experiment.log" | tail -20

每轮日志长这样（真跑时的样子）：

    [Iter Start] Iteration 3/6
      Metrics: kernels_ok=8, ..., validity=0.5714, 🪙 combined_score=0.5714
      Deltas: kernels_ok=+1, ..., combined_score=+0.0714
    [Stats] Population: 7 programs, best=0.5714, avg=0.4286, diversity=0.86

`combined_score` 是 14 个 kernel 的均值，`validity` 是「布通且仿真零失配」的比例。

### 一轮多久

| 配置 | 一轮 | 说明 |
|---|---|---|
| det=40，14 并发 | **约 2 分钟** | 当前默认，推荐 |
| det=90，14 并发 | 约 12 分钟 | 不划算，见 `docs/17-evo2.md` §5 |

`EVO2_CONC=4 bash evo2/run.sh` 可以降并发（机器上有别人在跑时用）。

### 出可视化报告

    bash evo/report.sh                              # 最新实验
    bash evo/report.sh --exp famou_data_evo2/<exp>  # 指定
    # 产物 out/report/report.html，单个自包含 HTML，浏览器直接开

报告里的**叙事文字是 LLM 写的**（曲线、散点、各岛轨迹是从 checkpoint 直接算的），
所以它和进化本身一样需要可用额度；额度不足会明确报 403 并退出，不会产出半成品。

## 3. 怎么设初始解

初始解就是 `-p` 指的那个文件，**只有 `EVOLVE-BLOCK-START` 和 `EVOLVE-BLOCK-END`
之间的代码参与进化**，块外的部分（`_run_ilp`、`_read_pins`、`_ilp_env` 这些）
一个字符都不会被改——它们是契约。

`evo2/init.py:90-120` 现在是这样的：

    # ------------------------------------------------------------ EVOLVE-BLOCK-START

    def place(prob):
        bound = int(prob["bound"])
        det_total = float(prob["det_budget"])
        wall_total = float(prob["wall_budget"])
        started = _now()
        notes = []
        pins, note = _run_ilp(prob, bound, det_total, wall_total * 0.95)
        notes.append("ii%d:%s" % (bound, note))
        if pins is not None:
            return {"ii": bound, "pins": pins, "note": " ".join(notes)}
        left = wall_total - (_now() - started)
        if left > 45.0:
            pins, note = _run_ilp(prob, bound + 1, max(20.0, det_total * 0.3), left - 10.0)
            notes.append("ii%d:%s" % (bound + 1, note))
            if pins is not None:
                return {"ii": bound + 1, "pins": pins, "note": " ".join(notes)}
        return {"ii": bound, "pins": {}, "note": " ".join(notes) + " (no placement)"}

    # -------------------------------------------------------------- EVOLVE-BLOCK-END

### 换一个起点

三种玩法，都不用改 `run.sh`：

    # (a) 换个内置变体：预算对半分给 bound 与 bound+1（同预算 0.5714，比基线快 3 倍）
    bash evo2/run.sh -p evo2/variants/fallback.py

    # (b) 上次跑到的最优程序当起点（第二轮加赛用，强烈推荐）
    BEST=$(ls -t famou_data_evo2/*/programs/*.py | head -1)
    .venv/bin/python -m evo2.harness "$BEST" --split fit   # 先确认它能跑
    bash evo2/run.sh -p "$BEST"

    # (c) 自己写的策略
    cp evo2/init.py evo2/variants/mine.py
    vi evo2/variants/mine.py        # 只改 EVOLVE-BLOCK 里面
    .venv/bin/python -m evo2.harness evo2/variants/mine.py --split fit   # 先单独打分
    bash evo2/run.sh -p evo2/variants/mine.py

### 自己写 `place()` 能用的东西

`prob` 是一个 dict，字段固定：

| 键 | 内容 |
|---|---|
| `kernel` | 用例名，如 `gemm_w1` |
| `dfg` / `arch` | 绝对路径 |
| `dims` | `[xdim, ydim]`，都是 4 |
| `bound` | 结构下界 `max(ResMinII, RecMinII, UserGivenII)` |
| `incumbent_ii` | PathFinder 自己拿到的 II |
| `det_budget` | 这个 kernel 的 CP-SAT 确定性预算（默认 40.0） |
| `wall_budget` | 墙钟上限（秒） |
| `nodes` | 节点 id 列表 |
| `ops` | `{id: op}`，如 `{11: "LOADB", 2: "OSTORE"}` |
| `python` / `ilp_mapper` | 解释器与模型路径，直接传给 `_run_ilp` |

返回值必须是：

    {"ii": int, "pins": {node: (x, y, t)}, "note": str}

`pins` 为空 dict 表示「放不出来」，记 0 分。

**自检**：改完先单独打分，报 `program has no place(prob)` 就是函数名/签名写错了：

    .venv/bin/python -m evo2.harness evo2/variants/mine.py --kernels trmm

mock provider 生成的程序必然是垃圾代码（它没有真 LLM 可调），所以用 mock 实验的
`programs/*.py` 当起点一定会报这个错——那是预期的，不是 bug。

### 一条不能破的规矩

**不要试图自己判可布性、不要产比特流、不要仿真。** 那三件事的判决权在评测器手里，
你把 (x,y,t) 交出去就完了。上一版 `evo/` 就是在这里翻车的：它用静态路由近似代替
真布线，把 8 个布不出来的放置判成可布，搜索爬到 0.84，而那些放置连比特流都产不出。
`docs/17-evo2.md` §5 有完整复盘。

## 4. 伐谋（famou）本身怎么用

`~/famou-v2` 是百度 ACG 的 LLM 驱动演化框架（AlphaEvolve 那一路）。
我们只用到它的「迭代 Rollout：Select → Generate → Evaluate → Judge」。

### CLI

    ~/miniconda3/envs/famou/bin/python ~/famou-v2/run_famou.py --help

    -c/--config       YAML 配置（新实验必填）
    -p/--programs     初始程序，可以给多个（多起点）
    -e/--evaluator    评测器，里面必须有 evaluate(path) -> dict
    -r/--resume       从实验目录的 checkpoint 续跑
    -i/--iteration    从哪一轮续

### 三件套契约

1. **初始程序**：可演化代码必须在 `# EVOLVE-BLOCK-START` / `# EVOLVE-BLOCK-END` 之间。
2. **评测器** `evaluate(path_user_py) -> dict`，返回**必须**含
   `combined_score`（float，越大越好）和 `validity`（0–1），否则
   `EvaluateModule` 直接 `raise ValueError`。其余键当自定义 metrics 上报。
3. **配置** `config.yaml`：`experiment:` 段（name / task_description / strategy /
   max_iterations / max_workers / island{...} / debug{...}）+ `infrastructure:`
   段（llm / storage / logger / env / monitor）。

`task_description` 是给 LLM 看的任务说明，写得好不好直接决定生成质量。
`evo2/config.example.yaml` 里那一大段就是。

### 我们会用到的几个旋钮

    experiment:
      strategy: greedy          # 只能填注册名，见下
      max_iterations: 6
      max_workers: 1
      island: {num_islands: 2, island_size: 40, migration_interval: 6, ...}

**`strategy` 只能填注册名**，填错报
`KeyError: "Strategy 'standard' not found."`。可用的是：

    adaptive_cluster  adaptive_cluster_wo_insp  creative_exploration
    example_strategy  greedy  initial_baseline  ml_pipeline  model_ensemble
    multi_agent  pipeline  plan_driven  planning_based  random
    simple_experience  top_cluster

`greedy` = EliteSelect → MutationGenerate → EvaluateModule → LLMJudge + FullArchivePopulation。

### 我们给 famou 打了五个补丁

`python3 evo2/patch_famou_evo2.py`（幂等，跑几遍都行，会打印每个的状态）。
不打的后果都实测过：

| 补丁 | 不打会怎样 |
|---|---|
| `StaticStrategy` 没有 `on_rollout_failed` | 一次生成失败 → `AttributeError` → 整个实验挂掉 |
| enrichment 等 300 s | 一轮评测要 2–6 分钟，种子程序的分被丢掉，实验从空开始 |
| `pip install` 无超时 | pypi.org 不可达时整条 rollout 永久阻塞（`faulthandler` 抓到栈在 `subprocess.communicate`） |
| `env_factory` 合并 LLM 猜的依赖 | 它猜的是评测器自己的模块名，于是去装一个叫 `evo2` 的 pypi 包 |
| 空 `content` 重试 | 推理模型把预算全写进 `reasoning_content`，正文为空，上层报 "No code extracted" |

另外 `run.sh` 会 `export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`，
因为这台机器连不上 pypi.org。

### 目录长什么样

    famou_data_evo2/<experiment_id>/
      config.yaml                     这次用的配置（resume 靠它）
      experiment.log                  人类可读日志
      experiment.jsonl                机器可读
      experiment_checkpoint_N.json    第 N 轮
      programs/{iter}_{gen}_{hash}.py  入库的程序（就是 place() 的源码）
      results/...

## 5. 单独给一个程序打分（不跑伐谋）

想快就这一条——它跳过 LLM，直接跑真 mapper + 真仿真器：

    cd ~/acc-thu
    .venv/bin/python -m evo2.harness evo2/init.py --split fit

    # 换预算
    .venv/bin/python -m evo2.harness evo2/init.py --split fit --det 90

    # 单/多 kernel（跳过其余，调试策略时最常用）
    .venv/bin/python -m evo2.harness evo2/init.py --kernels trmm,mac

    # 不用缓存（怀疑缓存脏时）
    .venv/bin/python -m evo2.harness evo2/init.py --split fit --no-cache

    # 保留中间产物（pins / map.log）便于查
    .venv/bin/python -m evo2.harness evo2/init.py --split fit --keep-work

输出形如：

      trmm           OK   ii=4  done
      array_add      FAIL ii=4  done
      ...
      -> combined 0.5714  validity 0.571  (8/14 ok, 8 at bound, 122s)

**缓存**在 `evo2/work/cache/`，键是
`sha256(程序源码)|kernel|det|ntr|mapper_sha|sim_sha`。同一个程序必得同一分——
这是选择稳定性的前提。改了 `harness.py` 或换了二进制，键就变了。

## 6. 当前卡在哪

账户余额：`$0.0008`，一次请求预扣 `$0.0035` → 403。
换 key 之后 `bash evo2/run.sh` 就能跑。

跑起来之后值得先做的两件事：

1. **6 轮 × 2 岛**（约 40–60 分钟），把 fit 14 上的最优拿出来。
2. 拿那个程序在 **holdout 8** 上验一遍：

       .venv/bin/python -m evo2.harness <best>.py --split holdout

   只有 holdout 上的数字能进论文——fit 上的 0.57 是我们调过的。