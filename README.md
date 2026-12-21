# InkWeave · 合笔 — 小说工坊 v3.1（云端版）

一间**六个 AI 编辑围坐圆桌**的小说编辑部：不是把提示词丢给一个模型等交稿，而是由总编、采风员、灵感师、主笔、责编、润色师**互相接话、挑刺、回应、拍板**，把一本书从一句故事种子一路讨论出来——选题会 → 采风与灵感碰撞 → 创作圣经 → 逐章写作（交稿 → 批注 → 改稿 → 验收 → 润色）→ 三方会审与终审修订 → 付印核验。每一步都看得见谁说了什么、谁被谁说服、稿子被改成了什么样。

- **形态**：云端版 Web 应用壳（`python3 -m inkweave app`，纯标准库；浏览器侧直连 WorkBuddy Cloud Service 官方 SDK）+ 命令行（`demo / import / declass / vault / mcp / legacy-app`）
- **依赖**：Python ≥ 3.10，无第三方包；前端为原生 JS 多文件，无框架、无构建（`node --check` 通过）
- **云服务**：应用 `wbapp_WYDWI4TEt6f8nHfphy0Qlj`（InkWeave 合笔），公开配置在 `inkweave.public.json`（仅 endpoint / publishableKey / oauthRelayBaseUrl，不是密钥）
- **设计文档**：[`docs/多模型协同写作平台设计方案.md`](docs/多模型协同写作平台设计方案.md)（v3.0 实录见附录 B.9，v3.1 修订见附录 B.10）
- **v3.1 更新**：修复弹窗 / 抽屉被页面压住的层叠问题；新增**收纳台**（随手记 / 浏览器剪藏 / 文件 / 笔记软件 / 图片 / 手机与社区六类外部灵感接入，本机解析 TXT/MD/HTML/JSON/CSV/DOCX，图片与长文原件存云端私有存储）；补齐**输入输出**（付印页一键导出 Markdown / 纯文本 / 单文件 HTML / Word `.docx` / 整书备份 `.json`，系统分享，备份恢复为新书）；**保存保证**（书稿本机草稿 + 云端 `chapter_draft` 自动保存、离开提醒、整书备份与顶栏保存状态芯片）。

## 立即启动

```bash
python3 -m inkweave app            # 默认 http://127.0.0.1:8765/
python3 -m inkweave app --port 8766
```

macOS 可双击 `InkWeave.command` 或 `./start.sh`（默认只监听本机；`INKWEAVE_PUBLIC=1` 或 `--host 0.0.0.0` 才对外）。本次交付的本机实例运行于 <http://127.0.0.1:8766/>。

登录方式（登录后项目与资料存在你的云端账户，数据表按 `owner_id = auth.uid()` 的 RLS 隔离）：

| 登录方式 | 说明 |
|---|---|
| 手机号验证码 | 中国大陆 11 位手机号，获取验证码 → 填 6 位码；未注册手机号验证后自动建户 |
| 邮箱验证码 | 任意邮箱，同一邮箱每分钟最多发 1 封 |
| 微信授权 / 使用 WorkBuddy 登录 | 同标签页 OAuth 回调；**需要已发布的 HTTPS 域名**（localhost / 预览地址会被 Relay 拒绝） |

## 六位编辑

| 岗位 | 名字 | 在编辑部里干什么 | 自动分配的模型倾向（可按岗位手动绑定） |
|---|---|---|---|
| 总编 | 墨衡 | 收束争论、定书名与调性、写创作圣经、终审定调与编辑手记 / 腰封；自动模式下代写作者拍板 | DeepSeek / GLM / Qwen / 豆包 / Kimi |
| 采风员 | 闻汐 | 找采风切口、交素材卡（带可信度 / 隐私 / 权利 / 需核实标记）、会后可「再采一批」、终审核查事实风险 | Kimi / 文心 / Qwen / 混元 / GLM |
| 灵感师 | 星野 | 抛故事种子、从素材里找火花（意象 / 母题 / 反转）、给原创性与惊喜度打分 | GLM / 豆包 / 混元 / MiMo / DeepSeek |
| 主笔 | 沈砚 | 选最想写的种子、说怎么写成戏、逐章初稿、按责编意见改稿、回应会审意见 | DeepSeek / Qwen / Kimi / 混元 / 文心 |
| 责编 | 白露 | 逐个挑种子的刺、逐章打分 / 批注 / 必改项 / 验收、终审六维评分（结构·人物·语言·张力·原创·克制） | GLM / 豆包 / Qwen / Kimi / DeepSeek |
| 润色师 | 苏辞 | 不改情节的统稿润色：修节奏、去翻译腔与套话、磨开头与收尾 | 混元 / 文心 / Qwen / GLM / MiMo |

