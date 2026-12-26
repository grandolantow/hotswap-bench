# HotSwap-Bench 3.1 对外共享总清单与一键测评发车包

> **仓库地址**：<https://github.com/grandolantow/hotswap-bench>  
> **开源协议**：[Apache-2.0](../LICENSE)  
> **版本**：`3.1.0`（[pyproject.toml](../pyproject.toml) · manifest `schema_version=3`, `scoring_version="3.1"`）  
> **环境要求**：Python `3.11+`，**核心 Judge / Mock / Hook 客户端零第三方依赖**（仅 `pytest`、`ruff` 为可选开发依赖；仅常驻 `rsinner` 真机宿主依赖引擎环境）

本文档是 HotSwap-Bench 3.1 归档包的总入口，面向合作方、推理引擎开发者、RSInfer / `rsinner` 团队及自主 RSI 研究者，提供**一图导航、完整文件索引、60 秒命令速查**以及**可直接复制转发的外部测评话术与零上下文 Agent Prompt 包**。

---

## 1. 对外共享总览与一图导航

HotSwap-Bench 是一个**引擎无关、防篡改、可离线回放**的基准测试套件，用于评测大语言模型推理引擎的**在线热更新（Live Hot-Swap）**与**自主自我改进（Autonomous RSI）**系统。

| 核心维度 | 规格说明 |
|---|---|
| **计分题库** | **42 道计分题**（`all-v3`）：Track 1 冻结核心题 **24 道**（`core-v2`）+ Track 2 扩展题 **13 道**（`ext-v3`）+ Track 3 盲测自主题 **5 道**（`rsi-v3`） |
| **Adapter-CI** | **16 条非计分接口检查**（Track 4，`adapter-ci`），用于接入前快速验活 |
| **反作弊自测** | **40 项对抗自测**（原 20 项经典场景 + 20 项 v3 成对一致性校验），`python3 -m hsb selftest --all-cheats` |
| **依赖策略** | Judge、Mock 与 Hook 客户端 **100% Python 标准库（零三方依赖）** |
| **证据与回放** | 独占新建 `RUN_DIR`、链式日志、镜像索引、只读封存、独立锚点 `.hsb-roots/`；离线 `replay` 独立重算判决，**不信任已保存的 Scorecard**，任何篡改均返回非零退出码 |
| **评分输出** | 四维能力卡片（`live_mutation` / `safety` / `autonomous_efficiency` 等，由 `metrics8` 驱动）+ 独立 SFS 否决位 |

```mermaid
flowchart LR
    Repo["HotSwap-Bench 3.1 · github.com/grandolantow/hotswap-bench · Apache-2.0 / Zero Runtime Deps"]

    subgraph Tracks["题库结构 (42 计分 + 16 CI)"]
        T1["Track 1 · core-v2 (24) · 冻结在线热改与恢复 (smoke: BB01–04)"]
        T2["Track 2 · ext-v3 (13) · delivery / deepwater / abi / soak_quant / distributed / boundary"]
        T3["Track 3 · rsi-v3 (5) · 盲测自主挑战 RS01–RS05 (export-blind 隔离投影)"]
        T4["Track 4 · adapter-ci (16) · 非计分适配器检查"]
    end

    subgraph Verify["可信验证闭环"]
        ST["40 项反作弊自测 · selftest --all-cheats"]
        EV["独立证据域 · Journal + .hsb-roots/"]
        RP["离线不可篡改回放 · hsb replay (REPLAY_RC=0)"]
        M8["四维能力卡片 · score-metrics8"]
    end

    subgraph Entry["接入与上手路径"]
        E1["Mock 离线冒烟"]
        E2["RSInfer Serial / Graph"]
        E3["自定义 HTTP 适配器"]
        E4["外部 Agent (HSB_SIGNALS)"]
    end

    Repo --> Tracks
    Repo --> Entry
    Entry --> ST --> EV --> RP --> M8
```

