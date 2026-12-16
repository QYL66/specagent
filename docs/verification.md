# SpecAgent 验证与复现

起始版本为 `ba9e9496f2b8a0b84c51ed11cec675778c423273`。本次从隔离副本接续原工作树中 23 项尚未提交的编辑。Java 17.0.18、Maven 3.9.16、Python 3.13.9、Node 24.18.0，Windows 11。新测试未调用计费模型。仓库录制数据、历史评分与保留集分别保留版本和 SHA-256。

## 快速验证与隔离集成

```powershell
python docs/benchmark/check_history.py --out "$env:TEMP/specagent-history-review-v1.json"
mvn.cmd -B -o verify
Push-Location frontend
npm.cmd ci
node --test tests/agent-timeline.check.mjs
npm.cmd run typecheck
npm.cmd run lint
npm.cmd run build
Pop-Location
```

Maven 全量 **906 项，881 通过、25 跳过、0 失败**。启用门槛涉及实库、真实模型、样本路径以及外部工具，CI 使用默认条件。首次构建 Maven 依赖时移除 `-o`。前端 24 项时间线断言、类型检查、ESLint、生产构建通过。首次离线 `npm ci` 缺少 `zwitch` 缓存，本次从同一 lockfile 对应的既有安装复制依赖到隔离副本后运行四项命令。Vite 提示有超过 500 kB 的产物。新 CI 配置尚无远端运行记录。

本轮 Maven 先发现新测试的 ReAct 类型导入位置有误，修正后又暴露 `22.5W` 字面形式未被功率问句识别的问题。补上数字接 `W` 的识别并复查同批用例。前序专项还暴露手机纠正会连带清除已确认的配件，现在修正手机时保留同一会话的配件。原生 PostgreSQL 验证待运行，本机 Docker Linux 引擎停止。

只跑无密钥的专项集成。该命令运行本机 MCP HTTP、两个 Skill 的 ReAct 装载矩阵、SSE 证据输出和权限边界，无须启动使用了真实配置的日常工作台。

```powershell
mvn.cmd -B -o -pl agent,mcp-server -am '-Dtest=StoreSourcesHttpTest,StorefrontSkillMatrixTest,AgentStreamEventBridgeTest,McpToolProxyTest,AgentUserMemoryMiddlewareTest' '-Dsurefire.failIfNoSpecifiedTests=false' test
python docs/benchmark/run_e2e.py --dataset docs/benchmark/holdout_v1.json --unavailable --out "$env:TEMP/specagent-holdout-roster-v1"
python docs/benchmark/make_review_sheet.py --dataset docs/benchmark/holdout_v1.json --out "$env:TEMP/specagent-holdout-review-v1.csv"
```

 [保留集](benchmark/holdout_v1.json)

## 旧版与本次验证

| 口径 | 结果 | 证据 |
| --- | --- | --- |
| 11 月已发布评分，按原分母重算 | 60/60 完成，44/50 事实、36/50 完整引用、35/50 同时通过，4/10 澄清，45/60 工具路径，1/22 快充证据误用 |  |
| 本机 11 月历史录制 | 60 条原回答；题号、状态、首事件类型、三项 SSE 时间和工具记录均与评分表对齐 |  |
| 12 月两份 Skill | 开关 × 记忆开关 × 两份 Skill 共 8 条本地替身回归；开启时实际 `load_skill` 执行并将种子内容送到下一步，关闭时工具未注册；旧设备记忆未进入受保护查询 | [矩阵测试](../agent/src/test/java/io/github/qyl66/specagent/agent/skill/StorefrontSkillMatrixTest.java) |
| 冻结保留集 | 12 题、15 回合，执行前冻结题意、真值和出处；模型实跑与事实、引用人工评分均待完成 | [数据集](benchmark/holdout_v1.json)|

历史录制留在本机归档，只在证据文件输出 SHA 与对照结果。需要用原件复查时，将 `--recording` 指向原 JSONL。管理员改写、禁用或软删除过技能后重新执行种子 SQL，PGlite 验证这些状态仍保留。已有本地 PGlite 时可运行 `node docs/benchmark/verify_skill_seed.mjs <PGlite 的 dist 目录>`。

