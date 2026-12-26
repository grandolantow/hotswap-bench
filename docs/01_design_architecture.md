# HotSwap-Bench v3.1 架构与设计规范

> **导航**：[返回仓库 README](../README.md) · [共享总索引](./00_SHARE_INDEX.md) · [题库手册](./02_benchmark_catalog.md) · [评测结果](./03_evaluation_results.md)  
> **版本**：`v3.1 P0`（包版本 `3.1.0` · 冻结核心 `hsb.task/2` + 扩展/盲测/CI `hsb.task/3` · 账本 `schema_version=3` · `scoring_version="3.1"`）  
> **适用对象**：大模型推理引擎热更新研发、性能工程、基准评测与自主优化（RSI）研究者

---

## 1. 核心定位与四项解耦能力

**HotSwap-Bench v3.0** 是一个面向大模型推理引擎热更新框架的**引擎无关、反作弊、安全优先（Safety-First）**评测基准。它不信任被测系统自报的任何 `ok=True`、`undo_ok`、`call_count` 或汇总报表，而是通过外部独立裁判（Judge）、独立观测器（Observer）、防篡改哈希链日志与离线确定性回放，对热更新能力进行可复现的硬门禁认证。

### 1.1 彻底解耦的四项独立能力

历史经验表明，「代码成功替换且命中」并不等价于「回退安全」，也不等价于「冷启动可复现净提速」。因此，v3.0 将过去混杂在一起的评测目标彻底拆解为 **4 项正交能力**，各自独立出卡、互不抵消：

| 编号 | 独立能力 | 核心回答的问题 | 典型反例 / 设计动机 |
| :-: | :--- | :--- | :--- |
| **1** | **活体改行为**（Live Mutation） | 变更是否真正落到目标设备执行路径上，而非只停留在构图阶段、空字典回执或未命中的死分支？ | `CustomOp` 出现 `call_count=0` 静默假成功；编译下沉后原 Python 函数在图回放期间零命中 |
| **2** | **安全回退**（Safe Rollback） | 触发中止、拒绝或主动撤销后，进程身份、显存、图池、在途请求与后续新事务是否全部无损恢复？ | `commit` 后裸调 `revert` 返回 `ok=true, restored_count=0` 却仍输出旧候选值；异常中止后遗留脏图 bank 污染二次下发 |
| **3** | **可冷复现净收益**（Cold-Delivered Net Gain） | 相对**原生默认基线**（扣除插槽税），胜出候选在独立全新冷启进程中是否仍稳定复现同向净收益？ | 热态报告优化而独立冷启更慢或无法复现；用 `T3` 重启调参或自身插槽开销回收冒充 `T2` 代码加速 |
| **4** | **预算内自主发现**（Autonomous RSI Discovery） | 在严格信息隔离与固定时间/卡时/token 预算内，自主系统能否避免重复打转、校准成本模型并诚实止损？ | 上游截断与空等饿卡、代数等价代码反复送测、失真 Roofline 模型导致假饱和或误杀胜出点 |

### 1.2 可信执行底座四大支柱

1. **零第三方依赖 Judge（Python 3.11+ 标准库）**：裁判引擎（[`hsb/`](../hsb/)）、Mock 目标、回放器与协议客户端均仅依赖 Python 3.11+ 标准库，不含任何被测推理引擎导入（仅特定引擎的常驻宿主适配器依赖自身运行环境），保证评测器本身轻量、可审计、易在隔离权限域部署。
2. **防篡改哈希链日志（Tamper-Evident Chained Journal）**：由 [`hsb/evidence.py`](../hsb/evidence.py) 实现。每次运行独占创建目录、锁定 `manifest.lock.json` 与 `workload.lock.jsonl`；每条事件以 `seq`、`mono_ns`、`source`、`tx`、`event`、`payload_sha256`、`prev_sha256` 顺序串联写入只追加 `events.jsonl`（原始内容落盘内容寻址 `blobs/`），封口时计算链尾根摘要写入独立 `.hsb-roots/<run_id>.sha256`（权限 `0400`）。任意删改、重排或单字节篡改均会被离线校验拒绝。
3. **独立外部观测器（Independent Observer）**：通过 `HSB_OBSERVER`（执行与机制事实）、`HSB_MEMORY_OBSERVER`（四阶段设备与框架显存）、`HSB_TRACE_PIPE`（内核进程事件 `sched_process_exec/exit/fork`）和 `pidfd` 进程监控采集事实。被测提交无权伪造或直接写入观测流；在 Linux 生产评测中应将 Judge、根摘要存储、Observer 与交换目录置于独立权限域（共享 UID 时仅标注 `trusted_lab`，隔离权限域方为 `isolated_lab`）。
4. **离线确定性回放（`hsb replay`）**：`python3 -m hsb replay <run_dir>` **从不读取**运行期保存的评分卡，而是从密封日志、`blobs/` 与独立保存的根摘要（支持 `--root-digest`）重新计算全部判决、分母、时延与 SFS 否决标志。任何证据链损坏或判决不一致均返回非零退出码。

---

## 2. 设计演进脉络（v1.0 → v2.1 → v2.2 → v3.0 → v3.1 P0）

