"""InkWeave（合笔）——多模型协同写作工作台 v2.0.0（云端版 Web 应用 + CLI + MCP 服务）。

设计要点见 docs/多模型协同写作平台设计方案.md：
- 共享黑板（产物库 + 消息总线 + 资料库）是唯一事实源
- 消息只传「引用 + 结论 + 差异」，正文不粘贴进消息
- 写作流水线 13 阶段 S0–S12：采 → 思 → 理 → 类 → 范 → 纲 → 写 → 评 ⇄ 修 → 统审 → 交 → 沉
- 资料三色隐私路由：green / amber / red，red 只在本地模型流转
- v0.3 整改：隐私上限由服务端身份决定（--identity cloud|local）；引文四维台账与内控阈值；
  red 降级提案/人工审批/撤销；G2 唯一语义与终止/重跑分支；AI 标识渠道模板；原创性仅作风险信号
- v0.4 / MVP-A 起步：人工导入来源（CSV/JSON/MD frontmatter）、引用追溯链（[E#]→证据→采集卡）、
  单人 Markdown 工作区（vault export/sync，冲突写副本）、declass 与 audit_log 落表、declass CLI 人工审批
- v1.0 成型软件：本地 Web 工作台（保留为 legacy-app：python3 -m inkweave legacy-app，本地 SQLite / mock 流水线）
- v2.0 云端版：python3 -m inkweave app 启动 Web 应用壳；登录、数据表、文件、模型调用都在浏览器侧
  通过 WorkBuddy Cloud Service 官方 SDK 直连（publicConfig 由 /public-config.js 与首页内联注入）；
  数据表 owner-scoped RLS（owner_id = auth.uid()）；免密钥大模型（cloud.llm）
- 三个参与方（DeepSeek Harness / WorkBuddy / 本地 AnythingLLM）通过同一套 MCP 工具面（15 个工具）/ 适配器接入
"""

__version__ = "2.0.0"
