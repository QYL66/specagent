# SpecAgent 的上游与改动

历史 `763254a:OPEN_SOURCE.md` 明确通用 Agent、RAG、会话和管理后台沿用 Ragent。核对了最初基线 `896390dc0668fb175dd054bc7a49f2fabf59bec4` 和后续引入上下文裁剪的 `d3b541916e93b3d710c8f174e62fc926940b57a2`。重点文件由两份 Git 树取出，归一化 Java 包名、空白和格式后人工复核结构差异。相似度只用于导航。[Ragent 基线](https://github.com/nageoffer/ragent/tree/896390dc0668fb175dd054bc7a49f2fabf59bec4) · [上下文裁剪参考](https://github.com/nageoffer/ragent/tree/d3b541916e93b3d710c8f174e62fc926940b57a2)

| 归属 | 文件或历史证据 | 判断 |
| --- | --- | --- |
| 继承 | `AgentChatServiceImpl`、`AgentStreamEventBridge`、`AgentMemoryRepository`、`SkillLoadTool`、`FusionPostProcessor` | AgentScope ReAct、通用 SSE 和会话、记忆、动态 Skill 装载与 RRF 融合沿用对应上游能力。 |
| 适配 | `AgentContextTrimmer`、商城与知识库共用工作台、本机配置 | 裁剪来自有对应快照的上游实现，工作台、部署和业务入口针对商城场景集成。 |
| 项目内实质新增 | `StoreCatalog`、`StoreTools`、`resources/store-catalog`、`specagent_seed.sql`、`PgKeywordRetrieverService`、`search-pg.sql`、商城评测脚本 | 增加只读商品目录、兼容及售后工具、两份充电 Skill 内容、PostgreSQL 词法检索通道和评测资产。 |
| 本次未提交 | `StorePairMentions`、`StorefrontAnswerPolicy`、`AgentToolExecutionFacts`、`McpToolProxy`、`AgentBlock`、`agentTimeline.ts` | 在复制过来的上一轮引用改动上，补齐会话参数约束、结构化配对证据、SSE 发出前的保护以及可审计测试。 |
| 尚待作者确认 | 哪些功能由个人设计、实现或者参与 | 文件和历史确认工程来源，面试时的个人负责范围由作者确认。 |

保留适用源码版权声明和 Apache-2.0 许可。商城资料来自中国大陆站公开页面，目录记录来源和核对日期。[许可证](../LICENSE) · [目录出处](../resources/store-catalog/sources.json) · [本次复验](verification.md)

[公开验收汇总](release-verification-20261216.json)。详细实测结果按相应报告的章节列出。