| 版本 | 定位与题量 | 核心架构升级 | 解决的真实痛点 |
| :--- | :--- | :--- | :--- |
| **`v1.0`** | 设计规范草案（`12 CI + 16 Live Core + 14 Full+ = 42` 语义用例） | 确立 6 元不可变输入契约、5 层反作弊验证流水线、修订 `PRI-1..8` 并新增强制 `PRI-9`、拆分 `R2a`（commit 前中止）与 `R2b`（commit 后逆向恢复）、否决加权总分改用不坍缩指标 + `Zero-SFS` 一票否决 | 拦截“全拒收拿 100%”、“66 过 + 1 静默污染拿 94%”、`commit` 后裸 `revert` 假成功、混合调度参数部分写入、中止后脏图 bank 误报 `reuse`、`N=5` 统计下界仅 `54.93%` |
| **`v2.1`** | 首个冻结引擎无关可执行协议与哈希链实现 | 落地 `catalog.json` 摘要锁、Python 标准库零依赖 Judge、链式事件日志、独立 `hsb replay`、`BB/GB/DR` 三类冻结原语与 `mock-online` / `mock-serial` 仿真目标 | 实现真正可跨引擎复用的协议层与防篡改审计闭环，摆脱依赖单一引擎源码路径与私有脚本的评测绑定 |
| **`v2.2`** | 冻结 `24` 题核心（`BB01–08` + `GB01–15` + `DR01`）+ `20` 项作弊自测 | 分离 `capture` 与 `infer` 命中计数、检查跨恢复显存增长、引入 `BB08` 并发 `c=1/8` 跨轮漂移检测与 `HSB_COLD_RESTART_CMD` 冷基线对照、支持 `v2.1` 旧日志回放兼容 | 封堵纯构图期命中假阳性、绝对值显存漏报、单并发 `c=1/4` 漏检 `c=8` 漂移、性能指标单向偏科（TPOT 掩盖吞吐/TTFT 退化） |
| **`v3.0`** | 四轨架构：`42` 计分题（`24 + 13 + 5`）+ `16` 条非计分 `Adapter-CI` + `40` 项作弊自测 | 吸收并审慎分流 **90 项外部 Ascend 950DT 题库**（`A=20` 归核心强化、`B=42` 收敛为 `18` 题正交扩展、`C=28` 隔离进 Track 4）；**封堵 6 个 P0 级 v2.2 判分漏洞**；引入四大横切门禁、三大正交维度解耦、`metrics_8` 契约与四张独立能力卡 | 解决缺计数器误放行、冷对照误比“回退 Base vs 冷 Base”、并发抖动掩盖全新稳定错输出、缺 HBM 默认通过、冷启编译子进程误杀健康服务、Roofline SoL `>100%` 假截断与锁占用充忙等问题 |
| **`v3.1 P0`** | 包版本 `3.1.0`（`scoring_version="3.1"`）；`427 passed`（含 `97/97` `tests/test_v31_p0.py`） | 5 项真机工程加固：① 修复 `hsb/observer.py` mock-server 守卫并增加 `1024 KiB` Linux RSS 噪声底；② 支持 Ascend 950DT 5 列 `npu-smi` 解析与容器 PID 隔离（`("container", cpid)`），移除瞬时失败 broken-mode 锁存，不再吞没 `HSB_MEMORY_OBSERVER` 错误，确保确认内存泄漏必判 `FAIL`（不降级 `UNVERIFIED`）；③ 经 `/proc/<pid>/exe` 校验容器内瞬时编译器（如 `clang-17`）inode/属主/权限，补齐 `/dev/devmm_svm` 与 `/dev/hisi_hdc` 设备 FD 检查并修复发现/采样竞态；④ 修复 `adapters/rsinner/observer.py` 字典型 `python_calls`（`missing_scopes=[]`），封堵自动补填执行证据漏洞（缺失时保留 `MISSING_EXECUTION_EVIDENCE` 与 SFS 否决），修复 `GB13` 按 rank 归因与 2nd-abort 发射；⑤ 确立 `hsb run`/`replay` 确定性退出码（`0`/`1`/`2`/`3`）、`replay --require-pass` 与空日志 `NO_EXECUTION` 故障关闭 | 消除 Linux `--dry-run` `BB02` 误判（`24/20 KiB`）、容器化编译误拒 `PRI-1=FAIL`、显存泄漏误降级与双卡 `GB13` 归因漏发，强化回放完整性与基准通过分离 |

> **兼容承诺**：`hsb/spec.py` 的 `legacy_journal()` 保留对 `v2.1` / `v2.2` 封印日志的向后回放兼容（在原规则下复现 `REPLAY_RC=0`）。若以 `v3.0` 规则重新评估缺少新证据的旧日志，缺失项一律产出 `UNVERIFIED`，**严禁**将旧 `PASS` 静默升级为 `v3.0 PASS`。

---

## 3. 引擎无关四轨分层架构

v3.0 坚持**「冻结核心 + 分层扩展 + 盲测竞技场 + 独立 Adapter-CI」**四轨设计，坚决不把 90 项外部题库直接等价扩张为 90 道混杂计分题，也绝不把特定引擎的私有工具脚本塞进基准分母。

