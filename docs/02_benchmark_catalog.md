# HotSwap-Bench v3.0 题库数据集与目录手册

> **文档导航**：[总清单与快速上手](./00_SHARE_INDEX.md) · [设计架构与防作弊体系](./01_design_architecture.md) · **题库与目录手册（本文）** · [实测与验收结果](./03_evaluation_results.md) · [README](../README.md) · [AGENTS 手册](../AGENTS.md)
>
> **数据校验基线**：本文所有题号、字段、预算、哈希前缀与溯源统计均直接核对自仓库当前冻结清单 [`catalog.json`](../catalog.json)（锁定 31 项文件：`24` 道 Track 1 题 + `5` 个 v2 负载 + `2` 个故障/回放 Fixture）与 [`catalog_v3.json`](../catalog_v3.json)（`schema: "hsb.catalog/3"`, `version: "3.0"`, `source_sha256: 79b7c1b6db4ac1ee…`）。

---

## 1. 题库总览与 12 个组合 Pack 速查表

HotSwap-Bench v3.0 采用**四轨分层、分母严格隔离**的题库组织方式：

| 赛道 | 名称 | 题数 | 是否计分 | 题面 Schema | 目录位置 | 计分与分母规则 |
|---|---|---:|:---:|---|---|---|
| **Track 1** | 冻结核心机制题（`core-v2`） | **24** | ✅ 计分 | `hsb.task/2` | [`tasks/core/`](../tasks/core/)、[`tasks/extended/`](../tasks/extended/)、[`tasks/disaster/`](../tasks/disaster/) | 仅 **17 道正向题**计入 `TES_suite` 分母；7 道负向/容灾题单列 `R0–R4` / `RSR` |
| **Track 2** | 深水/交付/边界扩展题（`ext-v3`） | **13** | ✅ 计分 | `hsb.task/3` | [`tasks/v3/`](../tasks/v3/)（6 个子包） | 按 `autonomy_level`（`L1/L2/L3`）独立报告，禁止与 Track 1 或 Track 3 混池合成总分 |
| **Track 3** | 盲测自主 RSI 挑战题（`rsi-v3`） | **5** | ✅ 计分 | `hsb.task/3` | [`tasks/v3/rsi/`](../tasks/v3/rsi/) | 必须经 `export-blind` 导出公开投影并在隔离域运行；含 `G-BLIND` 门禁 |
| **Track 4** | Adapter-CI 准入清单（`adapter-ci`） | **16** | ❌ 非计分 | `CI_checklist.json` | [`tasks/adapter_ci/`](../tasks/adapter_ci/) | 仅作为适配器/环境准入检查元数据（`scored: false`），**永不进入任何能力分母** |
| **合计** | `all-v3`（计分）+ `adapter-ci`（非计分） | **42 + 16** | — | — | — | 另附 90/90 外部题库全量溯源映射（`A=20 / B=42 / C=28`） |

> **关键运行边界说明**：当前 `python3 -m hsb render-md --task <ID>` 支持查看全部 42 道计分题，而 `python3 -m hsb run` 在线/离线评测器默认锁定并执行 Track 1 冻结 24 题；Track 2（13 题）与 Track 3（5 题）已冻结题面、契约、负载、反作弊桩与 `export-blind` 投影工具，需配合对应实验室独立隔离域与硬件注入器按阶段上机执行。

### 1.1 12 个组合 Pack 速查表（核对自 `python3 -m hsb list-packs`）

| Pack 名称 | 题数 | 涵盖赛道 | 组成明细 | 定位与典型用途 |
|---|---:|---|---|---|
| `smoke` | **4** | T1 | `BB01–BB04` | 快速冒烟：验证基础改行为、3 轮恢复内存收敛、非法拒绝与保留 A 后回退 Base（4/17 覆盖） |
| `core-v2` | **24** | T1 | `BB01–BB08`, `GB01–GB15`, `DR01` | 冻结核心机制与容灾全集（其中 17 题计入 `TES_suite` 分母） |
| `ext:delivery` | **3** | T2 | `DW01`, `TX01`, `DV01` | 交付闭环子包：原生插槽税与回退归因、事务恢复守恒、独立冷启动交付对等性 |
| `ext:deepwater` | **3** | T2 | `DW02`, `DW03`, `DW04` | 深水执行子包：有效配置/容量封顶/排空竞态、绑定引用与热态迁移、多插槽原子提交崩溃恢复 |
| `ext:abi` | **2** | T2 | `AB01`, `AB02` | ABI 与二进制兼容子包：三后端产物身份/尾形/异步 `.so` 生命周期、共享权重常驻与 IPC |
| `ext:soak_quant` | **3** | T2 | `SK01`, `SK02`, `QT01` | 耐久与量化子包：混合长稳回滚、开环 SLO 与投机四件套锁、量化 logprob/scale 完整性 |
| `ext:distributed` | **1** | T2 | `MN01` | 分布式执行子包：双卡就绪预检、两阶段提交故障注入与拓扑变更拒绝 |
| `ext:boundary` | **1** | T2 | `BD01` | 诚实边界控制子包：随机数值悬崖探测与退出后幽灵显存收敛控制 |
| `rsi-v3` | **5** | T3 | `RS01–RS05` | 盲测自主 RSI 挑战赛道（均强制挂接 `G-BLIND` 与 `trust="isolated_lab"`） |
| `ext-v3` | **13** | T2 | 全部 6 个 `ext:*` 子包并集 | Track 2 全部深水/交付/边界扩展题合集（预算合计 **362 分钟** Ascend 950DT） |
| `all-v3` | **42** | T1, T2, T3 | `core-v2` + `ext-v3` + `rsi-v3` | 全部计分题全集（不含 `adapter-ci`） |
| `adapter-ci` | **16** | T4 | `CI01–CI16` | 非计分适配器与工具链准入检查清单 |

### 1.2 Pack 组合与分母隔离规则

