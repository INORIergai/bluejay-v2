# Bluejay v2 · Phase 0 评审稿 | 2026-12-13

建议批准单底座路线。最大的交付风险是把单机运行环境直接开放给多个员工。第一轮演示应证明两个用户同时使用同一个 AI 员工时，文件、身份、上下文和账单都能分开。

## 证据范围

静态阅读 [StaffDeck 959d967](https://github.com/OpenBMB/StaffDeck/tree/959d9670edbea5d6d941aff1aa1646647b7f50cd)（Apache-2.0）和 [dsh-bots f7355db](https://github.com/kadaliao/dsh-bots/tree/f7355db0273769c28d5c40224b329a05adbd36fe)（MIT）。可复核的稀疏克隆在本目录 .git/research/tree、plugin。下表后端路径相对 backend/app，插件路径相对 lib。未运行上游代码，存在实现不代表已通过企业验收。harness-engine 随仓维护，独立核对其版本、许可证、依赖及实际出网后再发布。保留上游版权、NOTICE（如有）及改动说明。

## 功能对比矩阵

|领域|StaffDeck 已有与定位|dsh-bots 可借鉴|Bluejay 增量|
|---|---|---|---|
|入口|frontend-enterprise/src/pages/chat/ChatPage.tsx、core/harness_agent.py、HarnessRunRecord|私聊与派活分离|默认个人 DSH 会话，验证文件、代码、工具、取消及上下文压缩，单独挂载员工广场|
|员工|AgentProfile、AgentResourceBinding、AgentModelBinding|按员工选模型和技能|同一档案挂原生或 Dify 运行配置，按授权发现工具|
|派活|api/teams.py 创建任务要求团队管理权、成员校验，teams/wakeup.py 有唤醒租约|tickets.mjs 默认并发 4，独立会话、排队和追问|为个人提供受限派活入口，保持管理接口权限，按用户及员工限流|
|看板|TeamRun、TeamTask、TeamTaskEvent、TeamChatPage.tsx|cards.mjs 与 README 的需求卡聚合多项任务|按根任务聚合，允许跨轮次跟进，状态从叶任务推导|
|讨论串|Message 归属 ChatSession，未见独立根消息字段|threads.mjs 的 panelThreadKey(sessionId,rootId)，README 描述截止引用点的上下文|增加根消息与分支会话关系，结果回原串|
|用量|AgentUsage 含用户、员工和 metadata，不能仅据此认定可逐次对账|usage.mjs 的 usageRow、ticketUsage，按用途、模型、日期聚合|调用级去重，区分缓存、压缩、重试和未知用量|
|知识|knowledge/service.py、okf.py 有概念构建、检索、证据引用及包导入导出，KnowledgeBaseVersion 与 AgentKnowledgeBranch 管版本|无需引入插件记忆|先测授权过滤、引用回溯和版本切换，缺口再用 MCP 补|
|技能|Skill/SkillVersion 管岗位流程，GeneralSkill 存 Markdown 和文件，api/general_skills.py 有包导入、发布、流式运行|按员工装配|仅扩展 GeneralSkill，补目录监听、个人归属、版本签名与隔离执行|
|模型|llm/protocol_drivers.py 已有 ChatCompletions、OpenAIResponses、AnthropicMessages、GeminiGenerateContent 四个驱动|按员工选择|统一内网出口、默认与覆盖解析，验证流式工具调用和计量|
|身份|api/auth.py 有本地登录、临时密码、刷新和退出，MCPOAuthCredential 按租户、用户、服务保存加密载荷|不移植个人账号配置|企业 OIDC、HR 对齐及逐连接器验证，禁止共享个人凭据|
|文件|harness/sandbox.py 提供后端诊断与网络策略|任务关联文件|服务器授权目录、操作系统隔离、产物引用替代本机路径|
|Dify|所读后端未确认完整适配器|借鉴调度与结果路由|内网 MCP 适配器统一服务直聊与委派|

## 运行架构与数据约束

员工 Web → 内网 FastAPI → 用户与租户上下文 → ChatSession → Harness Loop → 受管模型、OKF、MCP、文件执行器。独立静态管理端负责模型、密钥引用、员工、账号与发布。保留 StaffDeck 组件和 API 层，管理路由独立构建，后端逐请求鉴权。沿用 SQLModel 与迁移机制，建议生产用 PostgreSQL，先用现有租约和数据库队列。无需第二套调度中心。

1. **身份与工作区**。登录后按 tenant + user 定位个人工作区，通用会话不必建任务。新增 WorkspaceGrant 记录主体、服务器根目录引用、权限、有效期。员工目录再按实际用户隔离，共享必须明确授权。OIDC 按 issuer + subject 映射 User，HR 按企业工号幂等导入，先预览冲突再批量落库。停用立即撤销会话与连接器授权，删除保留审计关联。用户请求携带受限 OBO，定时任务用独立服务身份与 data_scope，缺授权直接失败。
2. **唯一员工与任务**。AgentProfile 一对一扩展运行配置（kind、应用类型、内网端点引用、密钥引用、参数版本）。复用 Team 容纳私有派活范围，服务端只允许指派可见成员。TeamRun 表示一次协调，TeamTask.parent_task_id 表达拆分，根任务即卡片。TeamTask.session_id 指向专属 ChatSession，HarnessRunRecord 记录每次尝试，禁止假定不同模块的 task_id 天然相等，验证后显式关联。无自由群聊。角色契约仍用指定 Manifest schema，表单与 YAML 共用 AST。
3. **并发与恢复**。按租户、用户、员工限制并发，首测每人 2 个执行槽。领取任务带版本、租约和幂等键，单会话串行，不同会话并行。过期先核对下游状态，非幂等写入不盲重放。看板优先展示需输入或失败，再展示运行、待办、全部完成，取消单独折叠。点击追问复用原任务会话。TeamTaskEvent 供 UI 回放，新增审计事件仅追加到 session_events。
4. **Thread 与 Trace**。新增 ThreadBinding，唯一键为租户、父会话、根消息，保存分支会话与可选任务引用。首次回复固定父历史截止点，后续只取分支增量，串内引用不再嵌套。主会话仅接收授权摘要。任务卡回复直接投递给执行者，原发起位置收到结果。Trace 展示时间、工具名、脱敏参数摘要、结果与耗时，隐藏内部推理和秘密。
5. **计量**。新增 ModelCallUsage，按租户、调用 ID、尝试号唯一，关联 user、agent、task、session、run、model、用途，记录输入、输出、缓存及计费来源。流末落一次，实际计费重试独立计，父卡按子树 distinct 调用汇总。缓存是否已含在输入按协议转换。Dify 仅有总数时记总数，未知显示未提供，避免网关与应用重复计费。
6. **模型与 Dify**。建议员工指定场景 > 员工默认 > 全局场景 > 全局默认，显式配置失效时报错。模型网关只访问内网批准地址。Dify 统一暴露为 mcp:dify-workflow:*，直接交互和主循环工具共用输入校验、用户权限、事件流和取消。按部署版本读取参数定义，Workflow 映射 inputs 和 outputs，Chatbot、Chatflow、Agent 映射 query 与 conversation_id，文本生成单独映射 completion。远端会话按租户、用户、员工、本地会话绑定。附件经授权上传、返回文件经受控代理写回沙箱。应用 Key 仅服务端持有，不能代替个人授权。Dify 内部模型由应用配置，无法保证被平台覆盖时界面明确标注。具体版本接口待联调。
7. **文件与脚本**。所有文件工具、上传下载和脚本共用授权边界。按已授权根解析真实路径，新建校验最近存在父目录，拒绝链接、重解析点逃逸，使用受限句柄并校验移动两端。目录内按授权自动读写，外部读需单独只读授权，外部写删拒绝并审计。脚本用低权限独立进程与文件服务器 ACL 限制可见目录，默认断网、无任意 shell，限制时间、子进程和资源。无法隔离则禁用脚本。
8. **Skill 发布**。官方目录监听加启动对账，兼容两种文件名大小写，拒绝同包冲突。校验 frontmatter 的 id、name、tags、visibility，保存 owner、内容摘要与版本。先暂存、静态扫描、核验许可证及管理员签名，再原子切换，失败保留上版。个人表单与 AI 生成共用校验，安全正文可私用，脚本隔离存储且运行前过安全检查。公开采用管理员独立签名发布，变更后重新验证。
9. **初始化**。对照 [CVE 记录](https://app.opencve.io/cve/CVE-2026-111636) 核验部署版本，不能仅凭通告断言当前提交受影响。检查 config.py、security/auth.py、security/encryption.py 及启动模板。取消默认密钥和演示账号，空值、示例或弱值启动失败，签名与数据加密分钥，内网密钥服务注入，轮换需兼顾旧密文迁移及会话失效。禁止运行时外部市场、CDN、遥测和公网价格拉取。

## 原型落点

本地 bluejay_ai_ui.html 为视觉依据。沿用 EmployeeGalleryPage、EmployeeCard、ChatPage 与 TeamChatPage。广场顶栏搜索、类型筛选，卡片先展示岗位与能力，再展示来源、模型和发起操作。工作台左侧任务及进度，中间会话与文件，右侧 Trace、Thread、用量按当前任务切换，窄屏抽屉。引用显示回复数并返回原消息。越界卡保留原型层次，显示拒绝原因、审计编号和改存授权目录操作。管理员配置入口留在独立管理端。

## 分期及验收

|阶段|交付顺序|放行证据|
|---|---|---|
|1A|在干净独立仓库完整导入固定提交，核对 DSH 与许可证、外链，换标、密钥与本地登录|空弱密钥拒绝启动，正常登录，内网离线启动，管理端独立构建|
|1B|复用三协议驱动，接通默认工作区、文件与脚本限制|三协议分别验证流式、工具、取消、用量及覆盖；双用户同名文件隔离，越界拒绝有审计，超时回收|
|1C|原生员工接 OKF，一个 Dify Chatflow 直聊及工具调用，官方 Skill 热加载|同一档案两条调用路径，表单、附件、断流、引用回溯、坏包回滚。演示后停顿|
|2A|广场、看板、Thread、Trace、计量及剩余 Dify 类型|同员工并发两任务不串话，第三项排队，追问回原串，账单可对账，逐类型测试文件和流式能力|
|2B|个人技能、管理员发布、SSO、本地 CRUD、HR、GitLab/飞书/OA|重复导入幂等，离职撤权，跨身份隔离，脚本受限，端到端回归后停顿|

## 评审需要决定

现行 AGENTS.md 禁止公网模型直连、越界审批和恢复资产审批。建议维持内网模型、越界拒绝并改存、管理员独立发布三项约束。若独立仓库要采用不同规则，请先明确该仓库适用的书面边界。服务端目录也不代表员工本机授权，完整 DSH 工具清单需区分服务端与本机能力。Phase 1 前确认文件服务器操作系统与共享协议、Dify 版本及测试应用、三类内网模型端点。无需在文档中提供密钥。

## Phase 2 迭代增补（2026-12-13，保留原 2A/2B 验收范围）

1. 2A 第一批，蓝鸦品牌与回答操作。复用 bluejay_ai_ui.html 的折纸蓝鸦、脑图与飞行动画。登录、导航、浏览器图标统一。按实际思考、工具执行、结束、失败、取消切换，尊重减少动态效果。回答支持复制可见正文、从此处分支、钩子转交。分支只继承所选回答及之前的可见文本，独立会话续聊。钩子按用户确认的定义，只把预览过的回答和补充要求交给指定有权使用的员工或 Dify，点击确认才调用。核对跨用户隔离、失败重试和来源跳转。
2. 2A 第二批，沿用 StaffDeck 组件优化广场、协作台、并发看板、Thread、Trace 和调用级计量；按原计划扩展 Dify 应用、表单、文件和会话。
3. 2B，个人 Skill 表单与 AI 辅助、公开审核、SSO、账号管理、HR 导入及个人 OAuth 连接器。完成后按本文件第 2A、2B 验收条件评审。
