# 极询最后一轮验收

基线 `17b59ce`。历史快充 150/150 对应已调优题集及受保护目录路径。本轮正式挑战题另设分母，旧评测入口和报告保留。

## 泛化评测

36 道封存题分为明确配对、缺项、标称与实际功率、改口及代问、售后和路由六组，每组 6 题。32 题使用目录或政策资料，4 题是合成边界，12 道多轮。封存包存放在应用仓库之外。编题和实施由同一人完成，属于开发隔离挑战集。正式题在两版冻结后才进入隔离应用。编题、实现和复核属于同一开发流程，独立人工盲审待做。目录对象和固定表达可与项目已有资料重叠。归一化查重与三元组提示属于文本检查。按历史标注的文档 ID 统计，25/36 至少复用了一个目录或政策对象。新题标注的 10 个配对未命中旧题的标注配对，旧题里的无标签配对仍需人工核对。新题没有命中归一化文本或三元组近似阈值，不等于完全实体隔离。

基线和候选均完成 108 次，共 216 次。运行时逐轮只收到正常用户输入。本方案固定关闭长期记忆，保留同次尝试的会话上下文。冻结清单校验题卡、规则实现、目录、种子提示及技能、模型与隔离服务配置、基线和候选 JAR。任何变化须另建冻结版本。题集、未脱敏会话和所存摘要留在仓库外。

通过 SSE 工具调用 ID 识别程序直接目录路径，同时记录真实工具完成、证据、配对、引用和模型代理调用。工具不可用、缺关键证据或表达有歧义时，保留失败或待复核结果。严重错误包括错配与无证据功率承诺。对跨用户泄露、代问归属和复杂表达还需要人工复核，自动评分无法全面证明这些语义。

## 未参与调试的挑战题正式 A/B

两版使用同一个 DeepSeek Flash 模型入口、同一封存题和隔离配置，各 36 题、每题 3 次、144 个用户回合。按冻结顺序交错运行。计费回执异常和请求数保护曾令批次中止，后续只续跑未完成的单元，保留初次尝试的账和中断记录。以下通过、失败与待复核均按冻结规则报告。

| 指标 | 基线 | 候选 |
| --- | ---: | ---: |
| 通过尝试 | 84/108（77.78%） | 89/108（82.41%） |
| 失败 / 待复核 / 未执行 | 11 / 13 / 0 | 8 / 11 / 0 |
| 至少一次通过的题 | 32/36 | 31/36 |
| 三次全通过的题 | 23/36 | 28/36 |
| 首段可见 P50 / P95 | 2.33 / 10.02 s | 2.24 / 8.80 s |
| 完成 P50 / P95 | 3.70 / 12.19 s | 3.53 / 10.11 s |
| 发出的模型请求 / 完整回执 | 307 / 307 | 317 / 316 |
| 完整回执核算费用 | ¥0.27051636 | ¥0.27930272 |

108 个配对尝试中，候选胜 6、基线胜 3、平 85，另有 14 个包含待复核结果。候选多通过 5 次，仍有 8 次失败。样本仅覆盖这一批新题和运行条件。

| 题型 | 基线通过 / 失败 / 待复核 | 候选通过 / 失败 / 待复核 |
| --- | --- | --- |
| 明确配对 | 18 / 0 / 0 | 18 / 0 / 0 |
| 歧义与缺项 | 13 / 5 / 0 | 12 / 6 / 0 |
| 实际功率与标称 | 18 / 0 / 0 | 18 / 0 / 0 |
| 改口及代问 | 11 / 3 / 4 | 12 / 2 / 4 |
| 售后与知识引用 | 15 / 1 / 2 | 17 / 0 / 1 |
| 路由边界 | 9 / 2 / 7 | 12 / 0 / 6 |

按 144 个用户回合观察，基线与候选均有 33 次程序直接目录核验，这些回合的模型代理调用为 0。模型主动用工具分别 66、74 次，独立知识路径分别 3、1 次，混合路径分别 20、18 次，未观察到工具分别 22、18 次。

两版在同一个往返改口场景的同两个配对回合均错配，保留为失败。基线另有 4 次严重告警，经上下文检查涉及否定承诺、条件询问或无法确认订单。原始自动分数保留，人工判断未回填分数。候选缺项组仍有 6 次失败。缺少配对证据或出处仍进入待复核。此次检视未确认新增的严重错误，评测结果仍保留全部失败和待复核项。长会话的多代摘要机制结果见下一节。

624 次真实请求取得 623 份完整回执，新增已核算费用 ¥0.54981908。此前累计 ¥5.04975664，加本轮已核算费用为 ¥5.59957572，另外为一笔缺回执请求保留 ¥2.02。累计保守计入 **¥7.61957572 / ¥30**。来源为模型代理的供应商响应回执。费用按 Flash 输入、缓存命中与输出计费口径核算。[DeepSeek 官方定价](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)

## 多代摘要