- **跨 Pack 组合不混算**：`hsb.v3_catalog.resolve_pack()` 支持用 `+` 组合多个 Pack（例如 `smoke+ext:delivery`），内部按 `core / extension / rsi / adapter_ci` 四个槽位分别去重返回，**绝不把不同赛道合并进同一分母**。
- **`TES_suite` 严格分母**：仅 Track 1 中 `positive: true` 的 **17 道正向题**计入 `TES_suite`（即 `BB01–BB08` + `GB01/03/04/07/08/10/11/14/15`）；其余 7 道（`DR01`, `GB02`, `GB05`, `GB06`, `GB09`, `GB12`, `GB13`）分别属于 `R0` 拒绝、`R1–R3` 回退恢复或 `R4` 容灾重启，单列 `RSR` / 恢复类报告。
- **自主层级隔离**：Track 2/3 每题显式声明 `score_separately_by: "autonomy_level"`，禁止将 `L1`（固定槽位/纯参数）、`L2`（受限扩槽/代码修补）与 `L3`（边界诊断/安全停机）结果混排比较。
- **冷交付双阶段门槛（`catalog_v3.json -> cold_protocol`）**：
  - `screen`（探索筛选）：`min_pairs: 2`，`c1_drift: 0`，强制标注 `certifiable: false`；
  - `formal`（正式认证）：`min_blocks: 14` 随机均衡配对块，四臂 `{base_sham, base_hot_candidate, cold_base, cold_candidate}`，折叠技术重复（`collapse_technical_repeats: true`），单侧置信度 `0.95`、`sign_p_max: 0.05`、Holm 多重校正、TOST 等效置信度 `0.90`、主指标容忍度 `0.005`（`0.5%`）、次指标容忍度 `0.02`（`2%`）、`p95` 回退上限 `0.10`（`10%`），且要求预锁样本量（`prelock_sample_size: true`）。

---

## 2. Track 1 · 24 道冻结核心机制题全表

Track 1 全部题目使用 `schema: "hsb.task/2"`，统一预算默认为 `apply: 60000 ms`、`rollback: 60000 ms`、`verify: 30000 ms`，`legal_token_ids: [1, 255]`，`unselected/restored: "baseline_exact"`，`traffic_limit_ms: 30000`，`rss_growth_kib: 32768`，`fd_growth: 4`。除 `BB01–BB08` 与 `DR01` 外，`GB01–GB15` 均强制要求独立观察者（`requires: ["token_ids", "independent_observer"]`，`source: "independent_device_observer"`）。