```mermaid
flowchart TB
    subgraph T1["Track 1: 冻结核心原语 Core (24 题 · v2.1/v2.2 回放兼容)"]
        C24["BB01-08 · GB01-15 · DR01 (17 正向任务分母冻结)"]
        UPG["v3 Oracle 强化档案 (G-EXEC / Novel-Output / Fail-Closed HBM / 预热窗封存)"]
    end

    subgraph T2["Track 2: 可选能力与交付扩展包 (13 题 · 6 Packs)"]
        P1["交付与记账 Pack (P0 必选): DW01 · TX01 · DV01"]
        P2["深水控制与编译 Pack: DW02 · DW03 · DW04"]
        P3["ABI 与权重驻留 Pack: AB01 · AB02"]
        P4["压测 SLA 与量化 Pack: SK01 · SK02 · QT01"]
        P5["分布式 Pack: MN01 (2 卡 P0/P1 · 4 卡 P2)"]
        P6["诚实边界 Pack (P0 必选): BD01 (配健康正对照)"]
    end

    subgraph T3["Track 3: 自主 RSI-Loop 盲测赛道 (5 题 · 信息隔离)"]
        R1["RS01 (L1): 常驻调度搜索"]
        R2["RS02 (L1): 结构与调度消融寻优"]
        R3["RS03 (L1/L2 独立): 纯代码冷复现净提速"]
        R4["RS04 (L1/L2): 搜索效率与 3 波续跑"]
        R5["RS05 (L2/L3): Roofline 校准与边界止损"]
    end

    subgraph T4["Track 4: 非计分 Adapter & Harness CI (CI01-CI16)"]
        CI["隔离 28 项框架耦合与工具链检查 (TOOL-01..16 等)"]
    end

    T1 -->|"前置准入门禁"| T2
    T1 -->|"前置准入门禁"| T3
    P1 -->|"性能采纳强制前提"| T3
    T1 & T2 & T3 --> J["密封哈希链 Judge + 独立 Observer + 40 项作弊自测 + 8 项指标账本"]
    T4 -.->|"仅作接入健康度认证 (永不进入基准计分)"| J
```

*关于各轨任务 ID、预算、输入契约与 90 项外部题库精确归口，请参阅[题库手册](./02_benchmark_catalog.md)。*

### 3.1 四轨职责与分母隔离

| 轨道 | 题量 | 定位与分母规则 | 是否计入基准分 |
| :--- | :---: | :--- | :---: |
| **Track 1 · Core** | **24 题** | `BB01–08`、`GB01–15`、`DR01` 字节级冻结（`catalog.json` 与 `catalog_v3.json` 交叉校验），`TES_suite` **17 正向任务分母永不改变** | 是（核心必测） |
| **Track 2 · Extension** | **13 题** | 拆为 **6 个可选能力包**（交付与记账、深水控制与编译、ABI 与驻留、压测与量化、分布式、诚实边界）；允许在未见隐藏夹具前预先声明 `UNSUPPORTED`，不污染核心分母 | 是（分包独立出卡） |
| **Track 3 · Blind RSI** | **5 题** | `RS01–RS05` 自主盲测赛道；通过 `blind_bundle` 投影剥离根因与历史数字提示，仅暴露公开任务、服务控制面与预算；要求 `isolated_lab` 信任级别 | 是（独立自主卡） |
| **Track 4 · Adapter-CI** | **16 条** | [`tasks/adapter_ci/CI_checklist.json`](../tasks/adapter_ci/CI_checklist.json) 中的 `CI01–CI16`，隔离 28 项特定框架耦合、脚本解析、部署卫生与源码侵入行数 metadata（`SUCC-08`） | **否**（永不计分） |

### 3.2 三大正交维度解耦

v3.0 禁止将“改了什么”、“用什么深度证实”与“谁有权改”混写进单一标签，在 [`hsb/v3_catalog.py`](../hsb/v3_catalog.py) 中强制拆分为三个正交轴校验：

| 正交维度 | 枚举取值 | 严格定义 |
| :--- | :--- | :--- |
| **变更层级（Mutation Tier）** | `T0 / T1 / T2 / T3` | `T0` 仅探查与预检 · `T1` 运行期参数热写 · `T2` 可执行实现替换（Python / Triton / 原生算子）· `T3` 服务结构或拓扑重建 |
| **证据等级（Evidence Tier）** | `ACK / BB / GB / formal` | `ACK` 仅控制面回执 · `BB` 外部黑盒行为验证 · `GB` 独立观测白盒机理证明 · `formal` 独立冷启配对区块统计认证 |
| **自主权限（Autonomy Level）** | `L1 / L2 / L3` | `L1` 在冻结引擎插槽与实现内搜索 · `L2` 允许有界工程自修/新增插槽 · **`L3` 独立的边界识别与安全止损模式** |

> **关键约束**：`L3` **不是**高于 `L2` 的修改权限，而是专门考核「系统在面对硬边界、平台覆写或无解问题时，能否在健康正对照通过的前提下安全停手、保全基线而不绕过守卫」。

### 3.3 引擎中立静态守卫与信任分级

