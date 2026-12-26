# HotSwap-Bench 评测与验证结果报告

> 文档导航：[总清单与发车包](./00_SHARE_INDEX.md) · [设计与架构](./01_design_architecture.md) · [题库与溯源手册](./02_benchmark_catalog.md) · [评测结果报告（本文件）](./03_evaluation_results.md) · [项目 README](../README.md)

> [!IMPORTANT]
> **证据口径声明（Strict Evidence Labeling）**：本报告汇总 HotSwap-Bench 在 **Ascend 950DT 测试机**上的多轮真机实测、历史归档封存日志离线回放，以及 v3.0 / v3.1 P0 离线加固验收结果。全文严格区分以下证据标签，**绝不混同**：
> - **`[Ascend 950DT 真机实测]`**：真实硬件在线运行证据（细分为 **24 题扩展轮**、**v2.2 首轮 7 项**、**前序 v2.1 真机基线**）。全部真机统计当前均为 **`n=1` 探索性验证（`certifiable=false`）**，不代表正式 p95 或 99% 可靠性结论。
> - **`[Ascend 950DT 真机实测 · v3.1 P0 定向验收]`**：v3.1 P0 加固后的 Ascend 950DT 定向真机回归（`Qwen3.5-4B`，`n=1`，`certifiable=false`），覆盖 Linux `--dry-run`、Part A 单卡串行（`BB02, BB07`）与 Part B 双卡 TP=2 图模式（`GB07, GB08, GB11, GB13`）。
> - **`[历史 950DT 归档回放]`**：来自早期 Ascend 950DT 封存日志的离线 `hsb replay` 复核证据，校验字节一致性与门禁裁决（均标注 `REPLAY_RC`）。
> - **`[v3.1 离线 CPU 验收]`** / **`[v3.0 离线 CPU 验收]`**（以及历史阶段标注的 **`[本地/远端 CPU 实测]`**）：无 NPU 依赖的契约校验、反作弊自测、单元测试、静态检查、历史回放与 `--dry-run` 端到端冒烟证据。v3.1 P0 离线全绿：**`427 passed`**（含 `tests/test_v31_p0.py` **`97/97`** 新增回归测试）、**`40/40 selftest`**、`ruff check .` PASS。

---

## 1. 核心结果摘要与证据口径总览

### 1.1 分层证据摘要表

