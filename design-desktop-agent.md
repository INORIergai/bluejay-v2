# Bluejay v2 桌面端（开发者强 Agent 版）需求与架构规格书

## 1. 产品定位与非目标

**核心定位**：面向企业内开发人员的 Windows 桌面强 Agent 工作台。在完整保留 Bluejay v2 Web 端全部能力的基础上，将 Agent 的执行力下沉至开发者本机（含原生 Windows 与 WSL2），解决**本地代码库/工具链/内网 VPN 服务访问**以及**高频 Diff 审查、终端接管、多任务并行**两大核心痛点。

**明确的非目标**：
- 不内置重型代码编辑器，不与 VS Code / Cursor / JetBrains 抢编辑场景，而是做“多任务指挥台 + 审阅台”，支持一键在外部 IDE 打开对应 Worktree。
- 不支持移动端/飞书远程操控本机正在执行的任务；定时任务、离线任务及飞书触发的后台任务继续留在服务端沙箱执行。

## 2. 总体架构：A2 混合执行拓扑

采用**“本机跑 Loop + 服务端做受管大脑”**的双层拓扑，避免大仓库文件读写和长构建日志反复穿透内网带宽，同时守住企业治理底线。

| 层级 | 运行位置 | 核心职责 | 复用/对接的现有模块 |
| :--- | :--- | :--- | :--- |
| **表现层** | Electron Renderer | 完整呈现 Web 端功能，按桌面运行态解锁本地工作区、PTY 终端、Diff 审阅与 Worktree 视图 | 单仓复用 `frontend-enterprise`（React + Vite + shadcn/ui） |
| **本地编排层** | Electron Main / Utility | 内嵌 Agent Loop、Git Worktree 生命周期管理、按仓测试互斥锁、高危命令拦截、本地 SQLite 存储与同步调度 | 复用 `harness-engine`（DeepSeek Harness `dsh`） |
| **环境执行层** | Windows 原生 / WSL2 Worker | 文件读写、Git 操作、交互式 PTY 终端（`node-pty`）、本地 MCP Server 调用 | 新增轻量 WSL2 Worker（通过 `wsl.exe` 拉起） |
| **受管大脑层** | Bluejay v2 Server | 统一 LLM 代理网关（Key 不下发）、OKF 知识库检索、官方 Skills/MCP 策略下发、多端会话/黑板同步、审计与计费、定时离线任务 | 复用 `backend/app/llm/`、`knowledge/`、`official_skills/`、`teams/`、`ModelCallUsage` |

## 3. 核心功能规格

### 3.1 前端单仓复用与桌面增强
- 在 `frontend-enterprise` 中抽象 `RuntimeAdapter`（区分 Web 模式与 Electron 桌面模式），Web 端保持零侵入，桌面端通过 Electron IPC 注入本地能力。
- 桌面端新增开发者工作台视图：**多仓库/Worktree 任务列表 + Agent 对话与思考流 + 内嵌可接管 PTY 终端 + 文件/行级 Diff 审阅面板**（支持一键采纳、打回重做、在外部 IDE 中打开）。

### 3.2 Windows + WSL2 双环境执行引擎（方案 A）
- 工作区挂载时自动识别路径类型：原生 Windows 路径由本地 Node/PTY 直接执行；识别为 WSL2 路径（或用户指定 WSL 发行版）时，Electron 主进程自动在目标 WSL 发行版内拉起轻量 **WSL Worker**。
- 所有文件读写、Git Worktree 创建、依赖安装与测试命令均在 WSL 原生 Linux 文件系统内完成，彻底规避 `\\wsl$` 跨系统 I/O 性能退化、文件权限丢失与 CRLF 换行符问题。