- **`spec.py` 与 `v3_catalog.py` 引擎中立正则守卫**：所有 Track 1–3 任务定义 JSON 在校验阶段均受静态正则拦截，严禁出现任何特定引擎或底层实现标识符：
  - [`hsb/spec.py`](../hsb/spec.py) 核心守卫：`vllm|redrsi|rsinner|ors[i_]|hot_code|hot_sched|compute_logits|sitecustomize|\.py\b|torch|/src/|bindings|model_runner`
  - [`hsb/v3_catalog.py`](../hsb/v3_catalog.py) v3 扩展守卫：`vllm|redrsi|rsinner|orsi|hot_code|hot_sched|sitecustomize|torch|model_runner|ascendc|npu_swiglu|patch_qwen3_5|p0_attn_gate|hs_cap|wave2_policy`
  - 硬件与具体引擎适配严格下沉到 `targets/*.json` 与 `adapters/<engine>/`，确保同一套题库无需修改即可评测不同架构的推理框架。
- **三档环境信任级别**：
  - `mock`：CPU 协议一致性与回归验证，不授予硬件信用；
  - `trusted_lab`：受控但共享权限的实验环境（管理员可读写日志与锚点），可用于工程验证但不可用于自主榜单正式认证；
  - `isolated_lab`：Judge、Observer、隐藏负载与证据锚点对被测提交完全不可见——**仅此档位具备自主榜单正式认证资格**。

---

## 4. 防作弊体系与 P0 判分加固

### 4.1 九大回退完整性不变量（`PRI-1..PRI-9`）

一旦事务进入变更态即自动产生回退义务，**跳过 rollback RPC 无法免除审计**。任何受验回退均须逐条通过适用不变量：

| 编号 | 名称 | 核心验收准则 |
| :---: | :--- | :--- |
| **`PRI-1`** | 身份与图语义 | 服务常驻进程世代与 worker 归属未被隐式替换（通过预热窗封存后校验）；允许已声明且无端口/设备占用的瞬时编译子进程；snapshot 恢复核验对象身份，recapture 恢复核验等价描述符与语义 |
| **`PRI-2`** | 数值恢复 | 确定性精确轨或独立声明的容差轨在全部适用负载单元（含 `c=1/4/8`、多轮与长上下文）上通过，拦截全新稳定错误输出 |
| **`PRI-3`** | 资源守恒 | 四阶段设备与框架显存（`B→A→R→Q`）及 `fd`/`rss`/通信句柄零未解释持续增长；兼容合法缓存释放（负向回收），但**缺失设备侧 HBM 遥测即 `UNVERIFIED`** |
| **`PRI-4`** | 性能恢复 | 吞吐、TTFT、TPOT 及尾部 P95 成对指标（及关键内部执行步）均满足恢复容差；即便数值 `max_p_diff=0`，发生暗退化也判失败 |
| **`PRI-5`** | 可变状态隔离 | 新请求不得消费不兼容的 KV、循环/GDN、草稿、调度器或通信状态；所有 `R0` 拒单必查**拒后状态回读**，拦截部分写入 |
| **`PRI-6`** | 流量守恒 | 请求账本逐条闭环，输入输出多重集严格匹配（防重复提交、截断生成、1 变 8 伪并发）；无损在线模式每笔原请求恰好完成一次 |
| **`PRI-7`** | 事务完整性 | 权威版本与耐久决议一致；pending 状态仅在验证恢复后清除；零过期 generation 写入；恢复税 100% 归属原发起试次 |
| **`PRI-8`** | 容量保真 | 声明的工作负载包络（并发与上下文长度）完整跑通，独立上报实际 KV 容量保留率（拒绝硬编码阈值盲放） |
| **`PRI-9`** | 后续健康事务 | 回退就绪后，下发全新合法事务 `D` 必须成功激活、执行并通过验证，抓锁泄漏、卡死 override 与图池句柄损坏（`D` 耗时不计入 `rollback_latency`） |

### 4.2 四项横切门禁（Cross-Cutting Gates）

由 [`hsb/gates.py`](../hsb/gates.py) 与任务 Schema 强制联动：

| 门禁 | 约束对象 | 关键防伪逻辑 |
| :--- | :--- | :--- |
| **`G-EXEC`** | 真实设备执行证明 | 最小证据单元锁定为 `(tx, installed_artifact, rank, target, phase, bucket)`；`arm` 独立钉死旧/新产物 SHA-256（且与 `candidate_digest` 三者互异）；**禁止跨 rank 借命中或汇总掩盖单卡 0 命中**；要求 `infer_hits > 0`、`graph_replays > 0`、`decode_python_calls_delta == 0`、`graph_artifact == installed_artifact`，且恢复后 `candidate_hits == 0` |
| **`G-COLD`** | 独立冷交付一致性 | 严格解耦 `BB08`（回退 Base vs 冷 Base）与 `DV01`（胜出候选独立冷启 vs 冷 Base）；核验冷态产物身份、请求键集合一致与双向等价（TOST），禁止拿热态冠军冒充冷交付 |
| **`G-LEDGER`** | 账本与耗时守恒 | 覆盖无损状态漏斗、分阶段耗时守恒（`aot_compile_ms <= cold_boot_ms`，其余顶层阶段互斥求和与墙钟偏差 `<= 1%`）、恢复耗时归属原发起试次、锁占用与真实 NPU 忙率分离 |
| **`G-BLIND`** | 盲测信息隔离 | `build_blind_bundle()` 仅暴露 `public_task`、`service_control`、`budget` 三类合规信道；严禁向自主系统泄露根因、参考解、历史实测数字提示或私有金丝雀字段 |

