# 双窗口演示

整个演示使用一张合成订单。在仓库根目录用 Python 3.10+ 执行。自动流程方便重放受控的在途改期，手动流程适合观察两个员工如何共享同一承诺。

## 自动跑完整个过程

```sh
python demo.py --data runs/demo-01
```

查看 `runs/demo-01/verdict.json`。采购最初给出暂估时任务继续等待；真正确认后触发一次请求。演示在模型首段内容抵达中央接收器时暂停，让采购改期，然后解除暂停。旧尝试记作 `obsolete`，新尝试记作 `published`。后面的再次改期产生带 `replaces` 的更正。参考后端摘取证据文本，Qwen 路径则使用模型真实生成的文字。

[订单回放](replay.html)可以直接在下载后的仓库里用浏览器打开。用左右方向键或按钮切换步骤，点「载入本次结果」可打开自己生成的 `verdict.json`。文件只在浏览器内存里读取。

## 手动操作一张新工单

**中央服务**　在第一个终端启动并保持运行。两个员工窗口都在本机。

```sh
python office.py serve --data runs/manual-01
```

**销售**　在第二个终端留下任务。

```sh
python office.py --port 8761 ask O7 "采购确认交期后告诉我" --topics eta --require-confirmation eta=procurement --id sales-01
python office.py --port 8761 inbox
```

此时信箱为空。采购还没有提交约定的确认。

**采购**　在第三个终端确认首个交期。

```sh
python office.py --port 8762 say O7 "已确认 2026-12-07" --topic eta --expected 0 --confirm --id buy-01
```

命令返回本次写入的 `event` 编号。销售再次运行 `inbox`，待工作线程完成后便能读到第一封信。现在由采购修改交期。下例中的 `1` 是这个全新手动数据库的首个事件编号。若你已做其他写入，填写自己刚取得的编号。

```sh
python office.py --port 8762 say O7 "改期并确认 2026-12-11" --topic eta --expected 1 --confirm --id buy-02
python office.py --port 8761 inbox
```

销售将能读到原答复和更正，更正的 `replaces` 指向原答复的 `id`。读信是异步的，生成完成前可稍后再读。再以相同 ID 和内容提交采购命令，可取回原回执。回到中央终端按 Ctrl+C，沿用原目录重启即可继续查看信件。

## 软件回归与高关联任务

```sh
python -m unittest -v test_office test_blackwell test_prefix
python verify_concurrency.py . runs/concurrency-01
```

并发夹具有 2、4、8 个在途任务，分别令零个、一半、全部任务依赖同一主题。它用确定性参考生成器检查重算范围，结果写到 `runs/concurrency-01/result.json`。正式模型的同题对照和设备配置见 [Blackwell 部署](blackwell.md)。