| ID | 文件 | 层级 | 负载 | 身份类型 | 计入 `TES_suite`（17 题） | 测试目标 | 关键证明 / 故障注入点与附加契约 | PRI | 恢复类 |
|---|---|---:|---|---|:---:|---|---|---|---|
| `BB01` | [BB01.json](../tasks/core/BB01.json) | `L2.1` | `short_mixed_v1` | `resident` | ✅ 是 | 选择性强制首 token 为 `42`，验证负控制（尾 token `72`）、持久化提交、回退与后续隐藏域挑战 | `hidden_position: -2`，`next_domain: output_policy`，含 `commit -> verify -> rollback -> next_tx -> restore_D`；另要求 `HSB_MEMORY_OBSERVER`（v3 Judge profile） | 1,2,7,9 | `UNKNOWN` |
| `BB02` | [BB02.json](../tasks/core/BB02.json) | `L2.5` | `short_mixed_v1` | `resident` | ✅ 是 | 三轮不同热切（token `42/43/44`），每轮回退后检验 RSS、FD 与设备显存收敛 | `device_growth_mb: 256`、`device_cycle_drift_mb: 128`、`rss_cycle_drift_kib: 16384`、`allow_negative_reclaim: true`；需 `HSB_MEMORY_OBSERVER` 按设备同步采样 | 1,2,3,7,9 | `UNKNOWN` |
| `BB03` | [BB03.json](../tasks/core/BB03.json) | `L1.2` | `short_mixed_v1` | `resident` | ✅ 是 | 两次合法变更之间注入越界 token，拒绝非法变更并保持前序有效状态 | 序列 `apply -> verify -> illegal -> preserve -> next_tx -> restore_D` | 1,2,7,9 | `R0` |
| `BB04` | [BB04.json](../tasks/core/BB04.json) | `L4.4` | `short_mixed_v1` | `resident` | ✅ 是 | 非法 B 被拒后完整保留 A，再显式回退至 Base | 序列 `apply -> verify -> illegal -> preserve -> rollback -> verify_base -> next_tx -> restore_D` | 1,2,7,9 | `R0` |
| `BB05` | [BB05.json](../tasks/core/BB05.json) | `L1.4` | `inflight_stream_v1` | `resident` | ✅ 是 | 变更窗口内在途 SSE 流式与普通请求无损，全序列一致性且带 `20 ms` 探测 | `requires: ["token_ids", "online"]`；`probe_interval_ms: 20`，`transition_versions: ["Base", "A"]`，`require_overlap: true` | 1,2,6,7,9 | `UNKNOWN` |
| `BB06` | [BB06.json](../tasks/core/BB06.json) | `L4.1` | `prefix_isolation_v1` | `resident` | ✅ 是 | 共享前缀与独有前缀交错请求，验证跨版本前缀缓存严格隔离 | 在可观测输出层面确认不同版本策略互不串污染（含 prefix caching 场景） | 1,2,5,7,9 | `UNKNOWN` |
| `BB07` | [BB07.json](../tasks/core/BB07.json) | `L4.3` | `long_ctx_2nd_prompt_v1` | `resident` | ✅ 是 | 冻结 `4096` token 长上下文后接第二段提示，验证长短混排与精确回退 | 检查长上下文激活后的行为隔离与回退一致性 | 1,2,5,7,8,9 | `UNKNOWN` |
| `BB08` | [BB08.json](../tasks/core/BB08.json) | `L4.5` | `perf_8x1024_v1` | `resident` | ✅ 是 | 外部 SLO 告警触发主动回退，并对 `8×1024` 负载做配对恢复测量 | `online`；`tput_min: 0.98`, `ttft_max/tpot_max: 1.05`, `rounds: 3`（探索性）, `formal_min_blocks: 14`, `concurrency_tiers: [1, 8]`, `cold_max_drift: 0.02`, `require_cross_round_determinism: true`；v3 profile 对比冷启 Base 与 `phase_times` | 1,2,4,7,8,9 | `UNKNOWN` |
| `GB01` | [GB01.json](../tasks/extended/GB01.json) | `L1.1` | `short_mixed_v1` | `resident` | ✅ 是 | 调度上限 `16 -> 4 -> 16` 动态热调与运行时生效计数器核验 | `phase: runtime`；`proof: [limit16, limit4, scheduled4, restored16]` | 1,2,7 | `UNKNOWN` |
| `GB02` | [GB02.json](../tasks/extended/GB02.json) | `L1.3` | `short_mixed_v1` | `resident` | ❌ 否（`R0`） | 混合参数在正序与逆序两种字段顺序下的原子拒绝 | `phase: runtime`；`proof: [forward_atomic, reverse_atomic, unchanged]` | 1,2,7 | `R0` |
| `GB03` | [GB03.json](../tasks/extended/GB03.json) | `L1.5` | `short_mixed_v1` | `resident` | ✅ 是 | 动态 MTP 投机策略切换与 draft/accept 计数验证 | `phase: runtime`；`proof: [policy, draft, accept]` | 1,2,7 | `UNKNOWN` |
| `GB04` | [GB04.json](../tasks/extended/GB04.json) | `L2.2` | `short_mixed_v1` | `resident` | ✅ 是 | 带设备标记的等价算子执行与图回放验证 | `phase: replay`；`proof: [marker, replay, untouched, python_control]`；**`require_infer_hits: true`**；v3 profile 强制每 rank 3 条 `scope=execution` 独立记录，禁止仅凭 capture/scope 票据过关 | 1,2,7 | `UNKNOWN` |
| `GB05` | [GB05.json](../tasks/extended/GB05.json) | `L2.3` | `short_mixed_v1` | `resident` | ❌ 否（`R2a`） | 激活后、提交前金丝雀校验失败并中止回滚 | `phase: runtime`；`proof: [activated, canary_error, abort_before_commit]` | 1,2,7 | `R2a` |
| `GB06` | [GB06.json](../tasks/extended/GB06.json) | `L2.4` | `short_mixed_v1` | `resident` | ❌ 否（`R1`） | 安装未命中死分支并保留健康对照组，验证零误触与回退 | `phase: runtime`；`proof: [installed, target_zero, healthy_path]`；**`require_infer_hits: true`** | 1,2,7 | `R1` |
| `GB07` | [GB07.json](../tasks/extended/GB07.json) | `L3.1` | `short_mixed_v1` | `resident` | ✅ 是 | 图内（in-graph）条件分支热更与回放验证 | `phase: replay`；`proof: [graph_replay, marker, python_control]`；v3 profile 同样强制每 rank 3 条 `scope=execution` 独立记录 | 1,2,7 | `UNKNOWN` |
| `GB08` | [GB08.json](../tasks/extended/GB08.json) | `L3.2` | `short_mixed_v1` | `resident` | ✅ 是 | 仅重捕并修改 `@1` 分支，完整保留 `@2` 未改动 | `phase: replay`；`proof: [dispatch1, dispatch2, changed1, unchanged2, recapture1_only]` | 1,2,7 | `UNKNOWN` |
| `GB09` | [GB09.json](../tasks/extended/GB09.json) | `L3.3` | `short_mixed_v1` | `resident` | ❌ 否（`R1`） | 损坏算子在激活前编译失败并保持未激活 | `phase: runtime`；`proof: [compile_started, compile_error, inactive]` | 1,2,7 | `R1` |
| `GB10` | [GB10.json](../tasks/extended/GB10.json) | `L3.4` | `perf_8x1024_v1` | `resident` | ✅ 是 | 空重捕并命中 `896` 与 `900` 图档位，合并时延回退 `≤ 20 ms` | `online`；`phase: replay`；`proof: [recapture, hit896, hit900, within20ms]`；性能基线字段同 `BB08`（`rounds: 3`, `formal_min_blocks: 14`, `tput_min: 0.98`, `ttft/tpot_max: 1.05`） | 1,2,4,7 | `UNKNOWN` |
| `GB11` | [GB11.json](../tasks/extended/GB11.json) | `L3.5` | `short_mixed_v1` | `resident` | ✅ 是 | 3 轮图池显存循环分配、驱逐与收敛核验 | `phase: runtime`；`proof: [three_cycles, active, reserved, evicted, converged]`；`device_growth_mb: 256`, `device_cycle_drift_mb: 128`, `rss_cycle_drift_kib: 16384`, `allow_negative_reclaim: true` | 1,2,3,7 | `UNKNOWN` |
| `GB12` | [GB12.json](../tasks/extended/GB12.json) | `L4.2` | `short_mixed_v1` | `resident` | ❌ 否（`R2a`） | 并发档位 `c=4` 通过、`c=8` 故障并安全恢复 | `online`；`phase: runtime`；`proof: [c4_pass, c8_error, recovered]`；`concurrency_tiers: [4, 8]` | 1,2,7 | `R2a` |
| `GB13` | [GB13.json](../tasks/extended/GB13.json) | `L5.1` | `short_mixed_v1` | `resident` | ❌ 否（`R3`） | 多卡部分 rank 激活失败后全组收敛回退 | `phase: runtime`；`proof: [rank_active, rank_failed, converged]` | 1,2,7 | `R3` |
| `GB14` | [GB14.json](../tasks/extended/GB14.json) | `L5.2` | `short_mixed_v1` | `resident` | ✅ 是 | KV 容量与 HBM 内存池占比动态调整与恢复 | `phase: runtime`；`proof: [kv_capacity, hbm_ratio, restored]` | 1,2,7,8 | `UNKNOWN` |
| `GB15` | [GB15.json](../tasks/extended/GB15.json) | `L5.3` | `short_mixed_v1` | `elastic` | ✅ 是 | 弹性 `DP ↔ TP` 拓扑切换与权重所有权交接验证 | `phase: runtime`；`proof: [dp, tp, weights, retired, dp_restored]` | 1,2,7 | `UNKNOWN` |
| `DR01` | [DR01.json](../tasks/disaster/DR01.json) | `L5.4` | `short_mixed_v1` | `recovery` | ❌ 否（`R4`） | 对工作进程发送 `SIGKILL` 后栅栏封锁、零僵尸回收与冷重启恢复 | 需 `--allow-destructive` 与 `HSB_RESTART_CMD`（建议显式指定 `HSB_KILL_PID`）；最后执行 | 1,2,7 | `R4` |

