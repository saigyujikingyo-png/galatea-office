# Galatea Office

## 十人工作台 Alpha

[中文项目梳理与 Chat 侧 PR 演进](docs/alpha/overview-zh.md) · [运行、备份与恢复](docs/alpha/operations.md) · [验收和实验底稿](docs/alpha/acceptance.md) · [原生引擎审查记录](docs/alpha/review.md)。

用浏览器开一个员工窗口即可创建草稿、审阅、发布、申请权限或订阅交期。变更由同一个 Central 事务结算。要在没有模型的主机上试用，请从[十人合成工作台](docs/alpha/operations.md#ten-person-synthetic-workbench)开始。下文保留原双桌演示和历史单卡实验。企业用双卡 Qwen4 的硬件路径单独验收。

**一个本地模型，两个员工窗口，一份会随事实更新的待办。** 销售可以说「采购确认交期后告诉我」然后关掉窗口。采购改期时，中央服务会找出依赖旧交期的任务，在交付前重算。已经送达的答复则追加一条可追溯的更正。

Galatea Office is a local, single-model runtime for related employee requests. Each task records the facts it used. A change can wake a waiting task or invalidate a draft while the model is still generating.

![交期回放：采购改期，中央撤下过时草稿，销售信箱继续等待核准后的答复。](docs/assets/order-replay.png)

## 先跑一张订单

需要 Python 3.10 或更新版本。参考后端只用标准库，可以从一台没有 GPU 的电脑跑起。在仓库根目录执行下面三行。

```sh
git clone https://github.com/saigyujikingyo-png/galatea-office.git
cd galatea-office
python demo.py --data runs/demo-01
```

演示会开两个回环 HTTP 窗口，在真实的内容接收点插入一次改期，随后重开中央服务。终端打印流程和答复检查，`runs/demo-01/verdict.json` 留下草稿作废、答复、更正和恢复记录。重复演示时换一个新目录。Linux 或 macOS 可用 `python3`。

**看回放**　下载仓库后用浏览器打开 [订单交互回放](docs/replay.html)。页面自带一份 Blackwell 合成工单的演示摘录，也能载入刚生成的 `verdict.json`。

**亲自扮演两位员工**　按[双窗口演示](docs/demo.md)在销售与采购之间传递一张订单。

**接上真模型**　按[Blackwell 部署与复验](docs/blackwell.md)运行固定版本的 Qwen3-8B-NVFP4。

## 引擎里的办公分支

这一版可以把中央服务直接接入 vLLM 的调度循环。采购更新交期后，中央撤下依赖旧日期的销售请求。在同一张 GPU 上，新请求可接过此前已计算的公共前缀，从变化处所在的显存页开始计算。其他员工继续自己的请求。

在合成订单中，改期请求有 408 个输入词元。排在它前面的 12 个其他办公任务把旧前缀挤出普通缓存后，原版需要重算 408 个，新调度器只算 88 个。关闭观测单独计时，同样的竞争条件下，改期到本机宿主返回首词的中位数从 28.74 ms 降到 21.89 ms。缓存充足时，两种调度器的首词中位数均约 23 ms。[引擎原理、逐项数据和启动命令](docs/engine-snapshots.md)

![两种调度器下的 GPU 输入计算量和实测首词耗时。每条细线对应一组配对工单，菱形标示中位数。](docs/assets/engine-snapshots.png)

## 多个窗口怎样协同

| 环节 | 运行时做什么 |
|---|---|
| 写入事实 | 按工单、主题和可见范围保存事件。写入者提交自己看到的上一版本，两人同时修改同一字段时会收到可处理的冲突。 |
| 开始推理 | 从同一个快照选择任务可读的事实，登记来源，公共部分排在个人输入之前。 |
| 生成中发生变化 | 只提升相关任务的版本。在接收流式文本和写入信箱时核对版本，过时草稿重新排队。 |
| 交付与重开 | 答复进入各自的持久信箱。更正引用原信件，等待条件和未完成任务可以跨进程重开。 |

实现分为 [SQLite 事务与调度](central.py)、[模型流式接口](inference.py) 和[员工窗口](office.py)。设计文档说明了提交边界、确认来源、隐私视图和前缀缓存各自负责的工作。[架构与取舍](docs/design.md)

## 一张 Blackwell 卡上的对照

在一张 RTX PRO 4000 Blackwell 上，两位模拟员工使用同一 Qwen3-8B-NVFP4。等两个请求均已返回首段模型文本，再由采购修改交期。六组配对中，十二份初始提示逐一对应。

![左图：按初始快照作答，12 项中 6 项正确、6 项过期；中央更新方案 12 项正确、0 项过期。右图：同一工单换员工命中 448/526 个输入词元，换工单命中 64/526。](docs/assets/blackwell-results.png)

中央方案多发了 **6 次模型请求**，恰好对应 **6 项受影响的任务**。无关任务重算 0 次。前缀缓存来自另一次六请求实验，两轮都按实际输入词元和引擎返回的命中数核对。实验衡量受控条件下的正确性及前缀复用，服务容量与长期表现还需按团队负载测量。[实测方法、数据与重跑命令](docs/blackwell.md)

当前提供同一团队、显式工单和主题、两个本机演示身份。接入员工电脑时，需要用组织现有的身份网关把员工映射到有权读取的项目和信箱。

## 许可

办公运行时和随附工程材料沿用 [Apache License 2.0](LICENSE)。模型和容器由使用者从各自发布方取得，版本与来源见 [第三方组件](THIRD_PARTY.md)。