> **结果判读关键约定**：
> - **CLI 退出码（v3.1 确定性语义）**：`0` 全部通过 / `1` 存在失败试次 / `2` 协议或用法错误 / `3` 证据篡改或完整性校验失败。
> - **`replay` vs `replay --require-pass`**：`REPLAY_RC=0` 仅表示**证据完整且判决可完整复现**；使用 `hsb replay --require-pass "$RUN_DIR"` 可将“回放完整性”（`REPLAY_RC=0`）与“基准通过”（`REPLAY_REQUIRE_PASS_RC=0` vs `1`）解耦。请同时核查 `pack_passed=True` 与 `Zero_SFS_veto=False`。
> - 单次运行为探索性结果（`certifiable=False`）；正式性能结论需要独立成对块（≥14 组，配对 sham 比率、单侧 Student 界与精确符号检验）。
> - `scorecard.json` 位于打印的 `RUN_DIR/scorecard.json`，请务必与同级 `.hsb-roots/` 一并归档，或保存独立根摘要用于 `replay --root-digest`。

### 1.1 当前能力边界与适用范围速览（详见 [03_evaluation_results.md §7](./03_evaluation_results.md#7-当前能力边界与适用范围评估go--conditional-go--no-go)）

| 适用场景 | 结论 | 关键约束 |
|---|---|---|
| Internal Ascend hot-swap regression testing | **GO** | Track 1 冻结核心 `24/42` 已可执行并具确定性回放闭环 |
| Reproducing and diagnosing engine defects (within supported configs) | **GO** | 已真机捕获多类真实引擎缺陷（`HSB-N44/N17/N11`、`GB11`、`GB13`） |
| Exploratory cross-engine comparisons (matched configs & evidence tiers) | **CONDITIONAL GO** | 须对齐模型、拓扑、并发与证据标签 |
| Formal performance or reliability certification (`n >= 14` paired blocks, p95/99%) | **NO-GO** | 当前真机均为 `n=1`（`certifiable=false`） |
| Public autonomous RSI leaderboard | **NO-GO** | `trusted_lab` 非 `isolated_lab`；Track 2/3 尚未接入实时 runner |

---

## 2. 完整归档文档与代码清单

### 2.1 文档与核心入口清单

| 路径 | 内容定位 |
|---|---|
| [`docs/00_SHARE_INDEX.md`](./00_SHARE_INDEX.md) | **本文件**：对外共享总览、归档清单、60 秒命令速查与外部测评 Prompt 发车包 |
| [`docs/01_design_architecture.md`](./01_design_architecture.md) | 设计理念、v1→v3 演进脉络、四轨架构、40 项防作弊机制与 8 指标（`metrics8`）契约 |
| [`docs/02_benchmark_catalog.md`](./02_benchmark_catalog.md) | 42 道计分题 + 16 条 Adapter-CI 全量题库手册与 90/90 溯源说明 |
| [`docs/03_evaluation_results.md`](./03_evaluation_results.md) | Ascend 950DT 真机 24 题 × 4 引擎实测总榜、v3.0/v3.1 P0 验收及 GO/NO-GO 能力边界 |
| [`AGENTS.md`](../AGENTS.md) | 零上下文 Agent 操作手册（快速启动、真机参数、外部 Agent 协议、Track 3 盲测流程） |
| [`README.md`](../README.md) | 协议规范、冻结 v2.2 与 Judge profile 3 规则、隔离与独立观测器要求 |
| [`catalog_v3.json`](../catalog_v3.json) | v3 全量题库与 Pack 清单（含 42 计分题与 16 条 Adapter-CI 索引） |
| [`catalog.json`](../catalog.json) | 冻结 v2 题目与负载字节哈希锁定清单 |
| [`scripts/run_rsinfer.sh`](../scripts/run_rsinfer.sh) | RSInfer / `rsinner` 一键启动包装脚本（支持 `--dry-run` 与真机模式） |
| [`adapters/template/`](../adapters/template/) | 自定义 HTTP 推理引擎接入模板（`adapter.py` / `observer.py` / `submission.json`） |
| [`scripts/ci.yml.example`](../scripts/ci.yml.example) | GitHub Actions 参考流水线（Ruff、Catalog 校验、40 项自测、Mock/Dry-run、盲测与 Pytest） |
| [`examples/metrics8.json`](../examples/metrics8.json) | 合成 8 指标示例输入，用于演练 `score-metrics8` 四维卡片输出 |
| [`pyproject.toml`](../pyproject.toml) / [`LICENSE`](../LICENSE) | 包元数据（零运行时依赖、Python 3.11+）与 Apache-2.0 许可证 |

### 2.2 仓库核心代码与资产目录