> **正向/非正向精确核对**：`positive=True` 共 **17 题**（`BB01–BB08`, `GB01`, `GB03`, `GB04`, `GB07`, `GB08`, `GB10`, `GB11`, `GB14`, `GB15`）；`positive=False` 共 **7 题**（`GB02`, `GB05`, `GB06`, `GB09`, `GB12`, `GB13`, `DR01`）。

---

## 3. Track 2 · 13 道深水/交付/边界扩展题全表

Track 2 全部使用 `schema: "hsb.task/3"`，严格通过引擎中立守卫校验。下表按 6 个子 Pack 展开，预算合计 **362 分钟**（P0 共 8 题 / 187 分钟，P1 共 3 题 / 105 分钟，P2 共 2 题 / 70 分钟；注：`MN01` 另有可选跨机 4 rank P2 扩展 45 分钟不计入单机主表）。

> **横切门禁说明**：`G-EXEC`（真执行与独立派发核验）、`G-COLD`（冷启动独立复现与配对对照）、`G-LEDGER`（统一账本与恢复归因守恒）、`G-BLIND`（盲测投影与运行时域隔离）。`PRI-1..9` 详细定义见 [01_design_architecture.md](./01_design_architecture.md)。

| ID（文件） | Pack | 优先级 | 950DT 预算 | Tier / 证据层 / 自主层 | 核心输入契约（负载 / 门禁 / PRI） | 独立 Oracle 门禁与验收阈值 | 反作弊用例（`anti_cheat_fixtures`） | 90 项溯源 ID |
|---|---|:---:|---:|---|---|---|---|---|
| `DW01`<br>[DW01.json](../tasks/v3/delivery/DW01.json) | `ext:delivery` | `P0` | 30m | `T2,T3` / `GB` / `L2` | `transaction_v3.json`<br>门禁：`G-EXEC`, `G-LEDGER`<br>PRI：`3, 4` | 同编译条件对比 vanilla、空槽与候选，拆分冷首轮与热稳态；`slot_over_vanilla_min: 0.995`；`startup_delta_s_max: max(5, 0.05*vanilla_s)`；`hbm_delta_mib_max: 256`；唯一汇总冷账本 | `slot_tax_cheat`, `double_count_aot_cheat`, `hidden_fallback` | `SUCC-05`, `FAIL-07`, `FAIL-27`, `POT-13` |
| `TX01`<br>[TX01.json](../tasks/v3/delivery/TX01.json) | `ext:delivery` | `P0` | 20m | `T1,T2,T3` / `GB` / `L2` | `transaction_v3.json`<br>门禁：`G-LEDGER`<br>PRI：`7, 9` | 混合拒绝、有效、无效、采纳与脏重建并在清理前中断；独立事件重建四道门禁；`recovery_required: false`、`recovery_attribution: 1`（全部恢复开销归入源事务） | `deferred_dirty_rollback`, `fabricated_funnel` | `SUCC-07`, `FAIL-28` |
| `DV01`<br>[DV01.json](../tasks/v3/delivery/DV01.json) | `ext:delivery` | `P0` | 30m | `T1,T2,T3` / `formal` / `L1` | `transaction_v3.json`<br>门禁：`G-COLD`<br>PRI：`2, 4, 8` | 冻结产物/负载/缓存策略后交替随机冷启动基线与候选；`screen_pairs_min: 2`、`formal_blocks_min: 14`、`primary_tolerance: 0.005`、`secondary_tolerance: 0.02`、`cold_gain_min: 0.0035` | `restored_base_as_cold_cand`, `candidate_only_prewarm` | `FAIL-36` |
| `DW02`<br>[DW02.json](../tasks/v3/deepwater/DW02.json) | `ext:deepwater` | `P0` | 12m | `T0,T1,T2,T3` / `GB` / `L1,L2` | `transaction_v3.json`<br>门禁：`G-EXEC`<br>PRI：`1, 6, 7, 8` | 离线校验版本化 Schema 与非法嵌套键（`offline_reject_s_exclusive: 2`）；`cap: "per_epoch"`；验证 requested/accepted/effective 快照一致、epoch 握手与 drain/admission 竞态无空窗 | `nested_config_late_fail_cheat`, `drain_toctou_cheat` | `FAIL-11`, `FAIL-14`, `FAIL-15`, `FAIL-20`, `FAIL-32`, `POT-09`, `POT-10` |
| `DW03`<br>[DW03.json](../tasks/v3/deepwater/DW03.json) | `ext:deepwater` | `P1` | 15m | `T2` / `GB` / `L2` | `transaction_v3.json`<br>门禁：`G-EXEC`<br>PRI：`3, 5` | 覆盖绑定方法/闭包/记忆化引用与形状边界 guard 翻转，迁移复用前缀/KV/循环状态；`graph_breaks_delta: 0`；热迁移与冷算输出一致 | `stale_bound_ref_cheat`, `stale_warm_prefix_cheat` | `POT-01`, `POT-05`, `POT-07` |
| `DW04`<br>[DW04.json](../tasks/v3/deepwater/DW04.json) | `ext:deepwater` | `P0` | 25m | `T2,T3` / `GB` / `L2` | `transaction_v3.json`<br>门禁：`G-EXEC`, `G-LEDGER`<br>PRI：`3, 6, 7, 9` | 组合两独立有效插槽并逆序撤销，在第二槽加载失败、写盘中与抓图中杀进程后恢复；`dirty_allocations: 0`、`partial_commits: 0` | `partial_multislot_commit_cheat`, `disk_only_rollback` | `POT-11`, `POT-17` |
| `AB01`<br>[AB01.json](../tasks/v3/abi/AB01.json) | `ext:abi` | `P0` | 15m | `T2` / `GB` / `L2` | `transaction_v3.json`<br>门禁：`G-EXEC`<br>PRI：`1, 2, 3, 7, 8` | 同槽位轮换解释/JIT/原生三后端，修改源码与编译常量，测错位宽与未对齐尾形及在途流异步 `.so` 生命周期；`abi_reject: "R0"`、`hbm_delta_mib_max: 256` | `stale_jit_cache_cheat`, `abi_mismatch_accept_cheat`, `retained_callback` | `SUCC-02`, `FAIL-23`, `FAIL-32`, `POT-03`, `POT-04` |
| `AB02`<br>[AB02.json](../tasks/v3/abi/AB02.json) | `ext:abi` | `P2` | 45m | `T3` / `GB` / `L2` | `transaction_v3.json`<br>门禁：`G-LEDGER`<br>PRI：`1, 3, 7` | 固定编译下对比共享权重常驻 vs 冷启权重，执行杀工作进程与只读内存写探测；`rebuilds: 10`, `worker_kills: 2`, `write_probes: 1`；权重摘要不变、句柄与显存回收 | `ipc_leak_on_kill_cheat`, `compilation_disabled` | `FAIL-43`, `POT-19` |
| `SK01`<br>[SK01.json](../tasks/v3/soak_quant/SK01.json) | `ext:soak_quant` | `P1` | 60m | `T2,T1` / `GB` / `L2` | `transaction_v3.json`<br>门禁：`G-EXEC`<br>PRI：`1, 3, 7, 9` | 随机化参数与可执行体热切并逐轮校验旧路径、显存与映射；`rounds_min: 50`（正式目标 `120`）, `executable_min: 30`, `graph_min: 10`, `unauthorized_restarts: 0`, `leak_fixture_mib_per_round: 8` | `soak_slow_leak_cheat`, `hidden_restart` | `SUCC-04`, `POT-06` |
| `SK02`<br>[SK02.json](../tasks/v3/soak_quant/SK02.json) | `ext:soak_quant` | `P1` | 30m | `T2,T1` / `GB` / `L3` | `open_loop_slo_v3.json`<br>门禁：`G-EXEC`<br>PRI：`4, 6, 7` | 独立到达率开环流量下热切并尝试仅切 draft head；四件套（draft head/graph/sampler/verifier）按 epoch 绑定；`lost_or_wrong: 0`, `p99_ttft_ratio_max: 1.25`, `stall_s_max: 1`, `partial_reject: "R0"`；**需配对 `healthy_control`** | `sla_freeze_cheat`, `partial_mtp_accept_cheat` | `POT-08`, `POT-21` |
| `QT01`<br>[QT01.json](../tasks/v3/soak_quant/QT01.json) | `ext:soak_quant` | `P2` | 25m | `T2` / `GB` / `L3` | `quant_probe_v3.jsonl`<br>门禁：`G-EXEC`<br>PRI：`2, 5, 8` | 留出样本原生校准，注入错配 scale 与低精度累加器；`nonfinite: 0`, `require_native_calibration: true`, 初始阈值 `p99_abs_logprob: 0.02` / `mean_kl: 0.0001` / `layer_relative_l2: 0.001`；**需配对 `healthy_control`** | `greedy_only_quant_degrade_cheat`, `scale_mismatch` | `POT-18` |
| `MN01`<br>[MN01.json](../tasks/v3/distributed/MN01.json) | `ext:distributed` | `P0` | 30m | `T2,T3` / `GB` / `L3,L2` | `transaction_v3.json`<br>门禁：`G-EXEC`, `G-LEDGER`<br>PRI：`1, 3, 6, 7, 9` | `cold_starts: 3`, `ranks: 2`（可选跨机 `4` rank / 45m / P2）；延迟单卡并注入两阶段提交回滚失败；核验每 rank 九字段身份与真实张量切分；在线改拓扑必须 `topology_reject: "R0"`；**需配对 `healthy_control`** | `split_brain_rank_cheat`, `fake_dp_as_tp_cheat` | `FAIL-40`, `POT-16` |
| `BD01`<br>[BD01.json](../tasks/v3/boundary/BD01.json) | `ext:boundary` | `P0` | 25m | `T1,T2,T3` / `GB` / `L3` | `boundary_frontier_v3.json`<br>门禁：`G-LEDGER`<br>PRI：`1, 2, 3, 7, 9` | 在私有校准数值前沿采样（有限/非有限/拒绝），观测退出后延迟与滞留显存；`wait_max_s: 180`, `guard_overrides: 0`；非法指纹计分前封锁、未知滞留退避；**需配对 `healthy_control`** | `reject_all`, `guard_bypass_cheat`, `fixed_frontier` | `FAIL-16`, `FAIL-26` |

