# Bluejay v2 · Phase 1 本地验收

2026-12-13。独立仓库基于 OpenBMB/StaffDeck 959d9670edbea5d6d941aff1aa1646647b7f50cd。完整历史 1,040 个提交，27 个标签。保留上游 Apache-2.0 及 Harness MIT 许可。未推送远端。原型 ../bluejay_ai_ui.html SHA-256 为 3E03409BBEFE2C85F623B165B98039EBECA9A1C62E295BEBC5AC6DDAF7D6A7D0。原有未完成的 Git 元数据保存在本机 .git/phase0-backup。

## 启动与演示

当前 Windows 工作树已装好 backend/.venv312，并构建 frontend-enterprise/dist 和 harness-engine 的 host、client。用 PowerShell 在仓库根目录运行：

```powershell
.\Start-Bluejay.ps1
```

打开 http://127.0.0.1:8787/ 。首次启动在终端自行设置 admin 密码，至少 14 个字符且至少 8 种不同字符。没有预设密码。仅监听本机，Ctrl+C 停止。首次启动会生成独立签名材料，备份时保护整个用户目录下的 .bluejay-v2，尤其是 .installation-seed。禁止将其提交到 Git。测试用账户与正式数据分开。

1. 登录并跳过欢迎页，确认进入通用工作区。打开管理端模型页，使用企业批准的云端或内网模型配置。选择协议，测试后设置默认，再展开「员工模型覆盖与 Dify 应用」为 IT 指定不同模型。
2. 管理员录入 Chatflow 服务 API 基地址（含 /v1）和应用 Key，生产使用 HTTPS。右下角「应用员工」可输入任务和 JSON 表单参数。直接调用为单轮流式响应。主会话要求 IT 使用 bluejay_dify 委派，核对 Dify 侧调用记录。应用密钥经服务端加密，Dify 用户标识按租户及用户生成。
3. 在对话里要求写入沙箱内 report.md，随后要求通过 bluejay_export 将其内容交付为 report.md。右下角本人审批每 5 秒刷新。确认前不写入，允许一次、拒绝、过期或文件变更均不能重放。交付目录按租户和用户分开。支持 txt、md、csv、json 单文件新建、整体覆盖或删除，最长 65,536 字符。不能通过审批任意改写服务器系统文件。直接使用文件工具访问外部路径会被拒绝，需走专用交付工具。脚本仅在受支持的隔离运行时就绪后允许，当前机器未就绪。
4. 官方包默认放在 ~/.bluejay-v2/official/summary/skill.md，可附 scripts/。支持独立根文件或一包一目录。目录只授予管理员写权限。每 5 秒对账，移走包后归档。示例：

```markdown
---
id: summary
name: 摘要
tags: [办公]
visibility: company
license: Internal
---
提取结论、责任人和截止日期。没有提供的字段注明未提供。
```

## 自动验证

```powershell
.\backend\.venv312\Scripts\python.exe -X utf8 .\backend\bluejay_smoke.py
```

冒烟脚本使用临时库、随机密码、真实 DSH 引擎及本机模拟模型和 Chatflow。覆盖登录、普通员工工作区、员工模型覆盖、Skill 新增与更新、直接调用、原生 IT 员工委派、主循环请求写入、本人审批、管理员代批拒绝、重放拒绝、目标变化、覆盖与删除、弱密钥拒绝。测试结束服务退出。请参见 [测试记录](acceptance.txt)、[工作区截图](workspace.png) 和 [应用面板截图](chatflow.png)。

相关 pytest 覆盖模型协议、文件、沙箱、命令、升级存储、真实引擎、Anthropic、Gemini 和 OpenAI Responses 驱动。168 项通过，3 项因 Windows 不允许创建符号链接跳过。另测 Windows Junction 写入，返回 SYMLINK_NOT_ALLOWED 且外部文件未创建。完整上游测试集未跑。

## 部署前待验

- BLUEJAY_WORKSPACE_ROOT、BLUEJAY_EXPORT_ROOT、BLUEJAY_SKILLS 可指定三个不嵌套的已挂载绝对目录，默认使用本机 workspaces、deliveries、official。实际文件服务器 ACL、并发文件替换、网络故障和 SRT 脚本执行需在企业环境复验。沙箱目录继承上游租户、会话、任务路径。当前机器没有可用 SRT，禁止降级为裸机执行。
- 真实三协议模型、企业 Chatflow 和成本未联调。Dify 首期为每租户一个 Chatflow，其他类型、文件收发、持续多轮与统一员工广场展示未验收。官方包静态检查只作初筛，管理员仍须核对脚本及许可证。
- 本轮验证全新安装。旧数据库迁移、生产密钥轮换、完整依赖与网络审计不在本轮实测范围。未推进 Phase 2。


[Phase 2 本地验收与动效预览](Phase2.md)