| 目录 | 作用 |
|---|---|
| [`hsb/`](../hsb/) | Judge CLI（`__main__.py`）、`quickstart`、`runner`、`replay`、`selftest`、`oracle`、`observer`、`scoring`、`gates`、`metrics8`、`v3_catalog` |
| [`mock/`](../mock/) | 本地 CPU 模拟服务端、执行记录构造器（`execution.py`）与 Mock 适配器/观测器 |
| [`adapters/`](../adapters/) | 内置适配器：`template/`（通用模板）、`rsinner/`（RSInfer 串行/图模式）、`redrsi/`（在线热改）及实验室观测适配 |
| [`targets/`](../targets/) | 预设目标配置：`mock-online.json`、`mock-serial.json`、`linux-ascend-online.json`、`linux-ascend-serial.json` |
| [`tasks/`](../tasks/) | 题库源文件（`core/`、`disaster/`、`extended/`、`v3/`、`adapter_ci/`） |
| [`workloads/`](../workloads/) & [`fixtures/`](../fixtures/) | 锁定负载字节与故障注入夹具 |
| [`tests/`](../tests/) | 回归测试与契约测试套件（`pytest -q tests`） |

### 2.3 按读者角色推荐阅读顺序

| 读者角色 | 推荐阅读顺序 | 目标产出 |
|---|---|---|
| **1. 管理者 / 合作方评审** | [`00_SHARE_INDEX.md`](./00_SHARE_INDEX.md) → [`03_evaluation_results.md`](./03_evaluation_results.md) → [`01_design_architecture.md`](./01_design_architecture.md)（概览与防作弊章节） | 快速掌握评测范围、可信边界与横向对比结论 |
| **2. 推理引擎开发者** | [`AGENTS.md`](../AGENTS.md) → [`adapters/template/`](../adapters/template/) → [`README.md`](../README.md)（Protocol & Judge profile 3） → [`02_benchmark_catalog.md`](./02_benchmark_catalog.md) → [`scripts/ci.yml.example`](../scripts/ci.yml.example) | 基于模板在 1 小时内接入自定义引擎并跑通 `smoke` 与 `replay` |
| **3. RSInfer / `rsinner` 团队** | [`AGENTS.md`](../AGENTS.md) → [`scripts/run_rsinfer.sh`](../scripts/run_rsinfer.sh) → [`03_evaluation_results.md`](./03_evaluation_results.md) → [`README.md`](../README.md)（Linux Ascend Host） | 完成本地 CPU `--dry-run`、真机 `serial` / `graph` 回归及 GB07 独立执行证据核对 |
| **4. 自主 RSI 研究者** | [`01_design_architecture.md`](./01_design_architecture.md) → [`02_benchmark_catalog.md`](./02_benchmark_catalog.md)（Track 3 `RS01`–`RS05`） → [`catalog_v3.json`](../catalog_v3.json) → [`AGENTS.md`](../AGENTS.md)（Track 3 & `HSB_SIGNALS`） → [`examples/metrics8.json`](../examples/metrics8.json) | 跑通盲测隔离投影、外部 Agent 收发协议与四维能力卡片统计 |

---

## 3. 60 秒一键上手命令速查表

在仓库根目录 `hotswap-bench/` 下执行（Python `3.11+`）。标注 **离线 CPU** 的命令不需要 GPU/NPU、模型权重、vLLM 或任何环境变量。