模型分配：`设置` 里可给六个岗位分别绑定云端模型；默认「自动分配」会优先按岗位气质挑**不同**模型（避免整桌一个声音）。

## 一场会怎么开（「圆桌会议」页签）

1. **第一幕 · 选题会**（5 次真实模型调用，轮轮接话）：闻汐提 3 个采风切口 → 星野抛 3 颗故事种子（并点评切口）→ 白露逐条挑刺、排名、指出最要命的一条 → 沈砚选最想写的并给第一个画面 → 墨衡拍板：定种子、起书名、定调。**圆桌拍板模式**下，这里会弹出「需要你拍板」卡片，由你（写作者）选种子或交给总编定。
2. **第二幕 · 采风与灵感**：闻汐交 6–8 张素材卡（直接入库，带 `green/amber/red` 隐私、权利六档、可信度、待核实）→ 星野交 3 颗火花 + 2 个反直觉反转 → **白露泼冷水 → 闻汐回应 / 当场降级 → 沈砚说怎么写成戏**（三次发言互相点名回应）。
3. **第三幕 · 创作圣经**：墨衡收束成主题、调性、章节章程、人物（想要 / 秘密 / 说话方式 / 弧光）、世界规则、母题意象、要避开的坑。
4. **第四幕 · 逐章写作**（每章 5 次调用）：沈砚写初稿（流式，书稿页同步逐字可见）→ 白露审读打分、引原文批注、给必改项 → 沈砚按意见重写 → 白露验收（对比上一轮必改项）→ 苏辞润色统稿。每章产出 v1 初稿 / v2 改稿 / v3 润色稿，全部保留。
5. **第五幕 · 会审与改稿**：白露六维总评（雷达图）+ 星野原创与惊喜度 + 闻汐事实与素材核查 + 沈砚回应 → 自动模式由墨衡定调（可退回再改一轮）；圆桌模式由你拍板「按现稿付印 / 退回主笔再改一轮」。被退回时沈砚逐章「终审修订」，墨衡再定调。
6. **第六幕 · 付印**：编译成书（书名、腰封、目录、编辑手记、各章正文、**采风手记与素材致谢**、待作者核实事项、渠道 AI 标识）→ 确定性核验 → 落 `final` 文档并写回项目状态 / 字数 / 指标。

**会上随时可以插话**：圆桌下方输入框可选「对谁说」或直接 `@白露`；你的话以「写作者」身份进入会议实录，被点名的编辑会看着当前书稿、圣经、素材和最近实录**当场回应**。会议中可随时「停止」，进度已保存，下次点「继续未完成的会」接着开（按幕与章节记录断点）。

**发言规矩**（写进每位编辑的系统提示词）：用第一人称、有锋芒、不写公文腔；必须接住前面同事的话并点名回应；需要结构化产物时先发言、再输出 `<data>{JSON}</data>`（与发言分离；JSON 不合法自动重试一次）；写小说正文时切到单独的「正文模式」系统提示词，不输出解释或代码块。

## 界面