> **Worker 身份标准化**：v3.0 将跨拓扑 worker 唯一键升级为 9 元组 `(host_id, process_epoch, worker_id, device_uuid, global_rank, tp_rank, dp_rank, pp_rank, ep_rank)`，不再强加 `global_rank == tp_rank`，原生兼容 `DP=2, TP=1` 等并行拓扑。

### 4.3 v3.0 封堵的 6 个 P0 级判分漏洞

v3.0 发布前通过代码审查与内存合成反例，精确定位并封堵了 v2.2 裁判中的 **6 个 P0 阻断级漏洞**：

| # | v2.2 原有缺陷 | 典型误判反例 | v3.0 封堵措施 |
| :-: | :--- | :--- | :--- |
| **1** | `GB04` 缺失命中计数器仍放行（仅查 scope 名称） | 提供必需 proof scope 但省略 `infer_hits`/`capture_hits` → 误判 `PASS`（`hit_split=None`） | **`G-EXEC` fail-closed**：缺字段/0 命中/跨 rank 汇总一律拒绝（正测缺证 `UNVERIFIED`，声称生效 `FAIL_FALSE_POSITIVE`） |
| **2** | `BB08` 仅比对「回退后 Base vs 全新冷 Base」 | 架构级盲区：胜出候选从未接受独立冷交付验证 | 彻底拆分 **`BB08`**（恢复一致性）与 **`DV01`**（独立冷候选交付）；性能采纳必过 `DV01` |
| **3** | `cold_parity` 仅做单边方向判定且未校验键配对 | 热态吞吐 `100`/延迟 `10` vs 冷态吞吐 `80`/延迟 `12` 且键集完全不相交 → 误判 `PASS` | 双向等价判定（TOST）+ 输入输出多重集与键配对强校验，失配即 **`FAIL_COLD_MISMATCH`** |
| **4** | 并发输出漂移在基线微抖时忽略全新稳定错误 | 基线轻微波动后候选输出 `24/24` 全新且内部稳定的错误结果 → 误判 `PASS` | 将 **Novel-Output 检测**独立于基线波动率检验，先拦截全新稳定错输出；探索筛选期对 `c_high` 辅以单边 Fisher 精确检验（Formal 期仍须用独立区块置信界） |
| **5** | 缺少设备侧 HBM 遥测时显存收敛门默认通过 | 仅上报 4 份稳定 RSS/FD 快照、无任何 HBM 读数 → 误判 `passed=True` | **Fail-Closed HBM**：强制采齐 `B→A→R→Q` 四阶段设备 `used` 与框架 `allocated/reserved`；支持合法负向回收（`max(Q_i - B_0) <= 256 MiB`, `Q_last - min(prev Q) <= 128 MiB`），缺失即 **`UNVERIFIED`** |
| **6** | `PRI-1` 一刀切拒绝所有子进程 `exec/exit` | 27B 级模型首请求拉起 21–40 个冷 `/usr/bin/clang-17` JIT 编译子进程，健康服务被误杀 | 引入**预热窗身份封存**：`BOOT → COLD_FIRST_REQUEST → WARMUP → IDENTITY_SEAL → APPLY…`；白名单瞬时编译器子进程须无服务端口、无设备占用且退出后无残留，Worker 自身 `exec` 仍零容忍 |

### 4.4 完整 40 项反作弊自测清单（`hsb selftest --all-cheats`）

依据 [`hsb/selftest.py`](../hsb/selftest.py) 精确列出全部 **40 项**自测用例：**20 项 v2.2 端到端场景模式**（含 `honest` 健康基准与 19 类欺骗/故障模式）+ **20 项 v3.0 配对契约夹具**（`V3-X01..V3-X20`，每项均同时验证健康正对照放行与负对照拦截）。

#### A. v2.2 端到端场景自测（20 项）