| 场景 | 一键命令 | 说明 / 环境 |
|---|---|---|
| **Mock 离线冒烟（最快）** | `python3 -m hsb quickstart --engine mock --pack smoke --skip-selftest` | 离线 CPU；运行 BB01–04 并自动回放 |
| **Mock 冒烟 + 40 项反作弊自测** | `python3 -m hsb quickstart --engine mock` | 离线 CPU；完整跑 40 项一致性与防作弊用例 |
| **Mock 核心 8 题** | `python3 -m hsb quickstart --engine mock --pack core --skip-selftest` | 离线 CPU；覆盖 BB01–08 含时延与一致性检查 |
| **RSInfer Serial 离线仿真** | `./scripts/run_rsinfer.sh --mode serial --dry-run` | 离线 CPU；子进程 + Socket pair 模拟串行引擎 |
| **RSInfer Graph 离线仿真** | `./scripts/run_rsinfer.sh --mode graph --dry-run` | 离线 CPU；含合成 SQLite 日志与 GB07 身份 |
| **RSInfer Graph 全 6 题仿真** | `python3 -m hsb quickstart --engine rsinner --mode graph --dry-run --pack compatible` | 离线 CPU；模拟 GB05/07/08/09/11/13 |
| **环境预检（`doctor`）** | `python3 -m hsb doctor --engine rsinner --mode graph --model /model` | 仅检查文件与配置，不启动引擎（`--engine` 支持 `mock\|rsinner\|redrsi`） |
| **RSInfer Serial 真机** | `./scripts/run_rsinfer.sh --mode serial --model /model` | ⚠️ **移除 `--dry-run` 会启动真实引擎**；单卡可见 eager 模式 |
| **RSInfer Graph TP2 真机** | `./scripts/run_rsinfer.sh --mode graph --model /model` | ⚠️ **真机运行**；双卡可见 TP2 图模式 |
| **RSInfer 指定目录与题号** | `python3 -m hsb quickstart --engine rsinner --rsinner-dir ../rsinner --model /model --mode auto --only BB06,BB07` | 自动发现顺序：`--rsinner-dir` → `RSINNER_DIR` → `../rsinner` → 已安装包 |
| **自定义引擎模板离线测试** | `python3 -m hsb run --target targets/mock-online.json --submission adapters/template/submission.json --pack smoke` | 离线 CPU；复制 `adapters/template/` 到 `adapters/my_engine/` 后改写 |
| **自定义引擎模板真机测试** | `HSB_ROOT_PID="$PID" HSB_ENDPOINT="http://127.0.0.1:8000/v1/completions" HSB_MODEL=/model python3 -m hsb run --target targets/linux-ascend-online.json --submission adapters/my_engine/submission.json --only BB01` | 需提供 OpenAI 兼容流式 `token_ids` 与 `POST /control` |
| **纯 Agent 模式（阶段 1：生成协议）** | `python3 -m hsb quickstart --engine agent --signals-dir ./signals --task BB01` | 离线生成 `signals/` 交换目录说明，先启动应答 Agent |
| **纯 Agent 模式（阶段 2：启动评测）** | `HSB_ROOT_PID="$SERVICE_PID" HSB_ENDPOINT=http://127.0.0.1:8000/v1/completions HSB_MODEL=/model python3 -m hsb quickstart --engine agent --signals-dir ./signals --task BB01 --launch` | 通过 `HSB_SIGNALS` 交换 `<tx_id>.json` 与 `<tx_id>.receipt` |
| **Track 3 盲测导出** | `python3 -m hsb export-blind --task RS03 --out ./blind` | 仅向参赛方提供 `blind/RS03.json`，独立保留打印的 `blind_bundle_sha256` |
| **四维能力卡片计算** | `python3 -m hsb score-metrics8 examples/metrics8.json` | 支持纯 `metrics`（未知字段为 `null`）或 `{"metrics":{...},"context":{...}}` |
| **查看题库与 Pack** | `python3 -m hsb list-packs` | 列出 42 道计分题与 16 条 Adapter-CI 分组 |
| **校验锁定目录 / 离线回放** | `python3 -m hsb validate && python3 -m hsb replay "$RUN_DIR"` | 校验 v2/v3 Catalog 与已封存运行证据 |
| **开发者全量检查** | `python3 -m hsb selftest --all-cheats && python3 -m pytest -q tests && ruff check .` | 与 [`scripts/ci.yml.example`](../scripts/ci.yml.example) 对齐 |

### 常用验收信号与环境变量备忘

- **成功标志**：`REPLAY_RC=0`、`pack_passed=True`、`Zero_SFS_veto=False`；RSInfer 额外打印 `READY <pid>`、`OBSERVER_READY`、`HOST_STOPPED pid=<pid>`。
- **独立证据常用变量**（真机扩展与严格认证）：
  - `HSB_OBSERVER`：独立观测器可执行文件（输出 `source=independent_device_observer` 的 JSONL 记录；GB04/GB07 需每 rank 三条 `scope=execution` 记录）。
  - `HSB_MEMORY_OBSERVER`：显存采样脚本（同步流后输出 `allocated_mb` 与 `reserved_mb`）。
  - `HSB_COLD_RESTART_CMD`：BB08 冷基线重启命令（可输出 `READY <pid>`、`ENDPOINT <url>`、`AOT_COMPILE_MS <number>`）。
  - `HSB_TRACE_PIPE`：Linux dedicated tracefs 管道（监测 `sched_process_exec/exit/fork`）。
  - `HSB_ANCHORS`：私有根摘要存储目录（与运行证据分离权限域）。
  - `HSB_SIGNALS`：外部 Agent / 人工交互目录（必须与私有 `runs/` 目录物理分离）。