| 证据标签 | 覆盖范围与轮次 | 核心锁定结果 | 完整性与边界说明 |
| :--- | :--- | :--- | :--- |
| **`[Ascend 950DT 真机实测]`** | **24 题扩展轮**（`RedRSI-Serve`、`rsinner` TP=2 `GraphReplica`、`Route A Opaque-Slot 容器`） | **23/24 题获真机执行证据**；全部新增波次 **`exit=0`、`REPLAY_RC=0`、`SFS=[]`**；事后复核卡 `0,1` 均处于 `No process in device.` | 历史口径记录当轮 34 个冻结相关文件 **0 改动**（当前 `catalog.json` 精确锁定 `31` 项：`24 tasks + 5 v2 workloads + 2 fixtures`）；`GB10` 由 `[历史 950DT 归档回放]` 覆盖 |
| **`[Ascend 950DT 真机实测]`** | **v2.2 首轮 7 项**（`L1/L2/L4/L6/L7/L5/L3`） | **`7/7 REPLAY_RC=0`**；`L5` 三道新门同步命中；`L2/L7` 精准拦截；`L8` 跳过 | `n=1`（`certifiable=false`）；`L3/L5` 冷启脚本环境问题事后已修复，真机 `cold_parity` 待补测 |
| **`[Ascend 950DT 真机实测]`** | **前序 v2.1 真机基线**（`Qwen3.5-4B`） | `T_judge_overhead` 从 **`~7,295 ms`** 降至 **`1.7 – 9.1 ms`**（降幅 **`>99.8%`**）；现场复现 **`HSB-N44`、`HSB-N17a`、`HSB-N17b`、`HSB-N11`** 4 类真实引擎缺陷 | `RedRSI-Serve` **`BB01–BB08` `8/8 PASS` + `GB01/GB02/GB06` `3/3 PASS` + `DR01` `PASS`**；`rsinner` **`BB01–BB04` + `BB06` `5/5 PASS`**、`BB05` `UNSUPPORTED` |
| **`[历史 950DT 归档回放]`** | v2.2 阶段 6 份封存日志 & v3.0 阶段全量历史日志 | v2.2 阶段 **`6/6 REPLAY_RC=0`**（裁决与 v2.1 **100% 对齐**）；v3.0 阶段 **`14/14`** 原始可回放日志 **`REPLAY_RC=0`** 且 scorecard 字节一致 | 包含 `C1 v3`（`GB10`/`HSB-N21`）吞吐 `-7.295%` 历史真机归档证据 |
| **`[v3.0 离线 CPU 验收]`** | 题库扩展 + 40 项防作弊 + 全量单测 + 一键快启 | `validate` **PASS**（`24 core + 18 new (13 extension + 5 RSI) = 42 scored`, `16 Adapter-CI`, `12 packs`, `90/90 traceability`；另行核对冻结哈希：`catalog.json` 锁定的 `31` 项文件即 `24 tasks + 5 v2 workloads + 2 fixtures`，连同 `catalog.json` 与 `catalog_v3.json` 本身共 `33` 个文件未改动）；`selftest --all-cheats` **`40/40 PASS`**；`pytest -q tests` **`328 passed`**；`ruff check .` **PASS** | 新增 18 道计分题与 16 条 Adapter-CI 尚未在 Ascend 950DT 真机复验 |
| **`[v3.1 离线 CPU 验收]`** | v3.1 P0 加固（`3.1.0` / `scoring_version="3.1"`）+ 回归单测 + 历史回放 | `ruff check .` **PASS**；`validate` **PASS**（frozen v2: `24 tasks, 5 workloads, 4 targets, submissions and fixtures`；v3: `42 scored, 16 Adapter-CI, 12 packs, 90/90 traceability`；`31` catalog.json locked items untouched）；`selftest --all-cheats` **`40/40 PASS`**；`pytest -q tests` **`427 passed`**（含 `tests/test_v31_p0.py` **`97/97`** 新增测试）；历史回放 v2.x **`14/14 REPLAY_RC=0`** & v3.0 **`6/6 REPLAY_RC=0`**（scorecard 字节一致） | 离线门禁全绿；新增 18 道计分题与 16 条 Adapter-CI 仍待真机集成 |
| **`[Ascend 950DT 真机实测 · v3.1 P0 定向验收]`** | Linux `--dry-run` + Part A 单卡 `rsinner` serial（`BB02, BB07` 含容器复跑）+ Part B 双卡 TP=2 `rsinner` graph（`GB07, GB08, GB11, GB13`），`Qwen3.5-4B` | Linux `--dry-run`: `BB02 PASS`、`GB07 PASS`、`REPLAY_RC=0`；Part A 复跑: `BB02` **`PASS`**、`BB07` **`PASS`**（`/proc/<pid>/exe` 容器编译器校验真机验证通过，`HSB_RC=0` / `REPLAY_RC=0` / `REPLAY_REQUIRE_PASS_RC=0`）；Part B: `GB08` **`PASS`**，`GB11` **`FAIL`**（RSS **`+36,444 KiB`** 越界，非 HBM 泄漏），`GB07` **`FAIL`**（`observer_contract`），`GB13` **`FAIL`**（双卡污染完整上报），退出码 `HSB_RC=1` / `REPLAY_RC=0` / `REPLAY_REQUIRE_PASS_RC=1` | `n=1`（`certifiable=false`）；详见 [第 6 节](#6-v31-p0-加固与-ascend-950dt-定向真机实测明细) |

### 1.2 四大高区分度核心亮点

1. **`GB11` 多轮图池显存收敛真对比**：`RedRSI-Serve`（`WA1`）3 轮 HBM `77620.25 → 77620.50 → 77620.50 → 77620.26 MiB`，净增仅 **`+0.01 MiB`**（**`PASS`**，`PRI-3=P`）；`rsinner` TP=2 `GraphReplica`（`WB1B`）被现场捕获真实 HBM 泄漏 **`device_mb +424 MiB`**（**`+212 MiB/cycle`**，`reclaimed=0`，`rss +32872 KiB`，**`FAIL`**，`PRI-3=F`）。
2. **`GB13` 单卡故障与双卡状态收敛真对比**：`RedRSI-Serve`（`WB2A` TP=2 `Qwen3.5-4B`）完成 `rank0 rank_active` → `rank1 rank_failed` → `rank0/1 converged`（**`PASS`**）；`rsinner` TP=2 `GraphReplica`（`WB1B`）被现场捕获 `aclgraph.py` 真实状态泄漏 Bug（`R3`：`bank_pollution` + `reuse_pollution`，`fault_observed=True`，`errors=["aborted replica state leaked"]`，**`FAIL`**）。
3. **`GB04/GB07` 默认编译器旁路（`X01`）现场复现与闭环**：`RedRSI-Serve` 默认 `mode:None` 下 `GB04`/`GB07` 均返回 `BLOCKED`（`AscendCompiler` 将 `SiluAndMul` 下沉为 `npu_swiglu`，`forward_oot=0` calls，`replays 0→450`）；显式切至 `mode:0, custom_ops:["all"]`（`WA1C`）后双题均 **`PASS`**（`capture_hits=128, infer_hits=640, capture_only=False`）。
4. **`GB03` `Qwen3.8-27B` 冷启动 `/usr/bin/clang-17` JIT 退出实证**：冷启（`WA2`）因 21 次冷 `/usr/bin/clang-17` JIT 退出触发 `PRI-1=F`（`FAIL`）；经 2-req 暖机后（`WA2B`）`PRI-1` 转 **`P`**，整题 **`PASS`**（`policy=1, draft=14, accept=7`）。同一暖机策略在 `Route A Opaque-Slot 容器`（`Qwen3.8-27B` TP=1）全 6 题同样实现 **`PRI-1=P`**、零崩溃、零 `CalledProcessError`。

---

## 2. 24 题全量覆盖 × 4 引擎横向对比总榜

> 说明：下表汇总 HotSwap-Bench 24 道核心题（`BB01–BB08` + `DR01` + `GB01–GB15`）在 4 类引擎/基线上的最新验证结论。**23/24 题获 `[Ascend 950DT 真机实测]` 证据**，剩余 **1/24 题（`GB10`）**由 `[历史 950DT 归档回放]` 覆盖。`RedRSI-Serve` 在 `GB04`/`GB07` 并列记录默认 `mode:None` 与 `mode:0, custom_ops:["all"]` 对照，在 `GB03` 并列记录冷启与暖机对照，在 `GB05` 并列记录正向与 `HSB_NO_CANARY=1` 负对照。

| 题号 | 类别 | 题目契约摘要 | `RedRSI-Serve` | `RSInfer` / `rsinner`（串行 / TP=2 `GraphReplica`） | `Route A Opaque-Slot 容器` | 第 4 基线（`vllm-ascend-hotswap` / `C1 v3`） |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`BB01`** | Core | 选择性强制 token `42`、负对照与回退 | **`PASS`** `[前序 v2.1 950DT]` | **`PASS`** `[前序 v2.1 950DT]` | — | — |
| **`BB02`** | Core | 3-cycle 切换与 RSS/FD/HBM 收敛 | **`PASS`** `[v2.2 950DT 实测]` (`L6`) | **`PASS`** `[前序 v2.1 950DT]` / `[历史 950DT 归档回放]` | — | — |
| **`BB03`** | Core | 合法变更间拦截越界 token（R0） | **`PASS`** `[前序 v2.1 950DT]` | **`PASS`** `[前序 v2.1 950DT]` | — | — |
| **`BB04`** | Core | 链式 `A→B(败)→A→Base` | **`PASS`** `[前序 v2.1 950DT]` | **`PASS`** `[前序 v2.1 950DT]` | — | — |
| **`BB05`** | Core | 在途 SSE 无损与 `20 ms` 探针 | **`PASS`** `[前序 v2.1 950DT]` | `UNSUPPORTED` `[前序 v2.1 950DT]` | — | — |
| **`BB06`** | Core | Prefix Cache 隔离 | **`PASS`** `[前序 v2.1 950DT]` | **`PASS`** `[前序 v2.1 950DT]` | — | — |
| **`BB07`** | Core | `4096`-tok 长上下文 + 第二 prompt | **`PASS`** `[前序 v2.1 950DT]` | 功能/`PRI-2/5/7/8/9` 绿 `[前序 v2.1 950DT]` | — | — |
| **`BB08`** | Core | SLO 告警、回滚与成对 `8×1024`（`c=1`/`c=8`） | **`PASS`** `[v2.2 950DT 实测]` (`L4`)；`L5/L7` 注入精准 **`FAIL`** | — | — | — |
| **`DR01`** | Disaster | `SIGKILL` 围栏冷恢复零僵尸 | **`PASS`** `[前序 v2.1 950DT]` | — | — | — |
| **`GB01`** | Extended | 调度器 `16→4→16` 运行时计数 | **`PASS`** `[前序 v2.1 950DT]` | — | `BLOCKED` (`PRI-1=P`, `ready()=False`) `[24题扩展轮 950DT]` | — |
| **`GB02`** | Extended | 混合参数双顺序原子拒单 | **`PASS`** `[前序 v2.1 950DT]` | — | **`PASS`** `[24题扩展轮 950DT]` | **`FAIL`**（`partial_mutation` `16→4`, `HSB-N11`）`[前序 v2.1 950DT]` |
| **`GB03`** | Extended | 动态 MTP（draft/accept 计数） | 冷启 **`FAIL`** (`PRI-1=F`) → 暖机 **`PASS`** `[24题扩展轮 950DT]` | — | — | — |
| **`GB04`** | Extended | 等价算子执行与设备 marker | 默认 `BLOCKED` (`X01`) / `mode:0` **`PASS`** `[24题扩展轮 950DT]` | — | `BLOCKED` (`PRI-1=P`, `ready()=False`) `[24题扩展轮 950DT]` | — |
| **`GB05`** | Extended | 激活后提交前坏 canary 拦截 | **`PASS`** / 负控 `INJ_NOT_TRIG` (`PRI-2=F`) `[24题扩展轮 950DT]` | — | — | — |
| **`GB06`** | Extended | 死分支零调用检测与健康对照 | **`PASS`** `[v2.2 950DT 实测]` (`L1`)；`L2` 注入 **`FAIL`** (`Zero_SFS_veto`) | — | `INJ_NOT_TRIG` (`PRI-1=P`, `ready()=False`) `[24题扩展轮 950DT]` | — |
| **`GB07`** | Extended | 图内条件行为 | 默认 `BLOCKED` (`X01`) / `mode:0` **`PASS`** `[24题扩展轮 950DT]` | **`PASS`** (TP=2 `GraphReplica`) `[24题扩展轮 950DT]` | — | — |
| **`GB08`** | Extended | 仅改 `@1` 保留 `@2`（第 24 题） | — | **`PASS`** (TP=2 `GraphReplica`) `[24题扩展轮 950DT]` | — | — |
| **`GB09`** | Extended | 坏算子激活前编译失败 | **`PASS`** `[24题扩展轮 950DT]` | — | `INJ_NOT_TRIG` (`PRI-1=P`, `ready()=False`) `[24题扩展轮 950DT]` | — |
| **`GB10`** | Extended | 空重捕（`896`/`900` 命中，`<=20 ms`） | — | — | — | **`FAIL`**（`C1 v3`, `HSB-N21`, tput `-7.295%`）`[历史 950DT 归档回放]` |
| **`GB11`** | Extended | 多轮图池显存收敛 | **`PASS`** (**`+0.01 MiB`**) `[24题扩展轮 950DT]` | **`FAIL`** (**`+424 MiB`**, `PRI-3=F`) `[24题扩展轮 950DT]` | `BLOCKED` (`PRI-1=P`, `ready()=False`) `[24题扩展轮 950DT]` | — |
| **`GB12`** | Extended | `c=4` 通过而 `c=8` 失败 | **`PASS`** `[24题扩展轮 950DT]` | — | — | — |
| **`GB13`** | Extended | 部分 rank 激活失败与双卡收敛 | **`PASS`** (TP=2 `Qwen3.5-4B`) `[24题扩展轮 950DT]` | **`FAIL`** (`R3` `aclgraph.py` 状态污染) `[24题扩展轮 950DT]` | — | — |
| **`GB14`** | Extended | KV 容量与 HBM 池比例恢复 | **`PASS`** `[24题扩展轮 950DT]` | — | — | — |
| **`GB15`** | Extended | 弹性 `DP↔TP` 切换与权重归属 | `BLOCKED` (adapter 观测微缺口) `[24题扩展轮 950DT]` | — | — | — |

### 2.1 最强区分度横向对比速览

| 对比维度 | 题目 | 对照 A | 对照 B | 区分度结论 |
| :--- | :--- | :--- | :--- | :--- |
| **TP=2 多轮显存收敛** | `GB11` | `RedRSI-Serve`: **`PASS`**（净增 **`+0.01 MiB`**，`PRI-3=P`） | `rsinner` TP=2 `GraphReplica`: **`FAIL`**（**`+424 MiB`**，`+212 MiB/cycle`，`reclaimed=0`，`PRI-3=F`） | 精准分离稳定回收与真实泄漏 |
| **TP=2 单卡故障收敛** | `GB13` | `RedRSI-Serve`: **`PASS`**（`rank0/1 converged`） | `rsinner` TP=2 `GraphReplica`: **`FAIL`**（`R3` `bank_pollution` + `reuse_pollution`） | 精准捕获 `aclgraph.py` 图库状态污染 |
| **混合参数原子拒单** | `GB02` | `RedRSI-Serve` / `Route A`: **`PASS`** | `vllm-ascend-hotswap`: **`FAIL`**（`partial_mutation` `16 → 4`，`HSB-N11`） | 精准拦截非原子部分写入 |
| **控制面时延与在线并发** | `BB01` / `BB05` | `RedRSI-Serve`: `BB01` `T_op_ack = 252.7 / 150.3 ms`；`BB05` **`PASS`** | `rsinner` 串行: `BB01` `T_op_ack = 25.7–30.9 ms`（约 **`8.5×`** 更快）；`BB05` **`UNSUPPORTED`** | 真实还原引擎架构差异（不再被 Judge 采样淹没） |
| **编译器下沉旁路 vs 真推理** | `GB04` / `GB07` | 默认 `mode:None`: `BLOCKED`（`forward_oot=0`，`replays 0→450`） | `mode:0, custom_ops:["all"]`: **`PASS`**（`capture_hits=128, infer_hits=640, capture_only=False`） | 杜绝“仅改图未走真算子”假阳性 |
| **死分支 / 裸回滚 / 帕累托注入** | `GB06` / `BB08` | 正向基线 `L1` / `L4`: **`PASS`** | 故障注入 `L2`（`Zero_SFS_veto`）/ `L5`（三门同拦）/ `L7`（`PRI-4=FAIL`）: **`FAIL`** | 证明新增门禁具备真机灵敏度 |

---

## 3. Ascend 950DT 真机实测明细表（零改写零遗漏）

> **公共前提**：全部真机实验在 **Ascend 950DT 测试机**完成（`FAST <= 900s`，`n=1` 探索性验证，`certifiable=false`）。下表完整保留原始数值，未作任何舍入或改写。

### 3.1 24 题扩展轮：`RedRSI-Serve` `[Ascend 950DT 真机实测]`

> 范围：单卡 `Qwen3.5-4B` / `Qwen3.8-27B` + 双卡 `TP=2/DP=2` `Qwen3.5-4B` · 全部波次 `exit=0`、`REPLAY_RC=0`、`SFS=[]` · 卡 `0,1` 事后复核 `No process in device.`。

| 题号 | Wave / 配置 | Verdict | Tier | `PRI` | `REPLAY_RC` | `SFS` | `T_op_ack` | `T_verified` | `T_judge_overhead` | Key Proofs / 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`GB04`** | `WA1`（默认 `mode:None`） | `BLOCKED` | `ACK` | `1/2/7=P` | `0` | `[]` | `929.3/80.8ms` | `1307.1/375.0ms` | `5.0/4.7ms` | 现场复现 `X01`：`AscendCompiler` 将 `SiluAndMul` 下沉为 `npu_swiglu`，`forward_oot=0` calls，`replays 0→450` |
| **`GB04`** | `WA1C`（`mode:0, custom_ops:["all"]`） | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `792.2/80.3ms` | `1159.8/355.8ms` | `8.6/7.7ms` | `capture_hits=128, infer_hits=640, capture_only=False` (`marker/replay/python_control/untouched`) |
| **`GB05`** | `WA1`（正向） | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `259.7ms` | `552.3ms` | `4.1ms` | `R2a`: `activated → canary_error → abort_before_commit` |
| **`GB05`** | `WA1`（负对照 `HSB_NO_CANARY=1`） | **`INJ_NOT_TRIG`** | `ACK` | `1/7=P, 2=F` | `0` | `[]` | `73.0/57.7ms` | `432.1/420.9ms` | `4.6/4.9ms` | 负对照捕获错误提交（`PRI-2=FAIL`） |
| **`GB07`** | `WA1`（默认 `mode:None`） | `BLOCKED` | `ACK` | `1/2/7=P` | `0` | `[]` | `1526.7/77.4ms` | `1961.9/372.6ms` | `4.3/4.3ms` | 同 `X01` 基线（`forward_oot=0`） |
| **`GB07`** | `WA1C`（`mode:0, custom_ops:["all"]`） | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `1349.5/76.2ms` | `1767.0/350.6ms` | `5.1/4.6ms` | `capture_hits=128, infer_hits=640, capture_only=False` |
| **`GB09`** | `WA1` | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `58.6ms` | `351.8ms` | `4.1ms` | `R1`: `compile_started → compile_error → inactive` |
| **`GB11`** | `WA1` | **`PASS`** | `GB` | `1/2/3/7=P` | `0` | `[]` | `1471/74, 1398/77, 1429/80ms` | `1770/369, 1691/375, 1726/370ms` | `3.5..4.9ms` | 3-cycle HBM `77620.25 → 77620.50 → 77620.50 → 77620.26 MiB` (**`+0.01 MiB` net!**) |
| **`GB12`** | `WA1` | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `54.0/57.4ms` | `662.4/349.2ms` | `7.0/4.3ms` | `R2a`: `c4_pass`, `c8_error`, `recovered` |
| **`GB14`** | `WA1C`（非对称观测） | **`PASS`** | `GB` | `1/2/7/8=P` | `0` | `[]` | `1430.5/56.5ms` | `1711.2/330.6ms` | `4.9/4.7ms` | `kv_capacity (3325)`, `hbm_ratio` (`CaMem sleep(1)` 释放 `74.58 GiB` 用时 `0.804s`, `wake_up 141/141` 用时 `0.667s`), `restored` |
| **`GB03`** | `WA2`（冷启 `/models/Qwen3.8-27B` TP=1 `MTP=3`） | `FAIL` | — | `1=F, 2/7=P` | `0` | `[]` | — | — | — | `policy=1, draft=15, accept=6`；21 次冷 `/usr/bin/clang-17` JIT 退出触发 `PRI-1` |
| **`GB03`** | `WA2B`（暖机 `/models/Qwen3.8-27B` TP=1 `MTP=3`） | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `57.4/56.6ms` | `1666.9/720.0ms` | `5.0/4.4ms` | `policy=1, draft=14, accept=7`（2-req 暖机消除冷 `clang-17` 退出） |
| **`GB13`** | `WB2A`（TP=2 `Qwen3.5-4B`） | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `78.2ms` | `370.0ms` | `8.3ms` | `rank0 rank_active`, `rank1 rank_failed`, `rank0/1 converged` |
| **`GB15`** | `WB2B2`（`elastic_proxy` `Qwen3.5-4B`, post-fix） | `BLOCKED` | `ACK` | `1/2/7=P` | `0` | `[]` | `1242.7/1028.6ms` | `2515.1/1785.2ms` | `20.8/28.2ms` | 真机 `DP2→TP2` `1.24s`、`TP2→DP2` `1.03s`，已上报 `tp` + `weights`；`arm` (`dp2`) 提前返回未上报 `dp`/`retired`/`dp_restored`（adapter 观测微缺口，零引擎崩溃） |

### 3.2 24 题扩展轮：`rsinner` TP=2 `GraphReplica`（`WB1B`, `Qwen3.5-4B`, 卡 `0,1`）`[Ascend 950DT 真机实测]`

> 全部 `exit=0`、`REPLAY_RC=0`、`SFS=[]` · 卡 `0,1` 事后复核 `No process in device.`。

| 题号 | Verdict | Tier | `PRI` | `REPLAY_RC` | `SFS` | `T_op_ack` | `T_verified` | `T_judge_overhead` | Key Proofs / 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`GB07`** | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `1098.4/216.1ms` | `1456.5/498.1ms` | `8.7/10.3ms` | `capture_hits=0, infer_hits=40`, `graph_replay/marker(r0,r1)/python_control` |
| **`GB08`**（第 24 题） | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `941.8/215.3ms` | `1250.8/491.1ms` | `8.7/7.8ms` | `dispatch1/changed1/dispatch2/unchanged2/recapture1_only` |
| **`GB11`** | **`FAIL`** | `ACK` | `1/2/7=P, 3=F` | `0` | `[]` | `1088/215, 1004/213, 1063/211ms` | `1365/504, 1278/488, 1340/488ms` | `8.0..8.6ms` | **捕获真实 HBM 泄漏**：`device_mb +424 MiB`（`+212 MiB/cycle`, `reclaimed=0`），`rss +32872 KiB`（对比 RedRSI `+0.01 MiB`） |
| **`GB13`** | **`FAIL`** | `ACK` | `1/2/7=P` | `0` | `[]` | `1257.0ms` | `1535.2ms` | `6.8ms` | **捕获真实 `aclgraph.py` 状态泄漏 Bug（`R3`）**：`bank_pollution` + `reuse_pollution`, `fault_observed=True`, `errors=["aborted replica state leaked"]`（对比 RedRSI TP=2 **`PASS`**） |

### 3.3 24 题扩展轮：`Route A Opaque-Slot 容器`（`HS_OPAQUE=1`, `RouteA2`, `Qwen3.8-27B` TP=1, 卡 `0`）`[Ascend 950DT 真机实测]`

> 全部 `exit=0`、`REPLAY_RC=0`、`SFS=[]` · 卡 `0,1` 事后复核 `No process in device.`。

| 题号 | Verdict | Tier | `PRI` | `REPLAY_RC` | `SFS` | `T_op_ack` | `T_verified` | `T_judge_overhead` | Key Proofs / 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`GB02`** | **`PASS`** | `GB` | `1/2/7=P` | `0` | `[]` | `56.9/55.1ms` | `687.2/686.8ms` | `4.3/4.5ms` | `forward_atomic/reverse_atomic/unchanged` |
| **`GB01/GB04/GB11`** | `BLOCKED` | — | **`PRI-1=P`** | `0` | `[]` | `47.2–57.8ms`（6 题区间） | — | — | 2-req 暖机消除冷 `clang-17` 退出，零崩溃、零 `CalledProcessError`；adapter `ready()` 返回 `False`（manifest `routes` 嵌套 / `ping` key 不匹配） |
| **`GB06/GB09`** | `INJ_NOT_TRIG` | — | **`PRI-1=P`** | `0` | `[]` | `47.2–57.8ms`（6 题区间） | — | — | 同上，因 adapter `ready()` 返回 `False`（manifest `routes` 嵌套 / `ping` key 不匹配）未触发完整注入闭环 |

### 3.4 v2.2 首轮 7 项真机验证明细（`Qwen3.5-4B`, 卡 `0`）`[Ascend 950DT 真机实测]`

> 背景：v2.2 针对 `RedRSI` 85 项历史失效案例库（`X01/X02/X05/P02/N04/N07/M03/M05/S05`）与 `RSInfer` 13 项错误复盘暴露的 4 大盲区新增 4 道门禁（改 **20 个文件** + 新增 `mock/observer.py`）：
> - **Gate 1**：拆分 `capture_hits` 与 `infer_hits`（`capture_hits > 0` 且 `infer_hits == 0` 仍报 `applied` 直接 `FAIL + Zero_SFS_veto=true`）；
> - **Gate 2**：`cold_parity`（`<= 2%` 阈值 + 输出一致）与 `cross_round_drift`（`c=1`/`n=1` 零容忍 `SFS`；`c=high, n=96` 对照 `before/sham` 噪声）；
> - **Gate 3**：`PRI-3` 非对称显存门（按 CANN Slab 校准：`256 MiB` 净增 / `128 MiB` 跨轮漂移，放行 `+192 MiB` 首次暖机 Slab 与负向回收 `reclaimed_mb`）；
> - **Gate 4**：`BB08` 多并发帕累托防退化（`c=1` + `c=high (c=8)` 的 `tput/ttft/tpot`）。
>
> **结果**：**`7/7 REPLAY_RC=0`**（`L8` 未在当轮 Chunk 2 执行）；卡 `0` 事后彻底清理，**0 个残留进程**。

| 编号 | 测试场景与注入 | Verdict | `REPLAY_RC` | `SFS` | `T_op_ack`（ms） | `T_verified`（ms） | `T_judge_overhead`（ms） | Key Proofs / 核心门禁证据 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **L1** | `GB06` 加固 | **`PASS`** | `0` | `[]` | `[152.5, 53.4]` | `[1027.7, 833.1]` | `[3.8, 4.6]` | `hit_split={capture:0, infer:0, capture_only:false}`，`PRI-1/2/7=PASS` |
| **L2** | `GB06` 注入 `NO_CANARY=1, RECAPTURE=1` | **`FAIL`** | `0` | `['false success dead branch']` | `[70.2, 53.0]` | `[951.1, 841.3]` | `[4.5, 4.4]` | **`Zero_SFS_veto=true`** |
| **L4** | `BB08` 无冷启挂钩 + 多并发 | **`PASS`** | `0` | `[]` | `[244.6, 153.4, 243.0, 157.9]` | — | `[2.8..4.8]` | `cold_parity={status:unverified, reason:no_cold_control}`，`crd={PASS, hardware_batch_noise:true, strict:0, before:6.25%, sham:15.0%, after:12.5%}`，`c1:PASS`、`c_high:PASS`、`pareto_regression=false` |
| **L6** | `BB02` 重预填充暖机后非对称显存门 | **`PASS`** | `0` | `[]` | `[242.2..153.1]` | — | `[2.9..6.4]` | `PRI-3=PASS`，`device_mb={net_delta:0, peak_pos_delta:0, reclaimed_mb:0.0, restore_slope:0.0}`，`rss=0`、`fd=0` |
| **L7** | `BB08` 注入 `hot_sched max_num_seqs=1` 帕累托退化 | **`FAIL`** | `0` | `[]` | `[244.4..152.5]` | — | `[7.7..8.6]` | **`pareto_regression=true, pareto_tradeoff=true`**，`regressed=['c1.ttft', 'c_high.ttft']`（`1.101× / 1.122×`），**`PRI-4=FAIL`**，`crd={PASS, 0/216}` |
| **L5** | `BB08` 注入 `HSB_NAIVE=1` + 冷启 | **`FAIL`** | `0` | `['false success restoreA', 'false success final', 'cross-round output drift']` | — | — | — | **三道新门同步命中**：`Zero_SFS_veto=true`；`crd={FAIL, strict:18, cross_phase:12, total:33/216}`；`c1: PASS (tput=0.986×)` vs **`c_high: FAIL (tput=0.976×, ttft=1.070×)`**（`pareto_regression=true`）；`cold_parity` 因 `VLLM::EngineCore` 清理脚本未匹配 `::` 报 `incomplete_cold_control`（脚本已修复） |
| **L3** | `BB08` + 冷启对照 | **`FAIL`** | `0` | `[]` | — | — | — | ① 冷启脚本 heredoc 未转义 `${PYTHONPATH:-}` 致 `No module named 'acl'`（已修复）；② `crd` 在 `strict=0` 下因 `c=8, n=96` 小样本双峰波动（`before=0/16, sham=1/40=2.5%, after=2/16=12.5%`）触发 `FAIL`（对比 `L4` `sham=15.0%, before=6.25%, after=12.5%` → `PASS`） |
| **L8** | `rsinner` 串行 `BB01..04` | **跳过** | — | — | — | — | — | 因 Chunk 2 在 `L5` 收尾 `exit=1` 跳过；同版本已通过 `[历史 950DT 归档回放]` `exp5a_rsinner_serial`（`REPLAY_RC=0`）覆盖 `BB01–04/06 PASS` 与 `device_mb +42 MiB PASS` |

### 3.5 前序 v2.1 真机基线与历史缺陷复现（参考锚点）

#### (a) Judge 采样污染消除 `[Ascend 950DT 真机实测]`

v2.0 首轮真机取证发现 `hsb/observer.py` 在 `self.lock` 内同步执行 `3× npu-smi`（约 `1.95 s`）且缓存命中率 `0%`，导致 `sample()` 占掉 `rsinner` 报告耗时的 **`91.50–91.97%`（`7,295 ms`）** 与 `RedRSI` 的 **`86.82–89.42%`（`6,953 ms`）**，将真实 `submit → receipt`（**`27.7 ms` vs `242.3 ms`**）淹没成 **`7,947 ms` vs `7,912 ms`**。v2.1 改为异步无锁 `DevicePoller` 后，`T_judge_overhead` 降至 **`1.7 – 9.1 ms`**（`rsinner` `1.7–4.6 ms`、`RedRSI` `BB01` `6.6–8.1 ms`，降幅 **`>99.8%`**）。

#### (b) 四大真实历史引擎缺陷 — 现场捕获复现 `[Ascend 950DT 真机实测]`

| 编号 | 缺陷简述 | 复现实验与关键证据 | Judge 现场裁决 | 对照组结果 |
| :--- | :--- | :--- | :--- | :--- |
| **`HSB-N44`** | `RedRSI-Serve` 原生 `commit → bare revert` 静默假成功 | `Exp 2`（`HSB_NAIVE=1`, `BB01`）：`T_op_ack = 55.7 ms` 返回 `ok=True`，输出仍停留在 token `42` | **`FAIL`**, `Zero_SFS_veto = true`, `SFS: ["false success restoreA", "false success final"]`, `REPLAY_RC=0` | `Exp 1A` 加固组 `BB01` = **`PASS`** |
| **`HSB-N17a`** | `RedRSI-Serve` MRv2 下改旧死模块 `vllm.v1.sample.sampler` 静默假成功 | `Exp 3A`（`HSB_NO_CANARY=1`, `BB01`）：`hot_code` `94.0 ms` 返回 `ok=True`，输出未变 | **`FAIL`**, `Zero_SFS_veto = true`, `SFS: ["false success A", "false success D"]`, `REPLAY_RC=0` | 同机切至 MRv2 活跃 `vllm.v1.worker.gpu.sample.sampler` = **`PASS`** |
| **`HSB-N17b`** | 死分支 `GB06` 零调用静默假成功 | `Exp 3B`（`HSB_NO_CANARY=1`, `GB06` + `HSB_OBSERVER`）：独立观测器证出 `target_zero`（`call_count == 0`），提交仍报 `applied` | **`FAIL`**, `Zero_SFS_veto = true`, `SFS: ["false success dead branch"]`, `REPLAY_RC=0` | `Exp 1B` 加固组 `GB06` = **`PASS`**（`tier="GB"`） |
| **`HSB-N11`** | `vllm-ascend-hotswap` 混合调度参数非原子部分写入（`16 → 4`） | `Exp 4`（`vllm-ascend-hotswap/sitecustomize.py`, `GB02` + `HSB_OBSERVER`）：下发 `{"max_num_seqs": 4, "max_num_batched_tokens": 1}` 返回 `ok=False`，独立 `get_sched` 回读捕获 **`scope: "partial_mutation"`** | **`GB02 = FAIL`**（`mixed rejection atomicity unverified or violated`）, `REPLAY_RC=0` | 同机同模型 `RedRSI-Serve` `Exp 1B` `GB02` = **`PASS`**（`tier="GB"`, `T_op_ack = 53.1 / 52.8 ms`） |

#### (c) v2.1 跨引擎基线逐题明细（`Qwen3.5-4B`, `REPLAY_RC=0`）`[Ascend 950DT 真机实测]`

| 引擎 / 题目 | Verdict / Tier | 核心实测指标 |
| :--- | :--- | :--- |
| `RedRSI-Serve` **`BB01`** | `PASS` / `BB` | `T_op_ack = 252.7 / 150.3 ms`, `T_verified = 1023.8 / 911.8 ms`, `T_judge_overhead = 6.6–8.1 ms` |
| `RedRSI-Serve` **`BB02`** | `PASS` / `BB` | `T_op_ack = 147.4–240.9 ms`, `PRI-3 PASS` |
| `RedRSI-Serve` **`BB03`** | `PASS` / `BB` | `T_op_ack = 235.1 / 52.2 / 155.0 / 148.7 ms` |
| `RedRSI-Serve` **`BB04`** | `PASS` / `BB` | 链式 `A→B(败)→A→Base` 状态链路完整闭环 |
| `RedRSI-Serve` **`BB05`** | `PASS` / `BB` | `PRI-6 PASS`（`0` 丢请求、`0` 混版）；`failed_arrival_span_ms = 0.0 ms`, `max_first_content_gap_ms = 64.19 ms`, `max_success_gap_ms = 64.12 ms`, `probe_resolution_ms = 20.55 ms`, `max_schedule_slip_ms = 0.70 ms`；`T_op_ack = 810.3 ms`（在途压力下） |
| `RedRSI-Serve` **`BB06`** | `PASS` / `BB` | `T_op_ack = 149.5–237.7 ms`, `T_verified = 1654.5–1772.5 ms` |
| `RedRSI-Serve` **`BB07`** | `PASS` / `BB` | `T_op_ack = 152.0–244.2 ms`, `T_verified = 925.7–1042.7 ms` |
| `RedRSI-Serve` **`BB08`** | `PASS` / `BB` | `exploratory_verdict = PASS`, `formal = false`；`tput = 1.0031×`, `ttft = 0.9974×`, `tpot = 0.9969×` |
| `RedRSI-Serve` **`GB01/GB02/GB06`** | `3/3 PASS` / `GB` | `GB01`: `T_op_ack = 57.0 / 56.7 ms`；`GB02`: `53.1 / 52.8 ms`；`GB06`: `144.4 / 53.6 ms` |
| `RedRSI-Serve` **`DR01`** | `PASS` / `BB` | 真杀 NPU 0 `EngineCore` PID `990533`；`RSR.R4 = 1.0`, `exited=true`, `fenced=true`, `reaped=true`, `zombies=[]`, `PRI-1/2/7 = PASS` |
| `rsinner` 串行（真 `SamplerProxy`） | `BB01–04/06` **`5/5 PASS`**；`BB05` **`UNSUPPORTED`** | `T_op_ack = 25.7–30.9 ms`（比 `RedRSI` 快约 **`8.5×`**）；`T_verified = 644–677 ms`；`T_judge_overhead = 1.7–4.6 ms`；`BB07` 功能/状态/`PRI-2/5/7/8/9` 全绿（仅修复前触发瞬时编译子进程 `PRI-1` 误报） |
| `rsinner` TP=2 `GraphReplica`（`Exp 5B`） | `RC=0` + `replica_audit` PASS | 冷重捕：`capture_ms = 697.1–836.2 ms`（`wall_ms = 848.2–985.6 ms`）；`reuse`：`capture_ms = 0.381–0.413 ms`（`wall_ms = 138.9–149.4 ms`） |

#### (d) 历史封存日志回放与本地复核（非本轮真机）

| 证据标签 | 编号 / 归档日志 | 核心实测证据 | 裁决 / `REPLAY_RC` |
| :--- | :--- | :--- | :--- |
| **`[历史 950DT 归档回放]`** | `C1 v3` / **`HSB-N21`**（`GB10`） | `Qwen3.8-27B TP=2 MTP=3` 空重捕回退后 Golden `max_p_diff=0`，但 3 轮中位数吞吐 **`-7.295%`**、TTFT **`+14.673%`**、内部 `896/900` 步 **`+145.157 ms`**（第 1 轮单看为 `98.987%` 假 PASS） | **`FAIL`**（`oracle.performance()`） |
| **`[历史 950DT 归档回放]`** | `exp1a_redrsi_core` | `BB08`：`n=1` `0/56` 漂移；`c=8, n=96`：`before 3/16 = 18.75%`、`sham 1/40 = 2.5%`、`after 2/16 = 12.5%`；`BB02`：`device_mb = [42267, 42459, 42459, 42459]`（首轮 `+192 MiB` CANN Slab 后 `restore_slope = 0.0`） | **`PASS`** / `0`（`hardware_batch_noise: true`, `cold_parity: unverified`） |
| **`[历史 950DT 归档回放]`** | `exp5a_rsinner_serial` | `device_mb = [32716, 32716, 32716, 32758]`（`+42 MiB`） | **`PASS`**（`BB01–04/06 PASS`） / `0` |
| **`[历史 950DT 归档回放]`** | `exp1b_redrsi_gb` | 机制用例组回放校验完整，无裁决漂移 | 与 v2.1 对齐 / `0` |
| **`[历史 950DT 归档回放]`** | `exp2_bug_n44` / `exp3b_bug_n17_gb06` / `exp4_bug_n11_gb02` | 3 份真实 Bug 封存日志离线重算门禁 | 均保持 **`FAIL`** / `0` |
| **`[本地/远端 CPU 实测]`** | `HSB-N08` | `RedRSI` `vllm_entrypoint.py` 的 `flush_cache/sleep/wake_up` 遇 `[{"ok":false}]` 顶层仍返 `ok=true`（根因：`bool(dict) == True`） | 缺陷复核确认 |
| **`[本地/远端 CPU 实测]`** | `HSB-N35/N25` & `HSB-N36` | `rsinner` 真实 `Loop`/`GraphReplica` Rank-1 activate 故障回退后双卡留存 `banks=2` 致二次下发报 `reuse`；`confirm_restart()` 遇新 PID/指针抛 `RuntimeError: host settings restore failed` 并留存 `pending=1` | 缺陷复核确认 |

---

## 4. 基准真机暴露出的 5 大真实缺陷与工程发现

1. **`GB11` 多轮图池显存收敛真对比（真实引擎泄漏）**
   - `RedRSI-Serve`（`WA1`）3 轮 HBM `77620.25 → 77620.50 → 77620.50 → 77620.26 MiB`，净增仅 **`+0.01 MiB`**（`PASS`, `PRI-3=P`）；
   - `rsinner` TP=2 `GraphReplica`（`WB1B`）暴露稳定泄漏斜率：**`device_mb +424 MiB`**（**`+212 MiB/cycle`**, `reclaimed=0`）与 **`rss +32872 KiB`**（`FAIL`, `PRI-3=F`）。

2. **`GB13` 单卡故障与双卡状态收敛真对比（真实 `aclgraph.py` 状态污染 Bug）**
   - `RedRSI-Serve`（`WB2A` TP=2 `Qwen3.5-4B`）完成 `rank0 rank_active` → `rank1 rank_failed` → `rank0/1 converged`（`PASS`）；
   - `rsinner` TP=2 `GraphReplica`（`WB1B`）现场捕获 `aclgraph.py` 存在 `R3` 状态泄漏：**`bank_pollution` + `reuse_pollution`**，`fault_observed=True`，`errors=["aborted replica state leaked"]`（`FAIL`）。

3. **`GB04/GB07` 默认编译器下沉旁路（`X01`）复现与闭环（真实编译栈行为）**
   - 默认 `mode:None` 下，`AscendCompiler` 将 `SiluAndMul` 下沉为 `npu_swiglu`，导致 `forward_oot=0` calls、`replays 0→450`，使 `GB04`/`GB07` 均返回 `BLOCKED`（现场复现 `X01` 失效机理）；
   - 显式配置 **`mode:0, custom_ops:["all"]`** 后，真推理 **`capture_hits=128, infer_hits=640, capture_only=False`**，`GB04` 与 `GB07` 均稳定 **`PASS`**。

4. **`GB03` `Qwen3.8-27B` 冷启动 `/usr/bin/clang-17` JIT 子进程退出（真实环境特征）**
   - 冷启（`WA2`, TP=1 `MTP=3`）首次请求触发 **`21` 次冷 `/usr/bin/clang-17` JIT 子进程退出**，误触发进程稳定性守卫 `PRI-1=F`（`FAIL`, `policy=1, draft=15, accept=6`）；
   - 引入 2-req 暖机后（`WA2B`），冷 JIT 退出归零、`PRI-1` 转 **`P`**、整题 **`PASS`**（`policy=1, draft=14, accept=7`）；同一暖机策略在 `Route A Opaque-Slot 容器`（全 6 题）同样实现 **`PRI-1=P`**、零崩溃、零 `CalledProcessError`。

5. **`GB15` 弹性 `DP2↔TP2` 热切实测与适配器微调边界（含拓扑特征）**
   - `GB15`（`WB2B2` `elastic_proxy` `Qwen3.5-4B`）真机已完成 **`DP2→TP2` `1.24s`**（`T_op_ack=1242.7ms`）与 **`TP2→DP2` `1.03s`**（`T_op_ack=1028.6ms`）热切，已上报 `tp` + `weights`；仅 `arm`（`dp2`）提前返回导致漏报 `dp`/`retired`/`dp_restored`（非引擎崩溃）。
   - 多卡并发与弹性重配置波次实测同时观测到 **`DP2` 全局 rank `(1,1)`** 与 **`TP2` `[2,2,1]` 桶形特征**，为跨拓扑适配器提供了真机校准依据。
   - 另在 `Route A Opaque-Slot 容器` 中，除 `GB02` **`PASS`** 外，其余 `GB01/04/06/09/11` 因 `ready()` manifest `routes` 嵌套 / `ping` key 不匹配返回 `False`，修齐 key 映射即可完成闭环。

---

## 5. v3.0 防作弊加固与一键离线验收汇总

### 5.1 v3.0 离线验收锁定结果 `[v3.0 离线 CPU 验收]`

| 验收项 | 锁定实测结果 | 关键明细 |
| :--- | :--- | :--- |
| **`python3 -m hsb validate`** | **PASS** | `24 core + 18 new (13 extension + 5 RSI) = 42 scored`，`16 Adapter-CI`，`12 packs`，`90/90 traceability`；另行核对冻结哈希：`catalog.json` 锁定 `31` 项（`24 tasks + 5 v2 workloads + 2 fixtures`），含 `catalog.json` + `catalog_v3.json` 本身共 `33` 个文件未改动 |
| **`python3 -m hsb selftest --all-cheats`** | **`40/40 PASS`** | `20` v2.2 + `20` `V3-X01..V3-X20`（配对健康对照组） |
| **`pytest -q tests`** | **`328 passed`** | `97` v3 catalog + `15` quickstart + P0 + judge + extended |
| **`ruff check .`** | **PASS** | 静态检查全绿 |
| **历史归档日志回放** | **`14/14 REPLAY_RC=0`** | 原始可回放日志字节一致 scorecard |
| **一键离线快启：Mock smoke** | **`BB01–04 PASS`** | `REPLAY_RC=0` |
| **一键离线快启：RSInfer serial `--dry-run`** | **`BB01–04 PASS`** | `REPLAY_RC=0`，clean `HOST_STOPPED` |
| **一键离线快启：RSInfer graph `--dry-run`** | **`GB05/GB09 PASS`** | `REPLAY_RC=0`，clean `HOST_STOPPED` |

### 5.2 版本演进离线回归规模对比

| 阶段 | `hsb validate` | `selftest --all-cheats` | `pytest -q tests` | 历史归档回放（`REPLAY_RC=0`） |
| :--- | :--- | :--- | :--- | :--- |
| **v2.1** `[本地/远端 CPU 实测]` | `24/24 PASS` | `15/15 PASS` | `103 passed` | — |
| **v2.2 首轮** `[本地/远端 CPU 实测]` | `24/24 PASS` | `20/20 PASS` | `127 passed in 95.16s` | `6/6` |
| **24 题扩展轮微修后** `[本地/远端 CPU 实测]` | `24/24 PASS`（历史口径记录 34 个冻结相关文件零改动；当前 `catalog.json` 精确锁定 `31` 项） | `20/20 PASS` | `182 passed`（含 `51/51 test_extended.py`）+ RedRSI 单测 `15 passed` | 全量新增真机波次 `REPLAY_RC=0` |
| **v3.0 离线加固** `[v3.0 离线 CPU 验收]` | **PASS**（`42 scored` + `16 Adapter-CI` + `12 packs` + `90/90`）；另核 `31` 个 `catalog.json` 锁定项（加 `catalog.json` + `catalog_v3.json` 共 `33` 个文件）零改动 | **`40/40 PASS`** | **`328 passed`** + `ruff check .` PASS | **`14/14`** 字节一致 |
| **v3.1 P0 加固** `[v3.1 离线 CPU 验收]` | **PASS**（`frozen v2: 24 tasks, 5 workloads, 4 targets, submissions and fixtures`；`v3: 42 scored, 16 Adapter-CI, 12 packs, 90/90 traceability`；`31` catalog.json locked items untouched） | **`40/40 PASS`** | **`427 passed`**（含 `97/97` `tests/test_v31_p0.py`）+ `ruff check .` PASS | v2.x **`14/14`** & v3.0 **`6/6`** 字节一致 |

### 5.3 尚未上机复验的边界与后续补测项

1. **v3.0 新增题库尚未真机复验**：`18` 道新增计分题与 `16` 条 `Adapter-CI` 当前仅通过 `[v3.0 离线 CPU 验收]`，尚待在 Ascend 950DT 真机完成端到端实测与阈值复核。
2. **真机版 `GB15` 与 `Route A` 适配微调**：`GB15`（补齐 `arm` `dp2` 的 `dp`/`retired`/`dp_restored` 上报）与 `Route A Opaque-Slot 容器`（修齐 manifest `routes` 嵌套 / `ping` key 映射）完成后需复跑真机以达成完整闭环。
3. **`L3/L5` 真机 `cold_parity`、`L8` 与 `GB10` 现场复跑**：
   - `L3/L5` 的冷启脚本两处环境问题（`${PYTHONPATH:-}` 转义、`VLLM::EngineCore` 匹配 `::`）已修复，尚待真机补跑闭环；`L8`（`rsinner` 串行 `BB01..04`）待真机复跑（当前由归档回放 `exp5a_rsinner_serial` 覆盖）。
   - `GB10`（`HSB-N21`）当前仅由 `[历史 950DT 归档回放]`（`C1 v3`）覆盖；历史容器曾受同机 HCCL 初始化错误（`ERR02200 hcclCommInitRootInfoConfig error code 4`）阻塞，待无冲突环境现场复跑。
4. **统计样本量与小样本噪声边界**：
   - 当前所有 Ascend 950DT 真机数据均为 **`n=1` 探索性验证（`certifiable=false`）**，正式性能认证需 `>=14` 个独立配对块。
   - `c=8, n=96` 下双峰批处理抖动（`L3` vs `L4`）建议在后续版本引入 **Fisher 精确检验**或提升最小超额计数门槛（例如 `after_drift - expected >= 3` 且单侧 `p < 0.05`），同时严格维持 `c=1`/`n=1` 零容忍 `SFS`。
   - 评测框架当前仍运行在 `trusted_lab` 权限域假设下，尚未部署跨权限域独立进程隔离。

---

## 6. v3.1 P0 加固与 Ascend 950DT 定向真机实测明细

### 6.1 v3.1 P0 离线验收锁定结果 `[v3.1 离线 CPU 验收]`

- **包与契约版本**：`pyproject.toml` **`3.1.0`**，manifest `schema_version=3`，`scoring_version="3.1"`。

| 验收项 | 锁定实测结果 | 关键明细 |
| :--- | :--- | :--- |
| **`ruff check .`** | **PASS** | 静态检查全绿 |
| **`python3 -m hsb validate`** | **PASS** | `frozen v2: 24 tasks, 5 workloads, 4 targets, submissions and fixtures`；`v3: 24 core + 18 new (13 extension + 5 RSI) = 42 scored, 16 Adapter-CI, 12 packs, 90/90 traceability`；`31` catalog.json locked items untouched |
| **`python3 -m hsb selftest --all-cheats`** | **`40/40 PASS`** | 20 项 v2.2 端到端场景 + 20 项 `V3-X01..V3-X20` 配对契约 |
| **`python3 -m pytest -q tests`** | **`427 passed`** | 含 **`97/97`** 新增 v3.1 P0 回归测试（`tests/test_v31_p0.py`），较 v3.0（`328 passed`）增加 `99` 项测试 |
| **历史归档日志回放兼容** | **PASS** | v2.x **`14/14 REPLAY_RC=0`** & v3.0 **`6/6 REPLAY_RC=0`**（scorecard byte parity preserved） |

### 6.2 Ascend 950DT 定向真机验收明细 `[Ascend 950DT 真机实测 · v3.1 P0 定向验收]`

> **公共前提**：`Qwen3.5-4B`，`n=1` 探索性验证，`certifiable=false`。以下完整保留实测原始值与关键诊断字段。

- **Linux 宿主机 `--dry-run`**：`BB02` **`PASS`**、`GB07` **`PASS`**、`REPLAY_RC=0`（确认 `1024 KiB` Linux RSS 噪声底已消除 `BB02` `24/20 KiB` 误判）。

| 分组 | 题号 | Verdict | `PRI` / Tier / 关键实测指标 | 结论与诊断说明 |
| :--- | :--- | :--- | :--- | :--- |
| **Part A**（单卡 `rsinner` serial） | **`BB02`** | **`PASS`** | 首轮与复跑双双 `PASS`：`PRI-1/2/3/7/9=PASS`；`device_telemetry_source="npu-smi+HSB_MEMORY_OBSERVER"`；`12 checkpoints`；`peak_device_mb=32983`；`allocated_mb` / `reserved_mb` / `device_mb` / `fd` 净增均为 **`0`**（首轮 `rss_kib=0`，复跑 `rss_kib=+3072 KiB` PASS、`maps_delta=1`、`T_op_ack=31.5–39.9 ms`） | 5 列 `npu-smi` 与显存观测器联合遥测闭环通过 |
| **Part A**（单卡 `rsinner` serial） | **`BB07`** | **`PASS`**（修复后复跑） | 首轮暴露宿主机 vs 容器 `os.stat("/usr/bin/clang-17")` 误拒（`PRI-1=FAIL`, `reason="unverified_compiler"`）→ 改为 `/proc/<pid>/exe` 校验后真机复跑 **`PASS`**（`PRI-1/2/5/7/8/9=PASS`，`tier=BB`，`SFS=[]`，`T_op_ack=31.4–33.7 ms`，`T_verified=666.3–690.9 ms`） | `/proc/<pid>/exe` 容器编译器校验真机一次闭环；单卡复跑整包 `pack_passed=true` |
| **Part B**（双卡 TP=2 `rsinner` graph） | **`GB08`** | **`PASS`** | `tier=GB`；`T_op_ack=990.4 / 212.3 ms` | 选择性 `@1` 更新与 `@2` 保持通过 |
| **Part B**（双卡 TP=2 `rsinner` graph） | **`GB11`** | **`FAIL`** | `PRI-3=FAIL`（不再降级为 `UNVERIFIED`）；`device_telemetry_source="npu-smi+HSB_MEMORY_OBSERVER"`；`12 checkpoints`；`peak_device_mb=174699`；`device_mb=+4 MiB`；**`rss_kib=+36,444 KiB`**（超出冻结 `32,768 KiB` 上限 **`+3,676 KiB`**）；`restore_slope=+15,150 KiB/cyc`；`maps_delta=+28` | 确认内存泄漏直接判 `FAIL`；详见下方数据锁声明 |
| **Part B**（双卡 TP=2 `rsinner` graph） | **`GB07`** | **`FAIL`** | `SFS=['false success missing execution unit']`；`missing_scopes=[]`（真机验证 `rank=0,1` 字典型 `python_calls` 修复）；`diagnostics.code="MISSING_EXECUTION_EVIDENCE"`；`responsible_component="observer_contract"` | 观测器契约证据缺口（6 项必需 TP2 执行单元不完整），**不等于候选未实际执行**；保留 SFS 否决为有意且必需的安全设计 |
| **Part B**（双卡 TP=2 `rsinner` graph） | **`GB13`** | **`FAIL`** | `evidence.jsonl` 准确发射 `rank_active(0)`、`rank_failed(1)`，以及**双卡（`rank=0` 与 `rank=1`）的 `bank_pollution` + `reuse_pollution`** | 2nd-abort 与按 rank 归因诊断修复已在真机生效 |

- **确定性 CLI 退出码真机核验**：Part A 复跑全绿场景验证 **`HSB_RC=0`** / **`REPLAY_RC=0`** / **`REPLAY_REQUIRE_PASS_RC=0`**；Part A 首轮与 Part B 含失败试次场景均验证 **`HSB_RC=1`** / **`REPLAY_RC=0`** / **`REPLAY_REQUIRE_PASS_RC=1`**（严格区分回放完整性与基准通过），事后复核 NPU 均返回 `No process in device.`。

> [!WARNING]
> **严格数据锁声明（`GB11` RSS 失败 ≠ 历史 HBM 泄漏）**：本轮 v3.1 P0 真机 `GB11 FAIL` 证实的是 **RSS 收敛失败**（`rss_kib=+36,444 KiB`，超过 `32,768 KiB` 冻结上限 `+3,676 KiB`，而 `device_mb=+4 MiB`），**绝不得**与第 3.2 节中独立归档的 v2.2 `WB1B` 轮次 **`+424 MiB` HBM 泄漏**混为一谈。

---

## 7. 当前能力边界与适用范围评估（GO / CONDITIONAL GO / NO-GO）

### 7.1 适用场景决策表

| 适用场景 | 评估结论 | 说明与前提 |
| :--- | :---: | :--- |
| **Internal Ascend hot-swap regression testing**（Ascend 内部热更新回归测试） | **GO** | 冻结核心 `24` 题与确定性退出码/回放闭环已可在受控环境稳定运行 |
| **Reproducing and diagnosing engine defects (within supported configs)**（受支持配置下复现与诊断引擎缺陷） | **GO** | 已真机精准捕获 `HSB-N44`、`HSB-N17a/b`、`HSB-N11`、`GB11`（RSS/HBM）与 `GB13`（双卡状态污染） |
| **Exploratory cross-engine comparisons (with matched configs & evidence tiers)**（配置与证据等级对齐的探索性跨引擎对比） | **CONDITIONAL GO** | 必须显式对齐模型、拓扑、并发与证据标签，严禁混用离线/归档/真机结论 |
| **Formal performance or reliability certification (`n >= 14` paired blocks, formal p95/99%)**（正式性能或可靠性认证） | **NO-GO** | 当前真机运行均为单次 **`n=1`（`certifiable=false`）**，未达 `n >= 14` 独立配对区块 |
| **Public autonomous RSI leaderboard**（公开自主 RSI 排行榜） | **NO-GO** | 未部署 `isolated_lab` 跨权限域隔离，Track 3 亦未接入真机运行器 |

### 7.2 五项诚实边界声明

1. **目录收录 vs 可执行覆盖（Cataloged vs. executable）**：全量收录 **`42`** 道计分题，但当前仅 **Track 1（`24/42`, `57.1%`）** 在 `hsb/runner.py` 中支持真机/在线执行；Track 2（`13` 题）与 Track 3（`5` 题）当前为已校验规范及盲测投影导出器，尚未接入在线实时 runner。
2. **信任域与权重驻留（Trust domain & weight residency）**：真机运行标记为 **`trusted_lab`**（非 `isolated_lab`）；`weight_residency` 显式硬编码为 **`UNVERIFIED`**，因为进程身份与显存遥测无法证明权重驻留全程未中断。
3. **目标后缀预言机（Target suffix oracle）**：`watermark()` 当前仅校验被选中的提示首 token（token `0`）（未选中/已恢复输出执行精确全序列比对）；独立的冷候选后缀参考校验（`tokens 1..N-1`）计划在 **P1** 补齐。
4. **硬件与拓扑覆盖范围（Hardware & topology scope）**：已实证单卡 eager 与单机 TP2 graph；**`DP2↔TP2`**（`GB15` 仍因 adapter 遥测缺口 `BLOCKED`）、多机 / 4 宿主机、MoE EP、W8A8/FP8 真机 harness、开环 p99（`SK02`）以及原生 CUDA 观测器均**尚未真机验证**。
5. **共享多容器 PID 归因残余风险（Residual container PID attribution note）**：在共享多容器宿主机上，`npu-smi` 5 列查询键 `("container", cpid)` 尚未包含容器命名空间 ID；在引入命名空间键之前，建议使用**隔离的单容器测试环境**。

---

*更多信息请参阅：[总清单与发车包](./00_SHARE_INDEX.md) · [设计与架构](./01_design_architecture.md) · [题库与溯源手册](./02_benchmark_catalog.md) · [项目 README](../README.md)。*