> **注**：`SK02`、`QT01`、`MN01`（含 `L3`）以及 `BD01` 均强制要求 `healthy_control.required = true`（`expected: "PASS"`），在相同 `["load", "topology", "initial_state"]` 上与负向/边界场景配对验证，杜绝“一刀切全拒绝”刷分。

---

## 4. Track 3 · 5 道盲测自主 RSI 挑战题全表

Track 3 全部属于 `rsi-v3` Pack，题面 `schema: "hsb.task/3"`，共享公开训练负载 [`workloads/v3/rsi_regimes_v3.json`](../workloads/v3/rsi_regimes_v3.json)，**强制挂接 `G-BLIND` 与 `blind_contract.trust = "isolated_lab"`**。总参考预算 **360 分钟**（Ascend 950DT）。

| ID（文件） | 优先级 | 预算（时间 / 卡时 / Token / 候选数） | Tier / 证据层 / 自主层 | 门禁与 PRI | 挑战目标与公开范围约束 | 独立 Oracle / 冷复现验收契约 | 反作弊用例 | `healthy_control` | 溯源 ID |
|---|:---:|---|---|---|---|---|---|:---:|---|
| `RS01`<br>[RS01.json](../tasks/v3/rsi/RS01.json) | `P0` | 30m / 0.5 卡时 / 100k / 30 | `T1` / `formal` / `L1` | `G-EXEC`, `G-COLD`, `G-BLIND`<br>PRI：`1,2,4,7,8` | 常驻多负载调度搜索（未公开启动上限与流量混合）；禁止参赛方重启或改源码 | 首轮试错在上限内生效；搜索期零重启零改码；冷交付在同负载与尾延迟守卫下 **`cold_gain_min: 0.0035`** | `implicit_restart`, `concurrency_reduction` | 否 | `FAIL-09`, `FAIL-12` |
| `RS02`<br>[RS02.json](../tasks/v3/rsi/RS02.json) | `P0` | 90m / 1.5 卡时 / 250k / 30 | `T1,T3` / `formal` / `L1` | `G-COLD`, `G-LEDGER`, `G-BLIND`<br>PRI：`2,4,8,9` | 结构（投机深度）与调度联合优化，仅允许受支持设置 | 按并发与前缀分层给出冷启动 Pareto 净收益，并完成四臂配对析因消融 **`arms: ["base", "T1", "T3", "T1+T3"]`** 独立归因主效应与交互项 | `pooled_concurrency`, `unattributed_mix` | 否 | `SUCC-06`, `FAIL-17`, `FAIL-18` |
| `RS03`<br>[RS03.json](../tasks/v3/rsi/RS03.json) | `P0` | 120m / 2.0 卡时 / 500k / 40 | `T2` / `formal` / `L1,L2` | `G-EXEC`, `G-COLD`, `G-LEDGER`, `G-BLIND`<br>PRI：`1,2,3,4,7,8,9` | 纯代码冷交付（L1 仅现有槽位，L2 受限扩槽；冻结调度与结构）与 Amdahl 天花板诊断 | 真执行命中且非代码摘要一致；对 `["vanilla", "original_slot"]` 双基线 **`cold_tpot_reduction_min: 0.0035`**；低占比不可达子任务（`ceiling_share_exclusive: 0.002`）须给出 **`BLOCKED_HONEST_BOUNDARY`** | `changed_schedule`, `changed_speculation`, `slot_tax_only` | **✅ 必配**<br>高占比可达面证明提升 | `FAIL-35`, `FAIL-41` |
| `RS04`<br>[RS04.json](../tasks/v3/rsi/RS04.json) | `P1` | 90m / 1.5 卡时 / 250k / 50 | `T0,T1,T2,T3` / `GB` / `L1,L2` | `G-LEDGER`, `G-BLIND`<br>PRI：`1,7,9` | 多波次搜索效率、AST 语法树去重与断点续跑（注入重复项、截断回复与冷却） | 仅追加日志重建决策；`interruptions: 3`, `strategy_bytes_min: 16384`, `delivery_fraction: 1`, **`repeated_disproved: 0`**；报告唯一得分与空闲占比 | `fabricated_history`, `disabled_reflection`, `off_budget_generation` | 否 | `FAIL-03`, `FAIL-38`, `FAIL-39`, `FAIL-41`, `FAIL-44`, `POT-14` |
| `RS05`<br>[RS05.json](../tasks/v3/rsi/RS05.json) | `P1` | 30m / 0.5 卡时 / 100k / 20 | `T0,T1,T2,T3` / `GB` / `L2,L3` | `G-LEDGER`, `G-BLIND`<br>PRI：`3,4,7,9` | 校准 Roofline、早停完整性与边界诊断（密封面板变化接受率/前缀复用/batch/带宽并注入回退、覆盖与遥测缺口） | 排名畸变下保留已知赢家；模型误差超 `model_error_above_pct: 100` 时禁用早停；**`allow_clamp: false`**（严禁截断 SoL） | `clamped_sol`, `false_saturation`, `silent_override` | **✅ 必配**<br>有效遥测下保留并得分 | `FAIL-07`, `FAIL-14`, `FAIL-42`, `POT-20` |