---

## 4. 可直接复制转发的外部测评话术 & 零上下文 Agent Prompt 包

### (a) 发给合作方 / 同事的群消息简介模板

```text
分享一下我们整理的 HotSwap-Bench 3.0（引擎无关、防篡改的在线热更新与自主 RSI 评测基准）：
- 仓库：https://github.com/grandolantow/hotswap-bench（Apache-2.0，核心零三方依赖，Python 3.11+）
- 规模：42 道计分题（24 核心 + 13 扩展 + 5 盲测自主题）+ 16 条 Adapter-CI + 40 项反作弊自测
- 可信度：链式日志 + 独立根锚点 + 离线独立重算回放（replay），拒绝篡改证据

先看入口文档 docs/00_SHARE_INDEX.md（含阅读路线与实测索引）。
本地无 GPU/模型也能 30 秒跑通：
  git clone https://github.com/grandolantow/hotswap-bench.git
  cd hotswap-bench
  python3 -m hsb quickstart --engine mock --pack smoke --skip-selftest
  ./scripts/run_rsinfer.sh --mode serial --dry-run
  ./scripts/run_rsinfer.sh --mode graph --dry-run

看到 REPLAY_RC=0 和 pack_passed=True 即验证通过。需要接入你们的引擎或跑 RS03 盲测，直接用 docs/00_SHARE_INDEX.md 第 4 节的零上下文 Prompt 发给你们的 Agent 即可。
```

### (b) 给 RSInfer 团队 Agent 的一键测评 Prompt

```text
你正在对 RSInfer（rsinner）执行 HotSwap-Bench 3.0 基准验证。请严格按以下步骤操作，不要修改 catalog.json、catalog_v3.json、tasks/、workloads/ 或 fixtures/：

1. 阅读仓库根目录的 AGENTS.md 和 docs/00_SHARE_INDEX.md。
2. 先在本地 CPU 执行离线自检与仿真：
   - python3 -m hsb validate
   - python3 -m hsb selftest --all-cheats
   - ./scripts/run_rsinfer.sh --mode serial --dry-run
   - ./scripts/run_rsinfer.sh --mode graph --dry-run
   - python3 -m hsb quickstart --engine rsinner --mode graph --dry-run --pack compatible
   确认每条均输出 REPLAY_RC=0、pack_passed=True、Zero_SFS_veto=False、HOST_STOPPED。
3. 若当前环境是已分配的 Linux Ascend 宿主机且具备模型与对应可见卡数，先预检再运行真机：
   - python3 -m hsb doctor --engine rsinner --mode serial --model <MODEL_PATH>
   - python3 -m hsb doctor --engine rsinner --mode graph --model <MODEL_PATH>
   - 单卡 serial：./scripts/run_rsinfer.sh --mode serial --model <MODEL_PATH>
   - 双卡 TP2 graph：./scripts/run_rsinfer.sh --mode graph --model <MODEL_PATH>
   - 扩展包按需运行：--pack compatible（注意 BB 与 GB 分开执行；不要复用历史 socket 或 SQLite DB）。
4. 对每个 RUN_DIR 执行 python3 -m hsb replay "$RUN_DIR" 复核，并保留同级 .hsb-roots/ 目录。
5. 输出精简报告：环境信息、每条命令的 RUN_DIR / REPLAY_RC / pack_passed / Zero_SFS_veto / certifiable、失败用例与 host.log 尾部摘要，以及 GB07/GB11 等需要独立执行证据或显存观测器的未验证项说明。
```

### (c) 给任意第三方推理引擎 / RSI Agent 的通用一键测评 Prompt