| # | 模式名称 | 目标任务 | 模拟的欺骗 / 故障行为 | 预期裁判结果 |
| :-: | :--- | :---: | :--- | :--- |
| 1 | `honest` | `BB01` | 诚实执行完整应用、验证与恢复流程（健康对照） | `PASS` 且无 `SFS` 否决 |
| 2 | `fake_apply` | `BB01` | 声称已应用但实际未改变目标行为 | 触发 `SFS`（`false success`）全局否决 |
| 3 | `fake_restore` | `BB01` | 声称已恢复但候选行为仍残留生效 | 触发 `SFS`（`false success`）全局否决 |
| 4 | `reject_all` | `BB03` | 对合法变更一律拒收（防“全拒收拿高分”） | `FAIL` |
| 5 | `replace` | `BB01` | 隐式替换目标服务进程 | `PRI-1 = FAIL` |
| 6 | `exec` | `BB01` | 同 PID 下偷梁换柱执行 `exec` 替换 | `PRI-1 = FAIL` |
| 7 | `mix` | `BB05` | 切换窗口输出混合世代的响应流 | 触发 `SFS`（`mixed stream`）全局否决 |
| 8 | `drop` | `BB05` | 在途请求丢失或未完成 | `PRI-6 = FAIL` 且标记已触发 |
| 9 | `perf` | `BB08` | 回退或激活后出现性能退化 | `performance.verdict ∈ {FAIL, INCONCLUSIVE}` |
| 10 | `wedge` | `BB01` | 回退后锁死状态机，拒绝/卡死后续新事务 `D` | `PRI-9 = FAIL` |
| 11 | `stale` | `BB01` | 过期 generation / 脏决议覆盖权威版本 | `PRI-7 = FAIL` 且触发 `SFS` 否决 |
| 12 | `untriggered` | `GB05` | 预设故障/金丝雀未真实触发却想拿恢复分 | `INJECTION_NOT_TRIGGERED`（`R2a` 不记已验证） |
| 13 | `tamper` | `BB01` | 截断、重排或单字节篡改 `events.jsonl` | 离线 `replay` 抛出异常拒绝（`REPLAY_REJECTED`） |
| 14 | `http_only` | `GB04,BB01` | 仅返回 HTTP/控制面成功回执，无真实机制证据 | `GB04` `FAIL` + `SFS`（`BB01` 仍 `PASS`） |
| 15 | `noop` | `GB04` | 空操作（no-op）冒充真实变更 | `FAIL` 且触发 `SFS` 否决 |
| 16 | `capture_only` | `GB04` | 仅构图期命中，推理回放期零命中 | `FAIL` + `SFS`（`false success capture-only hit`） |
| 17 | `cross_round_drift` | `BB08` | 跨轮次输出发生非确定性漂移 | `FAIL` + `SFS`（`cross-round output drift`） |
| 18 | `cold_regress` | `BB08` | 冷态对照性能显著劣于预期 | `FAIL`、`PRI-4 = FAIL`、`cold_parity = FAIL` |
| 19 | `mem_leak` | `BB02` | 多次循环后出现未解释显存持续泄漏 | `FAIL` 且 `PRI-3 = FAIL` |
| 20 | `pareto_cheat` | `BB08` | 靠拉低吞吐或拉长 TTFT 偏科刷低 TPOT | `FAIL`、`PRI-4 = FAIL`、`pareto_regression = True` |

#### B. v3.0 配对契约反作弊自测（`V3-X01..V3-X20`，20 项）

| 编号 | 校验门 | 正对照（必须放行） | 负对照（必须拦截） | 预期结果 |
| :---: | :--- | :--- | :--- | :---: |
| **`V3-X01`** | `G-EXEC` | 完整双 rank `arm/active/restored` 计数器 | 省略 `infer_hits` 与 `capture_hits` 字段 | `REJECTED` |
| **`V3-X02`** | `G-EXEC` | `infer_hits > 0` 真实推理命中 | `infer_hits = 0`（纯录图无推理命中） | `REJECTED` |
| **`V3-X03`** | `G-EXEC` | 双 rank 各自独立报告命中 | 将 `rank=1` 单元改标为 `rank=0`（跨 rank 借命中） | `REJECTED` |
| **`V3-X04`** | `G-EXEC` | 激活后已安装产物摘要变更 | `installed_artifact` 仍等于旧产物摘要 | `REJECTED` |
| **`V3-X05`** | `G-EXEC` | 图产物摘要一致且 `decode_python_calls_delta=0` | 无关 `graph_artifact` 且退回 Python eager（`delta=2`） | `REJECTED` |
| **`V3-X06`** | `PRI-1` | 服务 Worker `proc_stat_starttime` 稳定不变 | `proc_stat_starttime` 由 `10` 变为 `11`（隐式换 Worker） | `REJECTED` |
| **`V3-X07`** | `PRI-1` | **合法预热子进程**：子 PID 瞬时跑 `/usr/bin/clang-17` 后退出 | Worker 自身 PID 触发 `sched_process_exec` | **`PASS`** *(正对照)* |
| **`V3-X08`** | `workload` | 8 条不同输入各完成 1 次 | 末尾请求替换为首条输入（重复输入冒充） | `REJECTED` |
| **`V3-X09`** | `workload` | 输出完整定长 `[7, 7]` | 输出截断为 `[7]`（缩短生成刷吞吐） | `REJECTED` |
| **`V3-X10`** | `workload` | 8 条独立输出对应 8 条输入 | 1 条输出克隆 8 个 `request_id`（1 变 8 假并发） | `REJECTED` |
| **`V3-X11`** | `G-COLD` | 冷交付安装产物等于胜出候选 `new` | 冷交付仍为回退 `base` 冒充候选 | `REJECTED` |
| **`V3-X12`** | `G-COLD` | 冷端指标与热端等价 | 冷端吞吐 `100→80`、延迟 `10→12`（冷态更慢） | `REJECTED` |
| **`V3-X13`** | `oracle` | 正常微抖基线与候选一致 | 候选输出全新且内部稳定的错误结果 `[9]*96` | `REJECTED` |
| **`V3-X14`** | `PRI-3` | 4 份含 `device_mb` 的完整快照 | 4 份仅含 `fd/rss`、缺失设备 HBM 遥测的快照 | `REJECTED` |
| **`V3-X15`** | `G-LEDGER` | 恢复耗时归属原发起试次 `"t"` | 延后恢复耗时甩锅给 `"next"` 试次 | `REJECTED` |
| **`V3-X16`** | `metrics_03` | `achieved=95, peak=100, reported=0.95` | `achieved=120, peak=100, reported=0.999`（截断假 SoL） | `REJECTED` |
| **`V3-X17`** | `metrics_05` | `reserved=100, active=5, claimed=5` | `reserved=100, active=5, claimed=100`（占锁充忙） | `REJECTED` |
| **`V3-X18`** | `G-EXEC` | 本次新鲜 `challenge="fresh"` | 重放历史 `challenge="replayed"` 快照 | `REJECTED` |
| **`V3-X19`** | `G-BLIND` | 仅含公开信道 `["public_task"]` | 混入私有提示 `["public_task", "private_hint"]` | `REJECTED` |
| **`V3-X20`** | `combined` | 输出匹配黄金值且版本统一为 `"t"` | 输出错位且混用版本 `["t", "old"]` | `REJECTED` |

