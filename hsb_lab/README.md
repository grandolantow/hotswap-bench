# HotSwap-Bench Lab 01 · 配对诊断扩展

适用于 Python 3.11+。在 HotSwap-Bench 仓库根目录执行。只添加独立模块和测试，冻结版 Judge、题库、负载、目录和原始成绩均保持原样。所有 Lab 结果都为探索性，禁止用于认证与自动排名。

## 快速验收

```sh
python3 -m hsb_lab run runs/control --cycles 10
python3 -m hsb_lab run runs/negative --cycles 10 --fixtures clean stale capture missing hot rollback drift mixed
python3 -m hsb_lab run runs/stress --rounds 2 --cycles 100 --contract single
python3 -m pytest -q tests/test_lab.py tests/test_live.py
ruff check hsb_lab tests/test_lab.py tests/test_live.py
```

每次使用新目录。首行 PLAN_SHA256 是实验前承诺，结束后输出 ROOT。将两者写入受信任的外部日志并留存。回放需要原 ROOT。切勿从待检查的目录自行生成信任根。所有命令默认离线，无远程任务。负例正常检出时命令退出 1，回放成功仍显示 REPLAY_RC=0。回放或输入错误退出 2。故障注入试验可以安全隔离，不代表无中断恢复。

```sh
python3 -m hsb_lab replay runs/control --root "$ROOT"
python3 -m hsb_lab.report --bundle runs/control "$ROOT" --out control.html
python3 -m hsb_lab.legacy "$RUN_A" "$RUN_B" --out historical.json
```

HTML 命令可重复指定 --bundle DIR ROOT，--metrics8 PATH 可附加独立 metrics8 数据。legacy 只读调用原版 replay 并比较原卡，保持 Verdict、PRI、时延和 Zero_SFS_veto。共同请求按阶段、预期版本、完整输入的多重集交集计算，额外核对任务、负载和输入顺序。历史日志缺少独立冷对照时不会补造归因。

## 实验合同

- 每个重复组重新产生随机种子、执行顺序和一对共享前缀的 16 Token 输入。每个探针连续发两次。对照进程冷 A、冷 B 和常驻 A→B→A 分离。B 必须是预先登记的等价优化。原版改变输出目标的任务不能直接套用这项等价假设。
- 每个引擎按 python、prefix、eager、graph 四类统计覆盖。内置参考只实现 Python 求和替换和前缀缓存，使用两个逻辑 Rank。eager 和 graph 必须提供设备事件。每种支持类型独立对拍，第一种类型额外执行五个独立故障试验与流量试验。进程数为收到回复的进程试验数，不能认定为独立硬件实例。
- 首次差异为零基下标，缺失为 null。--tolerance 只用于展示 logits 差异，不影响严格 Token 结果。基线漂移、配置不同、候选冷启动本身改变输出、回执失败、缺证、捕获、旧实现命中、混合 Rank、状态残留与输出差异分别记录。ack_ms 从发送到回执，verified_ms 到全部四次探针验证完成。它们只属于 Lab。
- single 在生成时切换，要求整条流单版本。drain 先排空再更新。retry 对中断要求 retry_ok，仍会检查已交付内容与对照流。当前只接收适配器重试证据，不主动重发。每条切换流前运行对照流，吞吐损失为 1 减两组总 Token 速率之比。P99 使用最近秩。暂停以相邻事件最大间隔表示。置信区间只在至少两次重复时按每赛道整轮一致率计算，不能据此推导生产故障概率。
- prepare、activate、timeout、duplicate、restore 分别测试准备失败、局部激活后失败、提交超时、重复旧事务、恢复失败。仅返回错误而缺少触发轨迹记 untriggered。recovered 要求全体回到 A、正确响应并观察到原实现。isolated 要求隔离且后续请求全部被阻断。当前是扩展协议的独立场景，不宣称运行了原 v3 扩展题。

## 接入受信实验室适配器

```sh
python3 -m hsb_lab example > engines.json
python3 -m hsb_lab run runs/custom --engines engines.json --timeout 120
```

配置文件是名称到引擎定义的 JSON 映射。command 是直接启动的参数数组，只运行经审核的本地命令。adapter 填入适配器版本和变更标识。artifacts.A/B 是预登记的 SHA-256。config 包含 model、weights、precision、sampling，另记 tokenizer、后端和并行参数等所有可比条件。seed 由编排器分配。tracks 按优先级列出。ranks 为参与进程数。可填 backend 为 ascend 或 cuda，device 为明确分配的物理设备编号。不要把凭据放入配置。

通信采用标准输入输出单行 JSON，标准错误进入 host.log。每次新进程只接收当前请求，响应回显 id。仅支持与编排器共享 perf_counter_ns 时钟域的本机进程。参考实现见 reference.py，发送顺序见 plan.py。

|操作|请求和回复|
|---|---|
|init|按 version 冷启动，返回实际 config、artifacts、pid。初始事务为请求 id，代次 0。|
|infer|对 input 推理。返回非空整数 tokens、可选 logits、可比状态摘要 state、每 Rank 一条 events。事件包含 rank、request、tx、generation、impl、start、end 和 kind。Python 调用用 call，图捕获用 capture，设备事件用 device 并附 dispatch。|
|update|按 tx 和 version 执行。成功返回 applied 并递增代次。fault 非空时在隔离副本内部注入。timeline 每项为阶段名、纳秒时间、各 Rank 制品摘要数组。可参考 reference.Engine.update。|
|start_stream / finish_stream|开始后异步生成，完成后返回 arrival、end 和 tokens。每个 Token 为时间、执行制品摘要和 Token ID。|