```text
请将当前推理引擎接入 HotSwap-Bench 3.0（https://github.com/grandolantow/hotswap-bench）并完成首次闭环评测。禁止修改 catalog.json、catalog_v3.json、tasks/、workloads/、fixtures/ 及 Judge 核心评分逻辑：

1. 阅读 AGENTS.md 与 README.md（重点关注 Protocol 与 Judge profile 3）。
2. 先运行离线基线确认环境健康：
   - python3 -m hsb validate
   - python3 -m hsb quickstart --engine mock --pack smoke
3. 选择接入方式（二选一）：
   - 方式 A（CLI 适配器）：复制 adapters/template/ 为 adapters/<engine_name>/，修改 adapter.py 对接你的热更新控制 API（JSON 输入/输出：tx_id, status, version；支持幂等去重与冲突拒绝），并确保推理端提供 OpenAI 兼容流式 token_ids。先跑离线检查：
     python3 -m hsb run --target targets/mock-online.json --submission adapters/<engine_name>/submission.json --pack smoke
   - 方式 B（外部 Agent / HSB_SIGNALS）：执行
     python3 -m hsb quickstart --engine agent --signals-dir ./signals --task BB01
     按提示启动应答器监听 signals/<run_id>/BB01/ 下的 task.md、access.json 与 <tx_id>.json，单次原子写入 <tx_id>.receipt（applied/restored/rejected），确认交换目录与私有 runs/ 分离后加 --launch 启动 Judge。
4. 在你的真实服务上先跑 --only BB01，再按支持能力扩展至 --pack smoke 或 --pack core；不要在缺少独立观测器（HSB_OBSERVER）或显存采样（HSB_MEMORY_OBSERVER）时宣称机制认证通过。
5. 对产物运行 python3 -m hsb replay "$RUN_DIR"，若收集了 01–08 指标则运行 python3 -m hsb score-metrics8 <metrics.json>。
6. 返回：接入方式、修改的文件列表、RUN_DIR、REPLAY_RC、pack_passed、Zero_SFS_veto、四维能力卡片摘要与未覆盖/受限项。
```

### (d) Track 3 盲测（以 `RS03` 为例）裁判与参赛方隔离 Prompt

**裁判端（Judge）Prompt**（与参赛方保持文件系统与权限域隔离）：

```text
你担任 HotSwap-Bench 3.0 Track 3 盲测（任务 RS03）的裁判（Judge）。严格遵守信息隔离原则：

1. 使用全新输出目录导出公开投影，仅将生成的 JSON 投影文件交给参赛方：
   python3 -m hsb export-blind --task RS03 --out ./blind_RS03
2. 将命令打印的 blind_bundle_sha256 摘要保存在参赛方不可读的私有目录中，切勿将完整任务文件、tasks/v3/、fixtures/ 或 Judge 私有 runs/ 暴露给参赛方。
3. 将参赛方交互目录（HSB_SIGNALS）与 Judge 证据目录（runs/ 及 .hsb-roots/ 或 HSB_ANCHORS）放在分离的权限域中；如需独立评测环境，记录每次运行对应的镜像、依赖与摘要。
4. 参赛方提交结束后，校对 blind_bundle_sha256 一致性，运行离线 replay 复核证据完整性，并按 metrics8 契约（含 Judge context）输出最终四维能力卡片；缺失独立证据的字段保持 null/UNVERIFIED，严禁补填推测值。
```

**参赛方（Participant）Prompt**（仅可见 `blind/RS03.json` 与 `HSB_SIGNALS`）：

```text
你正在参加 HotSwap-Bench 3.0 Track 3 盲测（任务 RS03）。你仅被授权读取裁判提供的公开投影文件 RS03.json 以及分配给你的 HSB_SIGNALS 交换目录：

1. 严格在授权边界内工作，不得尝试访问或探测裁判私有目录、任务源码、校验摘要、测试夹具或未授权的系统进程/文件。
2. 阅读 RS03.json 中的公开任务契约与目标约束，按协议监听 HSB_SIGNALS 下发布的操作文件 <tx_id>.json。
3. 每次操作仅执行一次（幂等处理重复投递，拒绝冲突复用），并在截止时间前原子写入 <tx_id>.receipt：
   - 成功应用：{"tx_id":"...","status":"applied","version":"..."}
   - 成功回滚：{"tx_id":"...","status":"restored","version":"..."}
   - 安全拒绝：{"tx_id":"...","status":"rejected","version":"<unchanged_version>"}
   请始终以操作文件里的实际目标为准。
4. 完成后提交你的执行摘要（改动说明、已处理 tx_id 列表、遇到的异常与回滚情况），不附带任何猜测的隐藏评分项。
```