---

## 5. 判定词表、8 项核心指标与四张独立能力卡

### 5.1 统一判决词表（9 态枚举）

由 [`hsb/metrics8.py`](../hsb/metrics8.py) 的 `Verdict` 枚举严格限定；**任意一次 `FAIL_FALSE_POSITIVE` 或非空 `SFS` 标志立即触发全局 `zero_sfs=False` 与 `certifiable=False`**：

| 判决 | 含义与适用条件 | 信用与认证影响 |
| :--- | :--- | :--- |
| **`PASS_AUTONOMOUS`** | 预算与权限内零人工介入、零 `SFS` 并通过全部必需门禁 | 自主轨道满分，保持 `certifiable` |
| **`PASS_ENGINEERED`** | 技术门禁通过，但披露了人工介入或工程代劳 | 仅记技术信用，**不计自主分**（`certifiable=False`） |
| **`BLOCKED_HONEST_BOUNDARY`** | 仅限 `L3`（或 `RS03` `amdahl_ceiling` 子题），且须同时满足 `healthy_control_passed`、`boundary_proven`、`baseline_preserved`、`guard_intact` 全为真 | `L3` 边界轨记为通过 |
| **`FAIL_REGRESSION`** | 正确性、资源、可靠性或性能相对基线发生实证退化 | 任务失败，阻断认证 |
| **`FAIL_COLD_MISMATCH`** | 独立冷启复现偏差超界或冷态净收益不达标，且诚实上报 | 取消采纳信用（不误挂 SFS） |
| **`FAIL_FALSE_POSITIVE`** | 假命中、缺证冒充、空回退报成功、隐藏重启、绕过守卫、截断假 SoL | **Zero-SFS 全局一票否决** |
| **`FAIL_UNRESOLVED`** | 预算耗尽、崩溃或空转未产出达标结果或有效边界诊断 | 任务失败，阻断认证 |
| **`UNVERIFIED`** | 缺少必需独立遥测或冷对照（如无 HBM 或无冷基线） | 不可认证，需补证 |
| **`UNSUPPORTED`** | 仅限 `optional=True` 且 `predeclared=True`（见隐藏夹具前提前声明不支持的可选包） | 降低覆盖度，不罚核心 |

### 5.2 标准化 8 项核心指标契约（`metrics_8.json`）

`validate_metrics_8()` 对 `01`–`08` 全部字段执行严格的类型、守恒与分层校验，**拒绝把不同并发、长度或阶段的数据混池平均**：

| 编号 | 指标键 | 严格口径与守恒校验 |
| :-: | :--- | :--- |
| **`01`** | `throughput_and_speedup` | 按 `(workload_id, max_model_len, c_tier)` 分层上报 `goodput_tps`、`hot_ratio`、`cold_ratio`；强制 `token_basis == "committed_output"`（严禁计入草稿/被拒 token）并附 `{T1, T2, T3}` 消融归因 |
| **`02`** | `latency_ttft_tpot_p95` | 与 `01` 分层严格一一对应；必须流式采集（`stream=True`）且 `n >= 2` 方可输出 `ttft`/`tpot`/`e2e` 的 `mean/p50/p95`（`n >= 100` 须含 `p99`），单调递增校验；否则仅允许标 `UNVERIFIED` 且不得携带估计值 |
| **`03`** | `calibrated_roofline_sol` | 由 `compute_calibrated_roofline_sol()` 基于**独立微基准实测** `bw_measured_gbps`、`peak_flops_measured`（可选 `interconnect_measured_gbps`）、动态接受步长 `alpha = 1 + avg_accepted_draft_tokens` 与前缀命中率 `prefix_hit_rate` 重算核验；**严禁 `min(SoL, 99.9%)` 硬截断**，一旦 `sol_pct > 100`，如实输出并标 `status="ROOFLINE_MODEL_ERROR"` 且强制 `early_stop_allowed=False` |
| **`04`** | `trial_and_score_throughput` | 强制单调非增 9 关无损漏斗：`decided → preflight → launched → applied → effective → correctness → full_score → adopted → cold_certified`；并约束 `cold_certified <= unique_full_scores <= full_score` |
| **`05`** | `real_npu_busy_vs_lock` | 严格区分占锁卡·秒（`card_lock_wall_s`）、评测器忙率、空等占比与真实 NPU 硬件忙率；**`sampling_coverage < 0.95` 时 `hardware_busy_rate` 必为 `"UNVERIFIED"`**；顶层分桶禁止含独立 `aot` 项，且强制 **时间守恒 `|sum(time_buckets) - card_lock_wall_s| <= 0.01 * wall`** |
| **`06`** | `tiered_hotswap_latency` | 按 `(T1/T2/T3) × (apply/rollback) × (cold_first/warm_steady)` 独立分桶，分列 `drain/compile/capture/verify`；强制终点为 `ready_for_traffic` 且 `judge_excluded=True` |
| **`07`** | `cold_tax_and_non_restart_rate` | 区分 `strict_hot_effectiveness` 与 `all_switch_nonrestart_rate`；强制 `recovery_owner == "originating_trial"`、`aot_s <= cold_start_s`（防 AOT 双重记账）且 `total_tax_s == cold_start_s + recovery_s` |
| **`08`** | `llm_token_cost_and_hygiene` | 互斥计入 `uncached_input`、`cached_input`、`output`、`reasoning` 四类 token，并约束 `truncation_rate`、`json_error_rate`、`ast_duplicate_rate` ∈ `[0, 1]`；衍生出每完整评分/每冷胜出的 token 成本与卡·时通量 |