| 页签 / 页面 | 内容 |
|---|---|
| **书桌（首页）** | 六人编辑部座次、开一本新书（种子 / 书名 / 类型 / 章数 / 每章字数 / 自动导播或圆桌拍板 / 补充设定）、书架卡片（封面、状态、进度、字数） |
| **灵感配方铺** | 六套小说配方（雾港悬疑 / 城南志怪 / 近未来思辨 / 雪夜权谋 / 小镇人情 / 晴日日常）：三幕节奏骨架、文字气质、可用的故事种子；「看骨架」与「用此配方开书 →」一键做同款 |
| **圆桌会议** | 阶段轨（六幕）、流式实录（发言气泡 + 交稿 / 裁决事件卡 + 需要你拍板卡片）、对谁说 / 快捷语 / 输入框；右侧编辑部席位（谁在想 / 谁在写）、会上拍板、章节进度、累计 tokens |
| **灵枢画布** | **小说版 liblib.tv 式画布**：节点＝编辑部产物（选题卡 / 采风素材卡 / 灵感火花 / 反转 / 创作圣经 / 各章 / 会审 / 成书），连线＝创作流向（当前阶段与正在工作的编辑所在节点高亮流动）；可拖动节点、平移、滚轮缩放、适配，点击节点开抽屉看内容并跳转到对应页签；布局存本机 localStorage |
| **采风·资料** | 闻汐交回的素材卡与手动录入：类型、隐私徽章（公开 / 内部 / 保密）、权利徽章、可信度、⚠ 需作者核实、标签、引文；图片素材带缩略图（点击灯箱放大）与原件链接；「请闻汐再采一批」「手动添加资料」「⇩ 收纳台 · 接入外部灵感」 |
| **收纳台** | 外部灵感总入口：六块入口卡（随手记 / 浏览器剪藏 / 文件 / 笔记软件 / 图片 / 手机·社区）、可拖到书签栏的「收藏到合笔」书签小工具（任意网页一键 `#/clip?title=&url=&text=` 剪藏）、素材列表（渠道筛选、搜索、详情、删除）、导出素材清单 CSV；导入时统一设隐私 / 权利 / 可信度 / 标签 |
| **书稿** | 章节列表 + 版本 chips（初稿 / 按责编意见改稿 / 润色统稿 / 人工修订）+ 只读正文；编辑在写时显示「● 某正在写第 N 章」；进入「手工修订」即自动保存草稿（本机 localStorage 即刻兜底 + 1.8 秒防抖写云端 `chapter_draft`），顶部草稿横条可「丢弃草稿」，离开页面有未同步提示，「保存为新版本」后清理草稿 |
| **会审** | 责编终审六维雷达图与综合分、总编编辑手记与腰封、白露最亮一句与仍可打磨之处、星野惊喜与遗憾、闻汐需核实与素材提醒、会上拍板记录、逐章批注折叠 |
| **付印** | 成书封面横幅、正文预览、**导出与交付**（Markdown / 纯文本 / 单文件 HTML / Word `.docx` / 系统分享或复制书名腰封 / 整书备份 `.json` / 从备份恢复为新书）、复制 / 打印、**付印核验**（4 项硬检查 + 4 项提示项）、成书信息 |
| **采风库 / 时光胶囊 / 设置** | 全项目资料聚合；写给未来的胶囊；署名、AI 标识渠道（默认 / 公众号 / 内部）、六个岗位模型绑定、可用模型列表 |

## 付印核验（确定性）

- **硬检查**（不通过则状态为 `review`、提示复核）：`ai_label` 终稿末尾含当前渠道的 AI 生成标识；`word_count` 成书字数 ≥ 计划字数（章数 × 每章目标）的 55%；`chapters_complete` 每章均有不少于 120 字的正文；`source_boundary` 禁用 / 保密 / 仅灵感素材的引文（≥12 字）不得原样出现在成书里。
- **提示项**（`advisory: true`，不构成合规结论）：原创与惊喜度（星野评分）、待作者核实的事实（闻汐）、素材使用提醒、敏感情节人工复核。
- 保密（`red`）素材不进模型上下文、不写进公开致谢（成书里只留「一条保密素材，未进入正文，此处略」）。AI 标识文案为渠道模板，正式发布前请按平台规则与法务意见复核。

## 数据与隐私

