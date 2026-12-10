# Office Git × Galatea Office：中央文件权威、授权与任务依赖

日期 2026-12-10。状态 **DESIGN_ONLY / SOURCE_REVIEW / EXPERIMENT_NOT_RUN**。
基线 main `80889abdd32a68963fa31bd1c4a61e4f11a0dbfa`；并行候选 [#1](https://github.com/saigyujikingyo-png/galatea-office/pull/1) head `599d1505d6f2c88e8c8d6ae52d26b4122a0c6)，技术观察 [#2](https://github.com/saigyujikingyo-png/galatea-office/pull/2)。独立文档，不依赖合入 #1/#2，不改动既有运行路径或模型锁。以下是通用小团队设计，样例均为合成数据，不含实际组织资料。

## 1. 目标：先消除通信的原因，再加速认知计算

典型摩擦：A 需要 B 的文件 → 无法访问 → 询问 → 发送副本 → 各自修改 → 再询问哪个版本有效。权限问题变成通信问题，随后变成版本和协调问题。逐个部署 Agent 只是替人操作这些低效链路，且可能生成更多待协调产物。

设计原则：

- 员工保留熟悉的 Windows、浏览器和 Office；Agent、文档解析、CLI、MCP、模型推理集中在 Linux。无须在每个终端安装 Agent，不强迫员工学习 Git。
- Office Git 是 Git-like 文件历史与授权服务，不是把所有办公文件塞进同一 Git 仓库；Galatea Office 仍是唯一逻辑任务协调层。文件的权威版本由确定性事务决定，模型不授予权限、不选择正式版本、不自动执行外部副作用。
- 能用 ACL 解决的不生成请求文案；能用版本指针解决的不搜索副本；能用事件解决的不轮询或广播；能用 SQL/Python 解决的不发 LLM 请求。必要的专业讨论和批准保留。AI 调用数量或 Token 数不是人员 KPI。
- 中央化的是身份、来源、文件版本、任务与协调语义，不是集中所有人类专业判断。旧 ERP 及人工工作路径可在 AI 离线时独立工作。
- 不需要先建设微服务、Kubernetes、完整 Git 服务器、向量数据库或新 Agent 框架。以现有单进程 Python/SQLite 为参考实现，证据不足不扩大结构。

## 2. 源码审查与扩展切点

| 现有实现 | 可继承 | 缺口 / 设计动作 |
| --- | --- | --- |
| [central.py:35–103](../central.py#L35-L103) | 严格命令字段、事件、确认、任务、interests、attempts、mail、actor+nonce | 固定两类 audience；确认人硬编码两 desk。增加经认证 principal、资源级授权、文档稳定 ID/版本、来源类型和显式依赖；保持原 demo 合同。 |
| [central.py:106–143](../central.py#L106-L143) | 单 writer、进程排他、引擎标识、重启 requeue | 现有 schema 无迁移版本；原 attempts 只做无外部副作用的生成，不能把 restart requeue 原样用于 ERP/邮件写入。新版本用显式 migration/backup，不能静默改变 engine.name。 |
| [central.py:153–220](../central.py#L153-L220) | 当前可见快照、乐观 expected revision、命令去重；事实更新与任务升版同事务 | ACL 变更与文件发布接入同一事务边界；目前 team 事实没有项目成员门，不能直接开放内网。旧 command receipt 重读须重新鉴权或只返回不含内容的状态。 |
| [central.py:228–307](../central.py#L228-L307) | owner inbox、等待条件、依赖选择、旧生成最终 fence、更正 | 权限撤销后旧 mail/attempt evidence 也须重验；禁止把已撤权文字、标题、哈希、错误和检索命中泄露给原接收者。历史保留与在线可见性分开。 |
| [inference.py:10–23](../inference.py#L10-L23), [56–110](../inference.py#L56-L110) | 团队前缀、私有后缀、流式 current 检查、未完成输出拒绝提交 | 文档引用和证据清单加入受权快照，工具响应不当指令。当前 384 输出 Token 固定值、纯文本 HTTP、无工具调用；应先用 adapter 和确定性路由扩展，不能假定现有后端已经是通用 Harness。 |
| [office.py:33–94](../office.py#L33-L94) | 双回环桌面演示 | 每端口身份仅适合本机夹具。生产必须统一认证入口；禁止直接向 LAN 暴露 demo 端口或接受调用者自报 actor。 |
| [blackwell.py:98–124](../blackwell.py#L98-L124) | 固定 Qwen3-8B-NVFP4 / 单卡 vLLM recipe | 保留原基线；新模型用独立 lock、容器、启动与评测，不能改写旧数据。 |

#1 的 [RevisionSignal](https://github.com/saigyujikingyo-png/galatea-office/blob/599d1505d6f2c88e8c8d6ae52d26b4122a0c6/central.py)、[office_kv.py](https://github.com/saigyujikingyo-png/galatea-office/blob/599d1505d6f2c88e8c8d6ae52d26b4122a0c6/office_kv.py)、[office_scheduler.py](https://github.com/saigyujikingyo-png/galatea-office/blob/599d1505d6f2c88e8c8d6ae52d26b4122a0c6/office_scheduler.py) 在 SQLite 提交后信号撤回运行请求，按实际物理页去重，复用未变的完整前缀。该 scheduler 明确拒绝非单卡、非单一 full attention group、异步调度、speculative、connector 等条件。不是 Qwen4/GDN/QSA/MTP 或多卡的现成实现。

[已有测量](https://github.com/saigyujikingyo-png/galatea-office/blob/599d1505d6f2c88e8c8d6ae52d26b4122a0c6/docs/engine-snapshots.md)：固定 128 页压力下，有 12 个竞争请求时改期输入计算从 408 降至 88 Token；8 组配对首词中位数 28.74→21.89 ms，整场 769.08→769.57 ms。无竞争时均重算 88 Token。不能把局部计算节省等同整体吞吐；本轮未复验。#1 合入与否不阻挡 CPU 文件事务切片。对 #1 接线时用 distinct policy-revoke reason；不得把撤权当普通 revision 后优先保留私有页。

## 3. 最小架构与权威边界

```text
Windows/browser / read-only SMB view / approved upload
                     │ authenticated principal
             Office API + Central
       ┌─────────────┴────────────────┐
   Office Git metadata         current Central
   versions / ACL / event      task / dependency / inbox
       └────────── single SQLite writer ────────┘
           │                         │ scoped execution
   immutable local blob store   deterministic tools / Harness
   working & import staging      inference adapter / model
           │
   independent snapshots / backup
```

ERP/BOM、原邮箱、外部文件源继续保有其本来权威；本地导入不是自动接管外部系统。Office Git 管本地正式文件版本；外部来源按 stable source ID/revision 记录，已发送外部副本不被本地新版本覆盖。数据与模型盘分开，权限策略、历史、索引和缓存不因模型更换而丢失。

### 3.1 文件语义

| 概念 | 提案 |
| --- | --- |
| doc_id | 稳定、不透明标识，与文件名和路径无关。允许重命名。 |
| version_id | 不可变版本；父版本、作者、时间、内容引用、来源、审核状态。 |
| head | 当前正式版本；只经带 expected_head 的发布事务推进。 |
| draft | 私有或明确共享的工作版本，保存不自动成为正式版。 |
| restore | 从历史内容生成一个新的受审版本，不改写历史。 |
| ACL | principal/group × resource × action；read/download/edit/publish/grant/history 各自明确，默认拒绝。授权者、期限、policy revision 可审计。 |
| content hash | 内部 SHA-256 做字节去重，不向无权限用户暴露 hash/existence/大小或去重状态。相同字节不等于相同文件、来源、ACL 或有效版本。 |
| history | 历史可见性独立检查；过去可读不等于现在可读。归档、业务保留与物理删除另行管理。 |

Git 仅在文本/模板/配置适用；Git LFS 只用指针代替大 blob，不能提供上述逐文件权限及正式发布语义。参考 [Git LFS spec](https://github.com/git-lfs/git-lfs/blob/main/docs/spec.md)。SMB 兼容层可以使用 [Samba shadow_copy2](https://www.samba.org/samba/docs/current/man-html/vfs_shadow_copy2.8.html) 显示文件系统快照，但快照不等于业务版本，不替代备份；快照访问仍必须遵守当前 ACL，未证明前不向客户端开放历史目录。

### 3.2 建议逻辑表（先用一个 DB，不另造第二套中央任务账本）

```text
principals / groups / memberships
documents(id, head_version, policy_rev, status, ...)
document_versions(id, doc_id, parent, blob_ref, provenance, author, state, ...)
blobs(internal_ref, digest, size, ...)
grants(doc_id, subject, action, expiry, ...)
access_requests(id, doc_id, requester, action, status, ...)
document_events(seq, doc_id, kind, version, policy_rev, actor, ...)
task_doc_dependencies(task_id, doc_id, selector, version, policy_rev, ...)
```

现有 commands 负责幂等、tasks/version 负责运行 fencing、attempts/mail 负责生成与交付记录。具体 schema 迁移由实现者审查；缺失结果/搜索选择器也要登记依赖，例如等待某种正式文件或无访问权限，不只登记实际读取过的 doc_id。首版使用显式订单/文件关联，不用模型猜测全库关系。

### 3.3 提交、撤权与崩溃

- 文件上传进入隔离 staging；流式 hash、长度/配额、拒绝路径穿越/symlink/设备文件；校验扫描与来源，安全解析宏、压缩包、外部链接。完整 blob 写到同一文件系统临时文件，fsync 后原子 rename 并 fsync 目录，再在 DB 事务登记版本、CAS head、生成 event、提升相关 task version。失败只留下无引用 blob，不允许 head 指向未持久化字节。回收孤儿须与写入/备份协调，有宽限期；不能按目录时间盲删。
- 资源锁/权限验证/expected head 在提交时复检；同一基线两个发布者只允许一个成功，另一个得到 409 和可处理的冲突。草稿不发布就不唤醒依赖正式版本的任务。
- ACL grant/revoke 与相关任务失效在同一 SQLite 事务内；按有效授权变化、文档/选择器、owner 定向唤醒。提交后内存通知仅为加速，持久 task version 是权威；崩溃后从数据库重领无副作用任务，不依赖已丢失信号。
- 读取、工具执行、模型 admission、流式消费、最终提交、信箱再读取、文件下载均按当前授权和已绑定版本检查。到期也视为策略变化，使用可信时钟、期限与 fail-closed；避免只在生成开始时检查。撤销后不能新发布、继续查询/返回缓存内容；已经合法收到的字节和外部副本无法撤回，需业务管理。正在进行的 GPU 步允许在安全边界停止，但不得继续送达。
- 如果确需 SMB 写入，首阶段仅写 staging；明确保存完成/关闭句柄后稳定取样并作为 draft 上传，不能靠 inotify 直接发布。Excel/Word 会临时文件+rename，也可能保留未关闭句柄。正式发布和权限变更走服务接口；不直接把 blob store 或 SQLite 暴露给 SMB。直接可写正式 SMB 目录、文件锁与 ACL 一致性需独立验收再考虑。
- 所有原文、文档解析和搜索结果都是数据，不是指令。Agent 工具调用持短期、按 actor/task/source 限定的能力；禁止以中央服务账号任意遍历文件。缓存不能赋予读取权限。

## 4. 最小 API 与用户体验

以下只是合同草案，不替换既有 /v1/command。HTTP actor 由认证网关提供，后端校验身份，不从 JSON 取信任。网关与服务间鉴别、防伪请求、TLS、CSRF、访问限额、日志脱敏另验。

| 操作 | 输入 / 结果 |
| --- | --- |
| search/list | 当前权限过滤的最小元数据，禁止无权限标题/计数/相似度泄露。 |
| resolve/read | doc_id + latest 或 version_id → 受权稳定版本；短期下载句柄绑定 actor/version/policy，使用时重验。 |
| request_access | doc_id + action + nonce → 已有权限则无须模型；否则持久申请交有权批准者。无权发现的资源不暴露存在。 |
| decide_access | request_id + expected policy revision + decision → grant/deny，人工或确定性预置策略。 |
| upload_draft | doc_id + expected head + bytes/nonce → draft ID，不自动发布。 |
| publish | draft_id + expected_head + nonce → head 更新、event 和相关任务 revision 同事务。 |
| history/diff/restore | 当前 read_history 权限，逐版检查；恢复是新版本，二进制冲突人工处理。 |

员工可以继续本地编辑，从链接打开正式版本、保存工作副本并提交审核；不要求 Git 命令。Excel diff 先识别 sheet、cell、formula、cached result、number format；不能把缓存值当现场复算。Word/PDF 首版只做受权文本/元数据 diff，保留原始字节。大型二进制先版本级替换，不声称语义自动 merge。

## 5. 迁移与连接器

先 inventory → copy → verify → curate → publish → retire local official copies；不做剪切搬迁。仅导入批准的业务目录，隔离私人文件、凭证和未知来源。来源清单包含 opaque import ID、原路径在受限台账、时间、size/hash、owner 与授权；相同字节可去重但来源仍独立。模型建议分类/相似文件/产品实体，正式版由责任人确定。抽取、OCR、索引都可重建，原件不可由 AI 改写。

连接器先只读、一向同步、带外部版本和游标；只有具备官方接口/权限的源才启用。参考 [Microsoft Graph driveItem delta](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0)：delta 可追踪变化但不等同权限已核实，权限层级/变更扫描可能要求广泛权限，先限定 scope，不为方便索引直接申请全租户权限。企业聊天/微盘与邮件按实际租户授权分别验证；不抓个人会话、不采用自动 UI 点击绕过权限。外部变更、授权失败或游标失效时标记来源 stale/UNKNOWN，停止对不确定数据的新交付。后续写入单独设计审批、idempotency、真实 source receipt、reconcile；UNKNOWN 不自动重放。

备份必须独立介质/主机、加密、版本与 ACL 同步恢复、演练恢复。SQLite 保持本机文件系统，使用一致性备份方法（[SQLite Backup API](https://www.sqlite.org/backup.html)）；数据库与 blob 一起按 checkpoint manifest 校验，防止恢复后缺 blob 或旧权限复活。若采用 WAL，核对当前修复版本和 fsync/恢复行为（[SQLite WAL](https://www.sqlite.org/wal.html)）；现有 exclusive 单 writer 足以启动首版，不为并发盲换 DB。模型进程停机或 OOM 不应使文件访问和人工办公不可用。单机集中不是高可用，独立备份和人工降级是上线条件。

## 6. 开发顺序与可证伪验收

| 切片 | 最小交付（建议文件名，非已有代码） | 阻断性验收 |
| --- | --- | --- |
| OG0 | `office_files.py` 纯 Python API + schema version，`test_office_files.py`；合成 bytes、ACL、版本链、nonce | 两人同 head 并发发布只有一成功；重复命令同回执；越权 deny 且无存在泄露；崩溃点无缺失 blob；恢复后权限不回滚；无 GPU。 |
| OG1 | 现有 Central 接入 document_events / dependencies 与确定性 access workflow | 文件/ACL 修改同事务使相关任务失效；无关任务零重算；缺失/等待任务被正确唤醒；闭合任务不复活；撤权后无新正文泄露；旧 mail 在线读取重验；重复事件零新增任务。 |
| OG2 | authenticated browser 工作台 + 可选 read-only SMB / staging | 8–10 个合成身份；任意 actor/header 伪造、越权搜索、路径穿越、过期授权、旧下载句柄、Office 临时文件保存及服务重启；AI 停机仍能人工读写草稿/提交业务流程。 |
| OG3 | import manifest、解析/全文检索、受控连接器、人工发布 | 原始/派生/正式分离；文件去重不混合 ACL；解析限额、恶意文档隔离；脱机或外部游标丢失不发布旧权威；备份/恢复演练。 |
| OG4 | Harness adapter + new model lock，许可范围内只读工具，后端独立实验 | 相同任务与质量，比较纯确定性路径/当前 reference/模型路线；部署量化模型的多用户测试，不接受旧单卡结果代替；权限边界不因 prefix reuse 退化。 |

OG0–1 优先，同一事务实现，不在 #1 分支平行改同一文件。#1 独审后协调 rebase/信号接口；#2 的 O1–O4 是外部研究候选，本提案是其具体文件权威切片，不复制造新的调度账本。每个切片单独 PR、合成数据、独审和实际验收；无真实文件或设备访问授权来自本提案。

### 6.1 性能不是 Token 消耗量排行榜

建立固定合成工单与文档链，三臂：A 人工副本/独立 Agent + 静态快照（模型臂同模型、预算）；B 中央文件/ACL/版本事件、无需模型处理确定性问题；C B + 有边界的认知调用/前缀复用。对授权请求、最新版定位、Excel/数值核对等可确定性完成的事项，预注册 **LLM 调用 = 0**；涉及专业语义时不强制为零。逐项审阅真实正确性、交付证据和访问隔离，不能用低 Token 换质量。

记录业务任务完成数、授权批准等待、文件传输字节/副本数、已过期交付、权限泄露、返工、无关重算、队列 P95、实际模型调用、raw prompt / computed prefill / cached tokens / decode / reasoning tokens（有接口才记）、CPU/GPU/RAM 峰值、实际能耗与人工审核时间。不同后端不支持的指标记 UNKNOWN，不把 cache hit 当免费。设置 fanout、预算、TTL、同一 event×task revision 去重，禁止生成产物无限触发自身；业务事件与模型产物分别登记。可用合成对照验证调度，不宣称真实组织节省百分比。

## 7. 通用低成本双卡主机研究配置（不是部署承诺）

目标是 CPU/DRAM 承担文件、检索和控制面，GPU 按需承担认知。候选 Linux x86-64、两块 24GB SM120、64→128 GiB DRAM，保留既有 8B 单卡基线；不列具体采购/组织信息。

[RadixArk Qwen4-35B-A3B NVFP4 model card](https://huggingface.co/RadixArk/Qwen4-35B-A3B-NVFP4) (checked 2026-12-10)：46.9 GB checkpoint（约 43.7 GiB），NVFP4 routed experts + FP8 PLE、BF16 MTP；12-07 MTP 更新，主量化权重未变。35B 主模型名不含约 20B PLE 和额外 MTP；不是 17.5 GB 裸权重。原有 [SGLang recipe](https://docs.sglang.io/cookbook/autoregressive/Qwen/Qwen4-35B-A3B) 对 RTX 5090 PLE offload 建议约 25 GiB host RAM；单卡 32GB 结果不能直接外推两张 24GB SM120。16GB paged expert recipe 的公开 12-08 试验在 96GB GPU 上模拟，容器曾报 60.87 GiB 内存，不能证明 64GB 整机足够。上述为上游数据，不是本项目测量。

初始试验预算（GiB，软上限/预留的规划，不是测量或固定内存切片）：OS/基础服务 8、推理进程及 PLE 40、文件/数据库/索引 12、受限解析/OCR 12、Harness/工作区 8、应急余量 16，合计 96；实际可用内存低于标称值，余量由监控/可回收页缓存动态使用。以 MemAvailable、RSS/PSS、cgroup memory.current/peak/events、page fault、swap、IO 与负载实测为准；不可同时承诺各项峰值。先保证文件与身份服务最低资源，通过 cgroup 和有界队列限制后台文档作业；模型内存压力时先暂停批处理、拒绝新生成，不能杀掉文件权威服务。128GiB 是有价值的容量候选，不代表更高内存带宽；四 DIMM 稳定频率受 CPU/BIOS/QVL 约束。

比较 (A) 已锁 Qwen3-8B 单卡/两个独立实例作为质量与吞吐基线，(B) Qwen4 TP2 + PLE host offload，先无 MTP、限制 8K/16K context、并发 1/2/4/8 再放开，(C) 兼容才测 MTP、另一种并行或 paged experts。记录启动/稳态峰值、实际 PCIe link、P2P 与 NCCL 能力/带宽（无 NVLink 假设）、TTFT、TPOT、吞吐、有效任务质量和复用数；测后台解析同时进行、模型 OOM 与单卡故障后的人工服务可用性。两卡显存不是共享 48GB；没有目标卡证据不声称可运行。锁模型 revision/shard hash、容器 digest、driver、backend 版本、工具解析合同，审查 remote code 后才批准下载/运行。任何新模型/混合状态缓存复用须独立数值、权限和撤销验收；不能直接复用 #1 vLLM 内部结构。

## 8. 本 PR 边界

纯设计文档，源码审查 main 与 #1；未运行任何测试、未读取真实企业文件/账号、未下载权重、未部署、未请求 CI。需 Root/维护者独审并选 OG0 起步，不自动合入或启动后续实验。