### 3.3 本地 Git Worktree 与多 Agent 并行治理
- **任务级隔离**：无论是单人并行多任务还是多 Agent 团队拆解的子任务，默认自动为每个任务创建独立的 Git Worktree 与临时特性分支（一任务一目录一分支），互不污染工作区。
- **构建与测试互斥锁**：针对同一代码仓库，多个 Agent 的代码读写并行执行，但构建、依赖安装与集成测试默认通过**按仓互斥锁**串行排队，避免本地端口（如 3000/8080）与本地 DB 争抢。
- **审阅后自动合并**：任务完成后在 Diff 面板展示完整变更、测试结果与变更说明；开发者点击验收通过后，自动执行合并回目标分支并清理临时 Worktree（遇合并冲突时中止自动合并并交由开发者或 Agent 处理）。

### 3.4 本地 SQLite 持久化与可配置全量同步
- **本地完整现场**：桌面端使用本地 SQLite 完整落盘会话上下文、工具调用轨迹、Diff Patch、Worktree 元数据与完整 PTY 日志，确保笔记本休眠、断网或进程崩溃后任务现场不丢失。
- **双向同步与裁剪规则**：
  - **全量同步字段**：会话消息、工具调用记录、团队黑板、Git 分支与 Patch(Diff)、Worktree 元数据、审计事件及 `ModelCallUsage`。
  - **大日志裁剪**：超长 PTY 原始构建日志仅保留在本机，同步回服务端时自动做截断/摘要，防止撑爆服务端 PostgreSQL。
- **触发机制与恢复现场**：支持用户在客户端设置中**自定义定期自动同步周期**，同时提供**一键手动立即同步**按钮。用户在另一台电脑登录桌面端时，可拉取服务端历史并还原完整对话、任务状态，通过对应分支/Patch 一键重建本地 Worktree 恢复现场。

### 3.5 高信任安全底线
- **凭据隔离**：LLM API Key、企业 OIDC 密钥与受管服务凭据严格留在服务端，桌面端仅持登录态 Token 通过服务端网关调用模型与 OKF。
- **高危命令二次确认**：对开发者本地命令默认高信任放行，但内置可配置的规则拦截器，对破坏性操作（如 `rm -rf`、仓库外写删、数据库 `DROP/TRUNCATE`、`git push --force` / `git reset --hard`）弹出 HITL 二次确认卡片。
- **保护分支拦截**：默认禁止 Agent 直接向 `main`、`master`、`release/*` 等保护分支提交或推送，强制走 Worktree 分支并经人工审阅合并。

### 3.6 企业内网交付与认证
- 复用现有 `distribution/manifest.json` 体系，打包为 Windows 离线安装包（NSIS/MSI），对接企业内网更新源实现受控自动升级。
- 登录态直接复用现有 Bluejay 账号体系与企业 OIDC（`bluejay_oidc.py`），无额外账号体系。

## 4. 分期研发路线图

### Phase 1：单人本机强 Agent + Web 全功能复用（首个内测可用版）
1. **Electron 壳与单仓复用**：打通 `frontend-enterprise` 在 Electron 中的完整运行、Bluejay/OIDC 登录与内网离线打包更新。
2. **本机 `harness-engine` (A2) 与受管大脑对接**：实现本机跑 Loop、走服务端 LLM 网关、拉取 OKF 知识库与官方 Skills。
3. **Windows + WSL2 Worker 与 PTY 终端**：跑通原生与 WSL2 下的文件读写、命令执行和前端可接管交互终端。
4. **单人 Worktree + Diff 审阅 + 安全拦截**：支持单任务自动开 Worktree、Diff 审阅后自动合并、高危命令二次确认与保护分支拦截。
5. **本地 SQLite 与可配置同步**：落盘本地现场，实现“自定义周期自动同步 + 手动立即同步”以及基础跨机恢复现场。

### Phase 2：多 Agent 团队本地并行编排
1. **团队看板接入本地 Executor**：将 Bluejay 现有 TL 任务拆解、多数字员工并行认领与共享黑板机制绑定到本地多 Worktree 执行器。
2. **多任务并发治理**：上线按仓库粒度的构建/测试互斥锁、多 Worktree 状态总览与统一审阅队列。
3. **批量验收与自动合并流水线**：支持多子任务按依赖顺序审阅、自动合并与冲突回退，并将最终黑板与执行审计同步回服务端。