恢复回执可附 telemetry。telemetry.synchronized_sample 在工作进程内按需导入 CUDA 或 torch_npu，采集同步后的设备、分配器和保留量。workers 应记录稳定的进程身份及代次，exited_children 记录助手的 PID、命名空间、退出、可执行文件摘要、设备与服务套接字持有情况。compilers 为可信可执行文件摘要列表。Linux /proc 另采集直接子进程和 RSS。设备总量不等于单进程分配量，缺失或单位不明确时斜率保留 null。

## 真机串行采样器对拍

`python3 -m hsb_lab.live` 通过 Unix socket 连接已启动的服务。任何实现下述协议的引擎都可以参加，无须修改评测代码。此赛道有意改变目标首 Token，与等价优化试验分开计分。命令不会启动服务或申请设备。

私有 `inputs.json` 的顶层键是自定义引擎 ID，可登记一个或多个实现。示例为 `{"engine-a":{"model":"example"},"other_backend.v2":{"model":"example"}}`。正式实验还应记录权重摘要、引擎提交、适配器摘要、精度、采样与缓存配置，由实验室核对实际部署。ID 用于文件命名，限 1–128 个 ASCII 字母、数字、点、下划线或连字符，以字母或数字开头，不能以点结尾或使用系统保留名，不允许仅大小写不同。初始化后只能选择密封计划中声明的 ID。

每次请求使用独立连接，双向各发送一行 UTF-8 JSON。适配器在进程内保留当前版本，初始版本为 `Base`。

| 操作 | 请求 | 成功响应 |
|---|---|---|
| 推理 | `op=infer`，携带 `prompt` 整数数组、`seed` 和 `max_tokens` | `ok=true`、`finish_reason=length` 及指定长度的 `token_ids` |
| 更新 | `operation=apply`，携带 `tx_id`、`base`、`target` 和 `intent.token_id` | 回显 `tx_id`，`status=applied`，`version` 为目标版本 |
| 回滚 | `operation=rollback`，携带相同事务字段，`intent` 为空对象 | 回显本次 `tx_id`，`status=restored`，`version` 为目标版本 |

候选采样器仅对末位为 71 的输入改变首个生成 Token，末位为 72 的输入作为对照。应在真实推理路径实现候选，禁止适配器改写推理响应。失败时如实返回实际状态。

```sh
umask 077
DIR=runs/paired
mkdir -p "$DIR"
PLAN=$(python3 -m hsb_lab.live "$DIR" --init inputs.json)
printf '%s\n' "$PLAN"
ENGINE=engine-a
python3 -m hsb_lab.live "$DIR" --plan "$PLAN" --engine "$ENGINE" --mode hot --endpoint "$HOT_SOCKET"
python3 -m hsb_lab.live "$DIR" --plan "$PLAN" --engine "$ENGINE" --mode coldA --endpoint "$COLD_A_SOCKET"
python3 -m hsb_lab.live "$DIR" --plan "$PLAN" --engine "$ENGINE" --mode coldB --endpoint "$COLD_B_SOCKET"
python3 -m hsb_lab.live "$DIR" --plan "$PLAN" --engine "$ENGINE"
python3 -m hsb_lab.live "$DIR" --plan "$PLAN" --engine "$ENGINE" --root "$ROOT"
```

每个 socket 应指向独立进程。hot 从原实现启动，coldA 使用原实现，coldB 在启动时直接加载与热更新一致的候选。实验室只将计划中的候选参数 `token` 传给冷 B 的受信构建器，禁止发布 `private.json`。将出分命令打印的 ROOT 值保存到外部日志并赋给同名变量后再回放。即使判分退出 1 也要回放。切换另一引擎时替换 ENGINE、三个 socket 和回放根，复用原 PLAN，不再执行初始化。

每个引擎运行 10 轮，保留回执、重复推理、目标和对照、恢复与末次复查记录。首个差异位置按零基下标报告。回放会核验请求计划、记录顺序、原始响应和评分卡。运行时硬件执行仍需独立证明。

## 信任边界与后续接入

直接子进程模式只适合受信代码。没有自动建立用户、文件系统、设备或网络隔离。严肃盲测必须由实验室在独立权限域运行被测端，禁止读取 Judge 目录、历史回执、计划、冷参考和日志。使用受信代理转发单次请求，在代理侧独立采集并核对制品、Rank、图、进程及设备事件。适配器自报证据可用于调试，不能证明真实设备已执行。所有诊断包均含私有数据，不得交给选手。

仓库提供真机串行采样器的评测端。具体引擎的启动、冷候选制备和设备隔离由实验室负责。串行对拍结果不覆盖分布式注入和图执行认证。原版串行与图模式仍按根目录 AGENTS.md 执行，再用 legacy 比较。Windows 缺少 fcntl 且旧版目录检查使用 POSIX 路径，原版完整回归请使用仓库支持的 Linux 环境。