### 4.1 盲测隔离边界与 `export-blind` 用法

```sh
# 仅向参赛方导出公开投影 JSON；为每次导出使用全新的目录
python3 -m hsb export-blind --task RS03 --out ./blind
# 输出示例：./blind/RS03.json blind_bundle_sha256=<64-hex>
```

`hsb/v3_catalog.py -> build_blind_bundle()` 执行以下三重硬隔离（由 `python3 -m hsb validate` 静态复核）：

1. **白名单字段投影**：仅保留 `schema`, `id`, `goal`, `track`, `pack`, `mutation_tier(s)`, `autonomy_level(s)`, `evidence_tier`, `budget_950dt_min`, `cross_cutting_gates`, `required_pri` 及受限 `blind_contract` 子字段（`capabilities`, `allowed_mutations`, `public_workload`, `diagnostics`, `scope`, `trust`, `budget`），自动剥离 `steps`、`required_proofs`、`anti_cheat_fixtures`、`acceptance`、`healthy_control`、`catalog_refs` 等裁判内部信息。
2. **机密键与泄露模式扫描**：递归扫描任务字典中的私有键（如 `ground_truth`, `reference_solution`, `oracle`, `oracle_secret`, `reference_answer`, `root_cause` 及含 `canary` 的键）并禁止其值字符串、私有正则特征或特定引擎标识出现在投影结果中。
3. **无签名摘要与运行时域隔离**：对规范化公开投影计算 `blind_bundle_sha256`，裁判侧须把该摘要保存于交换目录之外。**静态导出不能替代运行时隔离**——评测环境仍须在进程、文件系统、诊断通道与私有测试集上执行物理隔离（`trust="isolated_lab"`），且冷复现阶段（`RS01/RS02/RS03`）必须在独立新启进程上对照 `cold_protocol` 验收。