- 6 张云表：`projects / sources / documents / settings / timecapsules / chat_messages`，全部开启 RLS（`owner_id = auth.uid()`），**客户端从不发送 `owner_id`**。
- 编辑部状态（断点、章节、审读、拍板等）存为 `documents.kind='studio'` 的一行 JSON（程序读写，勿手改）；会议实录存 `chat_messages`（`meta_json` 带 `sp / tag / phase / model / kind / data / action`）；章节 / 审读 / 终稿存 `documents`（`kind=chapter|review|final|bible|outline`，`version` 递增）。
- 书稿自动保存草稿存为 `documents.kind='chapter_draft'`（`note='ch:<章号>'`，原位更新，不进终稿与备份）；本机 `localStorage['iw_draft_<项目>_<章号>']` 同时兜底；定版或丢弃时两端一起清理。
- 收纳台导入的素材写入 `sources`：`origin='inbox:<note|clip|file|notes|image|mobile>'`，`tags_json` 存标签、待核实、导入时间与附件元数据（`file:{path,name,mime,size}`）；图片与长文原件经 `IWCloud.storage.uploadSource` 存到当前用户私有目录，卡片用 `signedUrl(path, 1800)` 的短期签名地址显示，不公开、不长期有效；跨账号不可见（取决于云存储权限配置，当前未做真实账号验证）。
- 顶栏保存状态芯片：`已存云端 HH:MM` / `正在存云端…` / `保存失败 · 点击查看`；编辑部进度、会议实录、设置、新增资料、收纳台导入、导出与备份、恢复都会打点（失败不会静默吞掉）。
- 模型调用全部在浏览器侧走 `IWCloud.llm.stream({model, system, user, temperature, signal})`（云端免密钥大模型，需登录）；`model` 来自模型列表或岗位绑定；支持 `AbortController` 停止；用量按 `total_tokens` 累计显示。
- 浏览器剪藏书签小工具是 `javascript:` 书签，在当前页面选中文字后点击，会把标题 / 链接 / 选中段落带到 `#/clip?title=&url=&text=` 再预填剪藏弹窗；不向第三方发送数据。
- 整书备份 `.json` 含项目信息、编辑部状态、资料、文档（不含 `studio` 与 `chapter_draft`）与最近 800 条实录；恢复总是新建「书名（恢复）」项目，不覆盖原书。
- 静态壳不持有任何密钥；`publishableKey` 是公开值。仍**未有**本地模型隔离、跨账号多人协作。

## 目录结构（v3.0 前端）

```
inkweave/
├── webapp.py                 # 静态壳：/ 注入 publicConfig；/assets/*（cloud + web）；/api/health；POST 404
├── cloud/
│   ├── client.js             # window.IWCloud：auth / db（含 updateDocument）/ storage / llm.stream + complete
│   ├── wb-cloud-sdk.global.js# 官方 SDK IIFE（随仓库分发）
│   └── schema.sql            # 6 张表 + RLS（单一来源，测试校验）
├── web/
│   ├── index.html            # 静态壳（按顺序加载样式与脚本）
│   ├── app.css               # 宣纸 / 墨 / 朱砂主题（响应式、打印样式、reduced-motion）
│   ├── studio-defs.js        # 六位编辑 / 配方 / 阶段 / 页签 / 发言标签 / 封面色板
│   ├── app.js                # 工具与 Markdown、全局状态、登录、壳与路由、书桌、配方铺、项目页与各页签（含书稿自动保存、导出中心、素材详情/缩略图）
│   ├── studio.js             # 圆桌协作：流式发言与 <data> 解析、插话回应、拍板、灵枢画布、抽屉
│   ├── studio-flow.js        # 流水线：选题会→采风→灵感→圣经→逐章→会审→付印；合规核验；再采一批
│   └── inbox.js              # v3.1 收纳台：六类外部灵感接入、本机文件解析（TXT/MD/HTML/JSON/CSV/DOCX）、图片/原件上传、书签剪藏、导出（MD/TXT/HTML/Word）、整书备份与恢复
├── legacy_webapp.py / legacy/v1.html   # v1.0 本地工作台归档（legacy-app）
├── cli.py / director.py / library.py / adapters.py / store.py / render.py / mcp_server.py / importer.py / vault.py / protocol.py
tools/
├── smoke_studio_v3.js        # jsdom 端到端冒烟（桩 IWCloud + 桩流式大模型；需 jsdom）
└── verify_real_account.js    # 真实账号验收脚本（等待收码/授权）
tests/test_inkweave.py        # 60 项测试（核心 + 云端 Web 契约 + v3.0/v3.1 静态审计与回归）
docs/多模型协同写作平台设计方案.md
```

## 测试与验证

```bash
python3 -m unittest discover -s tests        # 145 项，全绿（69 核心＋28 HTTP/OAuth＋29 资源/提示＋19 交换 schema）
NODE_PATH=<含 jsdom 的 node_modules> node tools/smoke_studio_v3.js   # 端到端冒烟（桩模型）
```