旧摘要模板要求改口时清除与最新状态冲突的旧说法。历史实例兼有旧型号漏出摘要、探针要求冲突两个因素。本轮在现有格式里保留当前对象、首次明确陈述和最近的关键变化及来源，区分纠正、换机、代问、假设和遗忘。代码在摘要超出字符上限、模型失败、运行取消或消息列表已变化时保留原上下文。沿用现有数据库和最近原文切点。已遗失的旧值不会由新摘要凭空恢复。遗忘请求提示摘要省略对应值，仍可见的聊天原文沿用会话逻辑。删除会话时在同一事务中删除该用户该会话的历史摘要和状态，跨会话的长期记忆仍走单独入口。旧版本已经删除会话所遗留的摘要没有做历史清扫。

单测和隔离回放覆盖上下文边界、晚返回、真实 SSE 断开与同会话恢复。使用独立 PostgreSQL 的受控替身分开追问当前设备、首次设备和纠正记录。替身只验证摘要提示和状态传递的机制。真实模型的长会话摘要语义与正常窗口压缩代数仍待专项验证。

## 实测记录

应用、目录、运行句柄、会话删除与摘要相关 Maven 151 项通过，其中 Agent 146 项、MCP HTTP 5 项。离线挑战校验 4 项通过，旧回放入口、15 条评分边界、SSE 采集和目录指纹检查通过。开发题的两轮 SSE 使用同一个会话和不同任务 ID，受控替身调用 2 次，云端调用 0 次。另一次真实客户端断开后，旧回复晚包没有继续写入，同会话恢复成功。

| 摘要路径 | 三条分支实际代数 | 当前对象 | 首次对象 | 更正及重新核验 |
| --- | --- | --- | --- | --- |
| 短前缀无压缩 | 每支 0 | 通过 | 通过 | 通过 |
| 基线 8,000 字符 | 每支 28 | 通过 | 失败 | 失败 |
| 候选 8,000 字符 | 每支 28 | 通过 | 通过 | 通过 |

第 1 代只覆盖首次陈述，还未覆盖纠正。基线从第 2 代起丢失首次值，之后持续 27 代。候选每代保留首次值，覆盖纠正后 27 代都保留当前值。本轮隔离对照合计 366 次替身请求，提供商调用 0。候选首次值分支可见首段 P50/P95 为 54.6/69.1 ms，完成 55.1/69.6 ms，均为受控替身加本地应用耗时。实际摘要成本、真实性能和明确遗忘在真实模型上的语义仍未通过本轮验证。

两个合成账号并发询问各自的代号，分别读到自己的值。同账号另开会话时，替身无法从新会话读到旧代号。通过真实应用删除长会话后，候选三支的 PostgreSQL 摘要行分别从 28 降为 0，基线对照每支仍留 28 行。历史追问、摘要保护和删除测试都使用隔离数据。

较宽的 Maven 试跑在默认沙箱遇到回环连接权限错误，并出现一项已有追踪构建版本断言失败。切到许可的环回运行环境后复验了本次 151 项相关测试。全仓 Maven 结果没有作为本轮已通过项目。

## PowerShell 复跑

在仓库根目录执行。用新目录存放每轮工件，提前构建应用及 MCP JAR。离线步骤使用 Python 标准库，应用回放另需 Docker、requests 和 psycopg。将封存包所在目录设为 `SPECAGENT_EVAL_DIR`。

```powershell
$lab = (Resolve-Path $env:SPECAGENT_EVAL_DIR).Path
$run = Join-Path $lab ([guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $run | Out-Null
python docs/benchmark/verify_challenge.py
python docs/benchmark/verify_replay_contract.py
python docs/benchmark/replay_challenge.py --cards "$lab/challenge.json" --repeats 3 --out "$run/plan"
python docs/benchmark/replay_challenge.py --cards "$lab/development.json" --mode freeze --case DEV-RECAP --out "$run/freeze"
python docs/benchmark/replay_challenge.py --cards "$lab/development.json" --mode smoke --case DEV-RECAP --manifest "$run/freeze/manifest.json" --out "$run/smoke" --capture
python docs/benchmark/replay_challenge.py --cards "$lab/development.json" --mode rescore --observations "$run/smoke/observations.jsonl" --out "$run/rescore"
python docs/benchmark/replay_compaction_history.py --out "$run/compaction.json"
python docs/benchmark/verify_specagent_disconnect.py --out "$run/disconnect.json"
```

正式对照授权后，按实际剩余额度设置两项费用。单价预约覆盖模型重试、摘要和其他实际经过代理的请求。累计达到预算或回执缺失时停止，保留已完成结果。先用 `--case` 做选定单题时，后续整套并非全未见，须在报告单列。

```powershell
# 设置 baselineApp、baselineMcp、totalBudget、amountAlreadySpent，凭据通过环境提供。
python docs/benchmark/replay_challenge.py --cards "$lab/challenge.json" --mode freeze --baseline-app "$baselineApp" --baseline-mcp "$baselineMcp" --repeats 3 --out "$run/formal"
python docs/benchmark/replay_challenge.py --cards "$lab/challenge.json" --mode paid --baseline-app "$baselineApp" --baseline-mcp "$baselineMcp" --manifest "$run/formal/manifest.json" --repeats 3 --budget $totalBudget --spent $amountAlreadySpent --max-calls 900 --out "$run/paid" --capture
```

## 面试材料

[简历候选、介绍、演示与追问](final-interview.md)