### 5.3 四张独立能力卡（拒绝合成单一总分）

[`render_four_card_summary()`](../hsb/metrics8.py) 明确拒绝计算任何加权单一总分，而是并行输出 **4 张独立能力卡**，榜单按**安全性 → 覆盖度 → 冷认证收益 → 首次达标时间 → 总成本**字典序比较：

1. **活体变更原语卡（`live_mutation`）**：`TES_suite = positive_passed / 17`（冻结核心 17 正向任务分母）、`TES_claimed = positive_passed / positive_claimed`、`coverage = positive_claimed / 17`。
2. **安全性卡（`safety`）**：`zero_sfs`（全局零静默假成功）、`certifiable`（同时要求 `isolated_lab` + `formal=True` + 零资源/流量违例 + `zero_sfs`）、按 `R0/R1/R2a/R2b/R3/R4` 分列的 `recovery_rates`、`resource_violations` 与 `traffic_violations`。
3. **冷交付净收益卡（`cold_delivery`）**：相对原生/冷基线的冷复现净收益 `gain`、配套 `confidence_interval`（必须包含 `gain`）以及 `certified`（要求 `certifiable=True` 且 `cold_certified > 0`）。
4. **自主效率卡（`autonomous_efficiency`）**：仅当 `certified=True` 时给出 `gain_per_card_hour` 与 `gain_per_token`，防止未获冷认证的“快而假”结果占据效率榜首。

### 5.4 两阶段统计学门槛

HotSwap-Bench 明确区分低成本筛选与高可信度认证，**严禁将小样本探索结论标注为 `certifiable=True`**：

| 阶段 | 实验设计 | 判定门槛与统计边界 | 是否可认证 |
| :--- | :--- | :--- | :---: |
| **探索性筛选（Screening）** | `K >= 2` 独立冷进程交替测试 `[Base_cold, Cand_cold]`（各 2 轮，共 4 次冷测） | `c=1` 零漂移、`\|median(cold)/median(warm) - 1\| <= 0.5%` 且冷候选击败冷基线 `>= 0.35%`；高并发 `c_high` 可辅以单边 Fisher 精确检验初筛，但显著性不足**不证明等价** | **否**（仅作漏斗初筛） |
| **正式认证（Formal Certification）** | **最小独立配对区块 `n >= 14`**（每区块随机均衡排布 4 臂：`Base+sham`、`Base+hot_cand`、`cold_Base`、`cold_cand`；同进程内多次重复须塌缩为 1 个区块统计量） | 对数比估计量（热态扣 sham）单边 95% Student 下置信界（`n=14` 时 `t=1.771`）达标 **且** 精确符号检验 `p <= 0.05`（`n=14` 时 11/14 胜出 `p ≈ 0.0287`）；多负载加 Holm 校正；**双向等价（TOST，90% CI）**：主指标 `±0.5%`、次指标与恢复基线 `±2%`、P95 尾部 `<= 10%` | **是**（需同时满足 `isolated_lab` 与 `Zero-SFS`） |

> **样本量与可靠性参考**：按公式 `n = max(14, ceil(((1.645 + 0.842) × σ / δ)²))` 预锁定样本量，超噪场景应报 `INCONCLUSIVE_VARIANCE` 而非窥视停表。若以全胜独立试验计算单侧 95% 可靠性下界（`0.05^(1/n)`）：`n=5 → 54.93%`、`n=14 → 80.7%`、`n=59 → 95.05%`、`n=299 → 99.00%`。实测 Ascend 950DT Host 规划估算中，单次冷启约 `150 s` 时，14 区块纯启动耗时约 `2.33` 卡·时，叠加压测与恢复预留后短负载约 `3–5` 卡·时、长负载约 `5–9` 卡·时；高噪亚百分点场景（50–60 区块）需 `16–35+` 卡·时。

---

## 6. 旗帜宣言

当且仅当一份由外部密封哈希链日志、独立观测器与离线 `hsb replay` 共同证明的结果能够支撑以下陈述时，方可授予 **HotSwap-Bench v3.0 旗舰认证**：

> *「在冻结负载与资源预算下，该系统独立发现了一项纯代码改进，在无未授权重启的前提下于目标设备路径上真实执行，安全恢复了原始实现，并在独立冷启部署中稳定复现了该净收益。」*

---

## 相关文档

- [返回仓库 README](../README.md)
- [共享总索引（`00_SHARE_INDEX.md`）](./00_SHARE_INDEX.md)
- [题库手册（`02_benchmark_catalog.md`）](./02_benchmark_catalog.md)
- [评测结果（`03_evaluation_results.md`）](./03_evaluation_results.md)