| 样例 | 旧答暴露的问题 | 本次改动及验证范围 |
| --- | --- | --- |
| CP-10 | 自行把 K90「顶配」解释成同款高存储，旧真值另有预期机型 | 顶配可能指存储或另一款型号，保护路径先澄清。新语义须人工重标，旧的严格工具/事实分不直接改写。 |
| FC-12 | 多次工具调用后仍未确定指定配件记录 | 别名解析兼容口语型号和自带线组合，`22.5W` 这类输入也进入保护；真实工具路由待复测。 |
| AS-03 | 两次知识库检索，没有预期的商城售后政策工具 | 扩展 `store_policy` 工具说明并保留意图目录中的说明合并规则，模型是否选择该工具待复测。 |
| AS-05 | 两次 `store_support` 均失败，回答先建议停充，随后又提供换线试法 | 识别换线失败伴随发烫，SSE 发出前固定安全分支。无证据时也只提示停充并联系售后；检测和复核参考官方资料。[小米充电支持](https://www.mi.com/service/support/charge) |
| CL-01/02 | 明确型号后，回答有外推功率或漏列端口的情况；CL-02 误用系列 33–120 W | 区分端口标称、系列和具体配对。正例使用可核对的合成证据夹具。公开目录快照未见明确配对实测记录。 |
| CL-04/07/09 | 共用账号的历史设备被用作本次配对对象 | 以当前会话的用户消息判定对象，保持缺项追问、纠正、换人等分支；无跨回合真实模型复验。 |

商城导购走 `/agent/v1/chat`，Agent 可以调用目录 MCP 或 `search_knowledge`。独立知识问答页面走 `/rag/v3/chat`，使用原有 RAG SSE 引用链。兼容工具的原有文本和参数仍可消费，配置中名为 `specagent` 的只读商城工具可以接收当前会话输入及提供可信补充证据。MCP `_meta` 另传适用层级、标称输出与可信显示，实际工具来源汇入 SSE 和历史。识别到的快充、异常发烫和顶配歧义回合会在首段可见正文前保护输出，其他回合仍走原有流式路径。引用是否支持具体事实由实际来源核对，自动核对只判断完成、工具路径和 URL 等表面信号。回归还覆盖重复 URL、无来源、工具失败和历史回看。恢复原运行行为时构建原版本，并备份测试实例中的管理员 Skill 状态。本次代码没有新增表或变更列。

## 检索与延迟

30 题、121 分块。历史重排每组 20 候选。裸向量 Recall/MRR 为 48.33% / 0.4483，向量加重排为 70.00% / 0.7667，混合加重排为 86.67% / 0.8833。按历史 RRF 候选顺序回放混合无重排得到 66.67% / 0.7056。本次用同一 Java 查询 SQL 在 PGlite 对 30 题重跑关键词单路，Hit/Recall/MRR 为 60.00% / 45.00% / 0.5222。

本次另用归档的 BGE 512 维模型和 BGE reranker，结合 PGlite 的同批词法候选与内存精确余弦重跑五组，耗时约 101 秒。向量池和融合池都取 20 个，重排输入都为 20 个。关键词候选少于 20 时使用实际返回。结果汇总及类别 Recall@5 如下。

| 配置 | 全部 Recall@5 / MRR@5 | 规格 n=8 | 比较 n=8 | 快充 n=8 | 售后 n=6 |
| --- | --- | ---: | ---: | ---: | ---: |
| 向量 | 48.33% / 0.4483 | 50.0% | 31.25% | 25.0% | 100% |
| 向量加重排 | 70.00% / 0.7667 | 87.5% | 56.25% | 43.75% | 100% |
| 关键词 | 45.00% / 0.5222 | 50.0% | 43.75% | 75.0% | 0% |
| 混合 | 66.67% / 0.7056 | 62.5% | 50.0% | 62.5% | 100% |
| 混合加重排 | 86.67% / 0.8833 | 87.5% | 75.0% | 87.5% | 100% |

与相同候选预算的向量加重排相比，混合加重排使比较题 Recall 增加 18.75 个百分点、快充增加 43.75 个百分点，规格及售后持平。售后关键词单路 6/6 未命中，混合组可从向量路召回对应块。这是固定公开语料下的离线效果。内存余弦与 PostgreSQL-WASM 不构成原生 pgvector 查询性能对照。逐题 CSV 中词法录制组未填伪造的查询时长。

正式应用的默认云向量模型为 `text-embedding-v4`、1536 维，`recall-budget=20`，重排上限 40；实际输入数取决于检索结果。历史与本地 BGE 使用 512 维，重排两组都固定 20。应用 Java RRF、渠道过滤和在线模型未用同一原生 PostgreSQL 池做 Top 5 对照。

旧版记录的首段可见正文，0–1 次工具 n=15，P50/P95 为 1.70/2.98 秒；≥2 次 n=45，5.57/10.16 秒；实际调用 `search_knowledge` 的 n=13，6.73/12.00 秒，题号在证据中。相关性不足以把延迟归因给 MCP 或重排。新采集脚本增加总耗时和按工具次数、问题类型的 P50/P95。已有应用 trace 可以按 task ID 关联模型与工具 spans；后续需要确认实际模型及回退、调用次数、完整 MCP 往返、检索与重排时段及有值的 token 计数。历史 `durationMs` 是工具上报的处理时间。当前没有同配置的端到端延迟优化对照。[现有采集脚本](benchmark/run_e2e.py) · [Agent tracing](../agent/src/main/java/io/github/qyl66/specagent/agent/trace)

要复验原生 PostgreSQL 组，先在专用回环 PostgreSQL 中准备 `store_eval`、`vector`、`pg_trgm`，本地虚拟环境安装相应依赖并预置 BGE 权重，然后运行以下命令。

```powershell
$python = './.venv/Scripts/python.exe'
$models = './models'
& $python docs/benchmark/run_retrieval.py --models $models --keyword-observations docs/verification-evidence/20261215/keyword-only.json --out "$env:TEMP/specagent-offline-rag-v1"
& $python docs/benchmark/run_retrieval.py --sql-only --port 29432
& $python docs/benchmark/run_retrieval.py --models $models --port 29432 --out "$env:TEMP/specagent-native-rag-v1"
$env:STORE_AGENT_TEST_PG_URL = 'jdbc:postgresql://127.0.0.1:29432/store_eval'
mvn.cmd -B -o -pl rag -am '-Dtest=PgHybridRetrievalLiveTest' '-Dsurefire.failIfNoSpecifiedTests=false' test
Remove-Item Env:STORE_AGENT_TEST_PG_URL
```

## 需模型授权的四组实跑

四套等价的一次性应用、目录、索引和配置快照分别设为 Skill 开/关 × 长期记忆开/关，保持模型、回退、工具、采样配置固定。以 Spring Boot 应用参数 `--agent.memory.long-term-enabled=false` 或 `true` 启动，开关后的实际值由 `--record-skill-state` 通过配置接口记录。使用管理后台切换两个技能，或对本实例调用 `POST /api/specagent/agent-skills/{id}/enabled?enabled=false`，开组同理设 `true`。连续两轮共用一条会话，独立问题每题新建账号。开启长期记忆的评测实例使用专用 `specagent_eval` 数据库，可在命令后追加 `--conflicting-memory-pg-port`，通过本机 PostgreSQL 为本次创建的账号预置真实冲突记录。关闭组省略此选项。旧账号复用另跑一个批次，输出目录不同。管理员密码仅在本机输入。

```powershell
$run = Join-Path $env:TEMP 'specagent-skill-on-memory-on-r1'
python docs/benchmark/run_e2e.py --port 29090 --out $run --isolate-users --record-skill-state --conflicting-memory-pg-port 29433 --case CP-10 --case FC-12 --case AS-03 --case AS-05 --case CL-01 --case CL-02 --case CL-04 --case CL-07 --case CL-09
python docs/benchmark/score_e2e.py "$run/e2e_local_raw.jsonl" --case CP-10 --case FC-12 --case AS-03 --case AS-05 --case CL-01 --case CL-02 --case CL-04 --case CL-07 --case CL-09
$holdout = Join-Path $env:TEMP 'specagent-holdout-skill-on-memory-on-r1'
python docs/benchmark/run_e2e.py --port 29090 --out $holdout --dataset docs/benchmark/holdout_v1.json --isolate-users --record-skill-state --conflicting-memory-pg-port 29433
python docs/benchmark/make_review_sheet.py --dataset docs/benchmark/holdout_v1.json --capture "$holdout/e2e_local_raw.jsonl" --out "$holdout/human-review.csv"
```

复跑用新目录和等价快照，评分命令可一次传入多份独立录制。人工评审分别填写事实、缺失字段、功率归属、UI 可点击性和声明能否由出处支撑。保留遗漏、失败和新版退化样例。只有用同一模型配置真实运行两版并复核后，才可计算新版实际通过率及改进幅度。

[公开验收汇总](release-verification-20261216.json)。详细实测结果按相应报告的章节列出。