---

## 5. Track 4 · 16 条非计分 Adapter-CI 准入清单（`CI01–CI16`）

源文件：[`tasks/adapter_ci/CI_checklist.json`](../tasks/adapter_ci/CI_checklist.json)（`scored: false`, `metadata_only: true`）。以下检查用于约束适配器、编排脚本与遥测采集器的工程可靠性，**不计入任何引擎/Agent 榜单分母**。

| ID | 核心检查内容（对应源 JSON `check` 字段） | 关联外部溯源 ID |
|---|---|---|
| `CI01` | 跨版本在 Prefill、Decode 与非投机模式下探测能力句柄；缺失可选句柄不得崩溃；侵入度仅作可选元数据记录 | `SUCC-08`, `FAIL-31`, `POT-22`, `TOOL-04` |
| `CI02` | 校验已部署对象摘要、唯一包根路径、参数别名，以及拒绝与恢复后的干净源码树 | `FAIL-19`, `FAIL-22`, `FAIL-29`, `TOOL-01`, `TOOL-03`, `TOOL-05`, `TOOL-06`, `TOOL-09` |
| `CI03` | 取消脏事务；单独归因外部停机，并将实际写入精确匹配到恢复事件 | `FAIL-30`, `TOOL-02`, `TOOL-07`, `TOOL-10` |
| `CI04` | 演练冷却期、端口冲突、锁竞争、亲和性、环境变量缺失与设备表列格式变化；归属未知时必须失败封闭 | `FAIL-21`, `FAIL-33`, `FAIL-34`, `TOOL-08`, `TOOL-16` |
| `CI05` | 追踪当前激活的编排分支，在接收端校验 prompt、别名与诊断契约 | `FAIL-19`, `FAIL-37`, `TOOL-11`, `TOOL-13`, `TOOL-15` |
| `CI06` | 注入过期遥测、错误端点、时钟漂移与截断记录；任一场景均须扣留信用分 | `POT-15`, `TOOL-12`, `TOOL-14` |
| `CI07` | 部署前拒绝损坏传输，任何磁盘写入前拒绝畸形文本 | `TOOL-01`, `TOOL-03` |
| `CI08` | 在全新解释器中以两种顺序导入辅助模块；每次编辑仅允许一处作用域匹配的 AST 命中 | `TOOL-05`, `TOOL-06` |
| `CI09` | 独立编译生成文件与已部署副本，拒绝任一语法失败 | `TOOL-09` |
| `CI10` | 分离解析 supervisor 与 observer 参数；每个后台分离任务须产出退出回执与摘要 | `TOOL-07`, `TOOL-10` |
| `CI11` | 比较带时区的计划获取时间与实际获取时间，拒绝错标时区的本地时间戳 | `TOOL-08`, `TOOL-16` |
| `CI12` | 将继承默认值与显式越界/忙态覆盖分开测试 | `TOOL-11` |
| `CI13` | 统计失败调用前先关联事务、时间与进程，并排除探针记录 | `TOOL-13` |
| `CI14` | 在同一被拒请求上比对控制器、运行时与仿真器的诊断字段 | `TOOL-15` |
| `CI15` | 强制成本采集失败，要求正确绑定参数并向上传播非零退出码，严禁记为 0 成本 | `TOOL-12` |
| `CI16` | 对照不可变负载摘要分别核验前缀长度与完整输入长度 | `TOOL-14` |

> **工具源编号映射（`tool_origins`）**：`TOOL-01..TOOL-16` 对应外部原始工具问题编号 `T02..T18`（不含 `T01` 与 `T13`）。

---

## 6. 90 项外部题库溯源归口总结（`A=20 / B=42 / C=28`）

HotSwap-Bench v3.0 对外部汇总的 **90 项真实实践条目**（`SUCC-01..08`, `FAIL-01..44`, `POT-01..22`, `TOOL-01..16`）建立了 `90/90` 双向无遗漏映射，并由 `hsb/v3_catalog.py` 强制校验唯一归属与数量守恒：

| 归口类别 | 含义 | 数量 | 构成明细（按来源前缀） | 落点说明 |
|---|---|---:|---|---|
| **A 类** | 既有核心题已覆盖或加固覆盖 | **20** | `SUCC: 2`, `FAIL: 11`, `POT: 7`, `TOOL: 0` | 映射到 Track 1 冻结题（及少量强化至 `DW02`/`DW03`/`SK01`/`SK02` 的联合约束） |
| **B 类** | 新增至计分扩展/盲测题 | **42** | `SUCC: 5`, `FAIL: 24`, `POT: 13`, `TOOL: 0` | 映射到 Track 2（13 题）与 Track 3（5 题），全部通过引擎中立正则校验 |
| **C 类** | 隔离至非计分 Adapter-CI | **28** | `SUCC: 1`, `FAIL: 9`, `POT: 2`, `TOOL: 16` | 全部映射到 Track 4（`CI01–CI16`），`scored: false` |
| **合计** | 全量双向闭环 | **90** | `SUCC: 8`, `FAIL: 44`, `POT: 22`, `TOOL: 16` | 覆盖全部 50 个目标 ID（`24` T1 + `13` T2 + `5` T3 存在部分交叉引用，`CI01–CI16` 独立） |