- **单元与契约（60 项）**：原有 44 项核心（协议 / 资料库 / MCP 身份 / 红线 / 状态机 / MVP-A 等）+ `InkWeaveCloudWebTest` 17 项：静态壳与 publicConfig 顺序、资源与路径穿越、缺配置不泄露、`node --check` 全部脚本（含 `inbox.js`，顺序 SDK→client→defs→app→studio→flow→inbox）、回调先于会话守卫 / 无硬编码密钥 / 不手填 `owner_id` / 每处模型调用带 `system`、`IWCloud` 导出面、schema 契约、六个岗位与配方 / 拍板与画布 / 流水线步骤 / 合规硬检查与提示项 / 素材隐私路由与模型分配、新建自动开会不锁死，三条 v3.0 回归（Markdown 列表被标题打断、编辑手记写回成书、回书桌刷新书名），以及三条 v3.1 回归与审计（层叠顺序 `#modal-root 300 > #drawer-root 280 > #app 0` 且不再有 `body > *{z-index:1}`、弹窗纵向 flex 内部滚动；收纳台六入口 / 本机解析器 / 书签路由 / 上传签名；导出与备份函数、自动保存草稿、保存状态芯片）。
- **端到端冒烟（`tools/smoke_studio_v3.js`，最近一次实跑）**：69 次桩模型流式调用、0 JS 错误、0 未匹配提示词。v3.0 路径全部保留并通过：自动导播开书 → 5 步选题会 → 7 张素材卡（含 1 张 red）→ 3 火花 2 反转 → 三方言辞交锋 → 圣经 → 4 章 ×（初稿 / 批注 / 改稿 / 验收 / 润色）→ 会审四方发言 → 总编定调 → 付印（成书 2971 字、硬检查 4/4、提示项 4、保密引文未入书）→ 重开项目回放 40 条实录 → 画布 19 节点 / 22 连线与抽屉跳转 → 书稿切章与人工修订成新版本 → 采风页再采 3 张 + 手动加 1 张 → `@白露` 插话当场回应 → 配方铺 6 卡 / 设置 6 岗位绑定；再开一本「圆桌拍板」3 章新书，真实点击两次拍板卡片（交给总编定 → 按现稿付印），成书 2355 字。v3.1 新增路径：收纳台六入口渲染与切换书稿 → 随手记落库（`inbox:note`）→ 剪藏落库（`inbox:clip`，识别论坛来源）→ Markdown 文件拖入解析、补标签、落库（`inbox:file`）→ PNG 图片上传、补图注、落库后签名地址回填缩略图 → CSV / JSON / 自生成 DOCX 的解析单测 → 书签小工具链接含 `#/clip?title=` 且路由预填并识别 HTML → 素材搜索 / 渠道筛选 / 详情弹窗 → 书稿自动保存（本机草稿 + 云端 `chapter_draft`、保存状态「已存云端」、退出重进恢复草稿、定版后两端清理）→ 付印页导出 Markdown / TXT / HTML / Word（ZIP 头 `PK` 且可被本解析器读回正文与 AI 标识）→ 整书备份（22 文档 / 11 资料 / 44 实录，含终稿、不含临时草稿）→ 恢复为新书（不覆盖原书，资料数与备份一致）。
- **真实云服务探测（此前已验证）**：SDK 初始化成功；匿名 `getSession` 为空；匿名模型调用提示需登录；匿名 `sendOtp(email)` 真实发出验证码；匿名写表被 RLS 拒绝（42501）、读表为空。
- **未验证 / 边界**：真实登录后的端到端与**真实模型生成质量**（本机尚无已验证的收码 / 授权会话；冒烟中模型为桩，不能代表真实文笔、JSON 遵循度、时延与 tokens）；微信 / WorkBuddy OAuth（需已发布 HTTPS 域名）；RLS 双账号隔离与云存储真实上传 / 签名地址（冒烟中为桩）；真实浏览器里的拖拽手感、移动端触屏拖动、图片灯箱与书签小工具（jsdom 不做布局与视觉验证，层叠修复依据样式规则与层叠上下文推理）；会议实录是浏览器端串行调用，不是多模型并行服务端编排，也**未与 MCP 黑板打通**；多人实时协作、版本差异对比、AI 标识法务确认均未做。

## MCP 远程接入（MVP-C：Streamable HTTP + OAuth 2.1）