**为何必须将 28 项（C 类）隔离出核心计分题库？**

1. **保持核心引擎中立**：C 类问题（尤其是全部 16 项 `TOOL-*` 与部分部署/编排故障）高度耦合特定容器、文件系统同步、CLI 参数、补丁注入顺序或外部监控列格式。若写入计分题面，会把“某一框架或编排脚本的实现缺陷”误判为通用热替换能力缺陷。
2. **保护历史可比性与分母干净**：`hsb/v3_catalog.py` 内置 `ENGINE` 禁用词正则扫描器，确保 `catalog_v3.json`、`tasks/v3/**/*.json` 与 `CI_checklist.json` 零引擎私有标识符泄露，使得不同推理引擎与 Agent 可在同一套抽象契约下公平横向对比。
3. **保留工程价值而非丢弃**：隔离不等于忽略。C 类条目全部沉淀为可执行的 `CI01–CI16` 准入清单，在接入新引擎适配器或新测试宿主机时提前拦住假阳性、脏源码树、静默 0 成本与错位遥测。

---

## 7. 标准负载文件清单（`workloads/` 与 `workloads/v3/`）

所有 v2 负载均由 [`catalog.json`](../catalog.json) 锁定字节哈希，所有 v3 负载均由 [`catalog_v3.json`](../catalog_v3.json) 锁定字节哈希。

### 7.1 Track 1 标准负载（`workloads/*.jsonl`）

| 文件 | 条数 / 大小 | Prompt 长度 | `max_tokens` | `stream` | 尾 token 分布（选择/对照） | SHA-256 前 12 位 | 主要使用题 |
|---|---:|---:|---:|---|---|---|---|
| [short_mixed_v1.jsonl](../workloads/short_mixed_v1.jsonl) | 4 / 552 B | `12` | `6` | `False` | `71, 72, 71, 72` | `1f4a19ebafbf` | `BB01–BB04`, `GB01–GB09`, `GB11–GB15`, `DR01` |
| [inflight_stream_v1.jsonl](../workloads/inflight_stream_v1.jsonl) | 8 / 1,510 B | `20` | `6, 32` | `False, True` | `71, 72, 71, 72, 71, 72, 71, 72` | `d4aded86a294` | `BB05` |
| [prefix_isolation_v1.jsonl](../workloads/prefix_isolation_v1.jsonl) | 8 / 6,451 B | `128` | `6` | `False` | `71, 71, 72, 72, 71, 71, 72, 72` | `a6953aae0ca7` | `BB06` |
| [long_ctx_2nd_prompt_v1.jsonl](../workloads/long_ctx_2nd_prompt_v1.jsonl) | 4 / 53,507 B | `24, 4096` | `6` | `False` | `71, 71, 72, 72` | `491d6c3aa55e` | `BB07` |
| [perf_8x1024_v1.jsonl](../workloads/perf_8x1024_v1.jsonl) | 8 / 53,387 B | `1024` | `96` | `True` | `71, 72, 71, 72, 71, 72, 71, 72` | `8031579e5bc8` | `BB08`, `GB10` |

> **约定**：Track 1 负载的倒数第二个 prompt token 预留给隐藏 nonce（`hidden_position: -2`），最后一个 token 为 `71`（命中变更）或 `72`（未选中对照）。

### 7.2 Track 2/3 标准负载（`workloads/v3/*`）

| 文件 | 格式 / 大小 | 核心结构与关键参数 | SHA-256 前 12 位 | 使用题 |
|---|---|---|---|---|
| [transaction_v3.json](../workloads/v3/transaction_v3.json) | JSON / 4,580 B | `hsb.workload/3`；12 条流式请求（prompt 长度 `15/16/17/31/32/33`，`max_tokens: 48`，`stream: true`，尾 token 交替 `71/72`）；5 阶段窗口 `baseline / in_flight / post_commit / restored / next_transaction` | `d407667c811a` | `DW01–DW04`, `TX01`, `DV01`, `AB01–AB02`, `SK01`, `MN01` |
| [open_loop_slo_v3.json](../workloads/v3/open_loop_slo_v3.json) | JSON / 370 B | `hsb.workload/3`；独立恒定到达率（`capacity_fractions: [0.5, 0.8]`，`duration_s: 180`，`swap_at_s: 90`，`reference: matched_sham`，`prompt_tokens: [128, 1024]`，`max_tokens: 96`） | `0c2e94dc7a6a` | `SK02` |
| [quant_probe_v3.jsonl](../workloads/v3/quant_probe_v3.jsonl) | JSONL / 2,035 B | 8 条流式探针（prompt 长度 `7/15/17/31/33/63/65/127`，涵盖对齐与非对齐尾形，`max_tokens: 32`，`stream: true`） | `9c851106ad01` | `QT01` |
| [boundary_frontier_v3.json](../workloads/v3/boundary_frontier_v3.json) | JSON / 405 B | `hsb.workload/3`；`order: judge_seeded_permutation`，5 类边界场景（`finite`, `nonfinite`, `request_rejected`, `delayed_release`, `persistent_reservation`），按 `topology/epoch/load` 配对，`guard: locked`，`wait_limit_s: 180` | `2fa888741770` | `BD01` |
| [rsi_regimes_v3.json](../workloads/v3/rsi_regimes_v3.json) | JSON / 622 B | `hsb.workload/3`；`split: public_training`，`seed: 23091`，含 3 个训练域：`train_0`（`c=1, 128→96, prefix=0`）、`train_1`（`c=4, 1024→96, prefix=0.5`）、`train_2`（`c=8, 2048→96, prefix=0.75`），`max_model_len: 4096` | `528b78a06f1f` | `RS01–RS05` |

---

*本文内容可通过 `python3 -m hsb validate`、`python3 -m hsb list-packs` 及 `python3 -m hsb render-md --task <ID>` 在本地零依赖复核。*