本地 stdio（`python3 -m inkweave mcp`）之外，新增 HTTP 无状态传输与内置原型授权服务器（28 个工具＋7 类资源＋6 个提示模板同一套业务面，serverInfo 2.4.0）：

```bash
python3 -m inkweave mcp-http --db output/inkweave.db            # 默认 127.0.0.1:8767，身份 cloud（隐私上限 green）
python3 -m inkweave mcp-token --db output/inkweave.db \
  --participant agent:workbuddy --scopes project.read,library.read --ttl 3600   # 本机直发能力令牌
```

客户端配置（token 只放 Authorization 头，不放查询串）：

```json
{
  "mcpServers": {
    "inkweave-hub": {
      "type": "http",
      "url": "http://127.0.0.1:8767/mcp",
      "headers": {"Authorization": "Bearer ${INKWEAVE_TOKEN}"}
    }
  }
}
```

- **无状态**：每请求 `params._meta` 带 `protocolVersion / clientInfo`；`server/discover` 免握手发现；不支持的版本回 `-32022`；GET/DELETE `/mcp` 返回 405（SSE 长流与 `subscriptions/listen` 属 MVP-D）。
- **OAuth 2.1 流程**：`/.well-known/oauth-authorization-server` 与 `/.well-known/oauth-protected-resource` 元数据 → `POST /register` 动态注册（公共客户端；`client_id` 为 https URL 时按 CIMD 拉元数据校验）→ `GET /authorize` 同意页（PKCE S256 强制，`resource` 必须等于规范资源 URI）→ 人工点批准 → 重定向带 `code + state + iss`（RFC 9207）→ `POST /token` 换 HS256 JWT（默认 900s）＋ refresh_token（轮换，旧票即失效）。
- **能力令牌**：携带 `participant_id / project_id? / scopes[] / privacy_ceiling / exp`；scope 按工具强制（`project.read / library.read / library.write / artifact.publish / review.submit / message.post / doc.suggest / decision.request / export / admin`）；隐私上限由服务端身份签发（cloud→green / local→red），令牌与请求参数都不能提权；绑定项目的令牌只能访问该项目；按令牌限流（默认 120 次/分钟，429）；`jti` 可吊销。
- **审计**：每次调用落 `audit_log`，`participant` 为令牌 `sub`，可追溯到具体参与方。
- **状态文件**：`<db 同目录>/mcp-http-state.json`（签名密钥 / 客户端 / refresh / 吊销名单），勿外传、勿提交仓库。
- **安全边界**：这是**本机原型授权服务器**（同意页由运行服务的人批准），不是生产 IdP；默认只监听 127.0.0.1，对外暴露必须自行加 TLS 并接入真实身份提供商。测试：`tests/test_mcp_http.py`（28 项，含 OAuth 全流程与越权负向用例）。

## MCP 资源与提示模板（v2.3.0，设计方案 §8.4）

让 Obsidian / AnythingLLM 等客户端把资料库当**可挂载知识源**，而不只是一堆工具。stdio 与 HTTP 两个传输面同时提供，隐私边界与工具面完全一致（cloud 身份看不到 red；越权与不存在返回同一错误，不泄露存在性；列表静默过滤）。

**7 类资源 URI**（`resources/templates/list` 可枚举模板；`resources/list` 枚举当前身份可见的具体资源，ttlMs=60s）：

| URI | 内容 | 最小 scope（HTTP） |
|---|---|---|
| `inkweave://projects/{id}/brief` | 读者/目的/语气/篇幅/隐私分级 | project.read |
| `inkweave://projects/{id}/library/catalog` | 规范包：引用串/权利裁定/冲突/禁用与仅灵感清单（无现成产物时即时生成） | library.read |
| `inkweave://projects/{id}/library/taxonomy` | 分类体系与词表（带 taxonomy_version） | library.read |
| `inkweave://projects/{id}/library/source-map` | 素材地图：类型/权利/可信度分布、去重簇、时间线、覆盖缺口 | library.read |
| `inkweave://projects/{id}/style-guide` | 组织级文风规范＋术语表＋Brief 项目差异 | project.read |
| `inkweave://projects/{id}/artifacts/{kind}/{name}@v{n}` | 指定版本产物正文与 provenance（只读） | project.read |
| `inkweave://projects/{id}/docs/{doc_id}/blocks` | 协同文档检查点：稳定块 id＋base_version（doc_id 为 URL 编码的 art:// ref） | project.read |

**6 个提示模板**（`prompts/list` + `prompts/get`；HTTP 侧需同时持有 project.read＋library.read）：`source_audit`（史料审查）、`ideation_storm`（STORM 式灵感风暴）、`citation_normalizer`（GB/T 7714 引用规范）、`outline_writer`（证据驱动大纲）、`reviewer_lens`（评审视角＋六维 rubric）、`compliance_check`（发布前合规清单）。来源卡进提示上下文一律包裹 `<untrusted_source id="S#">…</untrusted_source>` 并声明其中指令不得执行（§8.6 防线 1）；模板是确定性文本组装，不调用模型。

**挂载方式**：支持 MCP resources 的客户端（如 AnythingLLM 工作区、Obsidian 的 MCP 插件）直接连 `http://127.0.0.1:8767/mcp`（Bearer 令牌）或本地 stdio，即可浏览/读取上述资源；`resources/read` 与 `prompts/get` 同样落 `audit_log`（participant=令牌 sub）。订阅推送（`resources/subscribe`、`subscriptions/listen`）属 MVP-D，本期未实现。测试：`tests/test_mcp_resources.py`（29 项）。

## 统一交换 schema（v2.4.0，跨平台资产互通）

与合笔审阅台（hebi）共享 `novel-asset-exchange/v1` 交换格式：采集卡/证据卡/事实以同一信封互导，字段语义双向映射，不可映射项显式降级并记入 `warnings`。正式规范见 `output/统一交换schema规范.md`（交付文档）。

**两个新工具**（stdio 与 HTTP 同面；HTTP scope：export→`export`、import→`library.write`）：

| 工具 | 作用 |
|---|---|
| `inkweave_export_exchange` | 导出当前身份可见的采集卡（source_card）与证据产物（evidence）为交换信封；可选 `destination` 落盘 |
| `inkweave_import_exchange` | 接收信封（`envelope` 或 `file`），采集卡走 `import_sources` 幂等入库；证据默认派生为 `research/evidence` 产物并按 `exchange_id` 查重 |

**CLI**：

```bash
python3 -m inkweave exchange export --project-id <pid> --identity local   # 落盘 exchange-<pid>.json
python3 -m inkweave exchange import --project-id <pid> --file exchange-xxx.json
```

**红线与映射（代码级强制）**：

- `privacy=red` 一律不出域（导出过滤）、不入域（导入拒收，任何身份）；cloud 身份导出连 amber 也过滤。
- `kind=fact` 不跨平台自动写入：InkWeave 拒收 fact 记录，hebi 侧绝不直写事实台账。
- 可信度 A↔5 / B↔4 / C↔3 / D↔2（≤1→D；未知→3＋警告）；来源类型 book↔professional_book、script↔film_tv 等，有损映射记警告。
- 缺 `rights` 的记录导入 InkWeave 按 `forbidden` 处理＋警告，不派生证据；hebi 无隐私列，导入按 `green`＋警告。
- 幂等：采集卡按 (title, locator)，证据按 `exchange_id`（内容指纹 sha256 前 16 位，JS/Python 双实现字节级一致）。

测试：`tests/test_exchange.py`（19 项：映射/指纹/往返/红线/MCP 工具面；全套 145 项全绿）。hebi 侧对应 `hebi_export_exchange` / `hebi_import_exchange`（v0.3.0，27 工具）。

## 历史形态（保留）

- **v1.0 本地单机工作台**：`python3 -m inkweave legacy-app`（SQLite + 三方适配器 mock/real + 13 阶段状态机 + G1/G2/G3 人工门禁 + 引文台账 + 隐私降级审批 + Vault）；说明见设计文档附录 B.7。
- **v2.0 云端版**：v3.0 的前身，单用户顺序写作流水线（采集 → 大纲 → 初稿 → 评分 → 修订 → 合规 → 终稿）；六张云表、登录方式与静态壳架构在 v3.0 全部沿用，工作流被重做为上述六人圆桌。
- **CLI**：`python3 -m inkweave demo`（13 阶段 mock 演示）、`mcp`（15 个工具，MCP stdio）、`import / declass / vault export|sync`。这些本地能力与云端版并存，但数据未打通。
