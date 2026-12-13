# Bluejay 官方员工与技能 · Step 2

[查看跳跃与飞行动效](phase2/motion.html) · [员工初始化](../backend/app/bluejay_presets.py) · [办公生成组件](../backend/app/harness/office.py)

两位员工沿用原生 AgentProfile，未配置模型覆盖，通用工作区仍为登录入口。头像分别使用现有数据分析和项目管理预设。

首次启动从内置目录安装至 BLUEJAY_SKILLS。管理员后续修改服务端监听目录中的 SKILL.md，约五秒刷新。首次安装标记为 .bluejay-presets-v1.json。已安装目录不会在每次启动时由内置包覆盖。请备份技能目录及数据库。

文件根目录为 BLUEJAY_WORKSPACE_ROOT，沿用 DSH 租户、会话及任务目录，不读取员工本机 M 盘。本人越界确认仅适用于受管交付目录，不授予任意路径权限。外部系统动作仍依赖本人连接器的实际配置。

## 已安装清单

中文指令按岗位改编，来源用于追溯。未打包社区可执行脚本、外部字体或在线规范下载器。独立编写的技能使用 Internal 标记。

| 挂载 | 名称 | 技能文件 | 许可 | 参考版本 |
|---|---|---|---|---|
| 可选 | 交付清单与发布准备 | [autonomous-delivery](../backend/app/official_skills/autonomous-delivery/SKILL.md) | MIT | [mthines/agent-skills@26b2af9890](https://github.com/mthines/agent-skills/tree/26b2af98904a44f56a046299223ab09ccbb37864) |
| 可选 | 沟通与访谈总结 | [call-summary](../backend/app/official_skills/call-summary/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 可选 | 视觉材料设计 | [canvas-design](../backend/app/official_skills/canvas-design/SKILL.md) | Apache-2.0 | [anthropics/skills@c82f95bc9d](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0) |
| 研发 | 代码质量评审 | [code-review](../backend/app/official_skills/code-review/SKILL.md) | MIT | [obra/superpowers@522986dabe](https://github.com/obra/superpowers/tree/522986dabe61efd8bee711a6ffe30df679cf6195) |
| 研发 | 代码库架构解读 | [codebase-explainer](../backend/app/official_skills/codebase-explainer/SKILL.md) | MIT | [milad-ahmd/codebase-explainer@f505a7b88e](https://github.com/milad-ahmd/codebase-explainer/tree/f505a7b88ea11a082222c9913408f416797e3dae) |
| 可选 | 协作文档撰写 | [doc-coauthoring](../backend/app/official_skills/doc-coauthoring/SKILL.md) | Internal | 内部 |
| 可选 | 容器交付文档 | [dockerize-anything](../backend/app/official_skills/dockerize-anything/SKILL.md) | MIT | [milad-ahmd/dockerize-anything@f97a2a4eb4](https://github.com/milad-ahmd/dockerize-anything/tree/f97a2a4eb4f33d5467f86fc67a24d132a21d5bee) |
| 办公 | Word 正式文档 | [docx](../backend/app/official_skills/docx/SKILL.md) | Apache-2.0 | [anthropics/skills@c82f95bc9d](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0) |
| 研发 | 研发交付主干 | [engineering-workflow](../backend/app/official_skills/engineering-workflow/SKILL.md) | MIT | [obra/superpowers@522986dabe](https://github.com/obra/superpowers/tree/522986dabe61efd8bee711a6ffe30df679cf6195) |
| 可选 | 缺陷修复工单 | [fix-bug](../backend/app/official_skills/fix-bug/SKILL.md) | MIT | [obra/superpowers@522986dabe](https://github.com/obra/superpowers/tree/522986dabe61efd8bee711a6ffe30df679cf6195) |
| 办公 | 会议纪要与决议 | [meeting-notes](../backend/app/official_skills/meeting-notes/SKILL.md) | Internal | 内部 |
| 可选 | 纪要转任务单 | [meeting-notes-to-tickets](../backend/app/official_skills/meeting-notes-to-tickets/SKILL.md) | MIT | [milad-ahmd/meeting-notes-to-tickets@0df3219fb4](https://github.com/milad-ahmd/meeting-notes-to-tickets/tree/0df3219fb4373e95d855dbaec0161a315f30ccf5) |
| 办公 | 企业办公交付主干 | [office-workflow](../backend/app/official_skills/office-workflow/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 办公 | PDF 阅读与交付 | [pdf](../backend/app/official_skills/pdf/SKILL.md) | Apache-2.0 | [anthropics/skills@c82f95bc9d](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0) |
| 办公 | PowerPoint 汇报制作 | [pptx](../backend/app/official_skills/pptx/SKILL.md) | Apache-2.0 | [anthropics/skills@c82f95bc9d](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0) |
| 可选 | PR 只读审阅 | [pr-review](../backend/app/official_skills/pr-review/SKILL.md) | MIT | [mthines/agent-skills@26b2af9890](https://github.com/mthines/agent-skills/tree/26b2af98904a44f56a046299223ab09ccbb37864) |
| 可选 | 产品管理任务分流 | [product-management](../backend/app/official_skills/product-management/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 研发 | React 与 Next.js 性能走查 | [react-best-practices](../backend/app/official_skills/react-best-practices/SKILL.md) | Internal | [vercel-labs/agent-skills@18e8440f8e](https://github.com/vercel-labs/agent-skills/tree/18e8440f8e9eebe072fe1617bf19af957e942a97) |
| 可选 | 评审反馈闭环 | [review-loop](../backend/app/official_skills/review-loop/SKILL.md) | MIT | [mthines/agent-skills@26b2af9890](https://github.com/mthines/agent-skills/tree/26b2af98904a44f56a046299223ab09ccbb37864) |
| 可选 | 产品路线图更新 | [roadmap-update](../backend/app/official_skills/roadmap-update/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 可选 | 迭代计划编排 | [sprint-planning](../backend/app/official_skills/sprint-planning/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 可选 | 查询性能分析 | [sql-optimizer](../backend/app/official_skills/sql-optimizer/SKILL.md) | MIT | [milad-ahmd/sql-optimizer@e94c331b71](https://github.com/milad-ahmd/sql-optimizer/tree/e94c331b710090fdad6ff5a1a2e7f22f9195a600) |
| 可选 | 跨部门项目汇报 | [stakeholder-update](../backend/app/official_skills/stakeholder-update/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 研发 | 系统化根因定位 | [systematic-debugging](../backend/app/official_skills/systematic-debugging/SKILL.md) | MIT | [obra/superpowers@522986dabe](https://github.com/obra/superpowers/tree/522986dabe61efd8bee711a6ffe30df679cf6195) |
| 办公 | 待办与日程管理 | [task-management](../backend/app/official_skills/task-management/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 研发 | 测试驱动开发 | [test-driven-development](../backend/app/official_skills/test-driven-development/SKILL.md) | MIT | [obra/superpowers@522986dabe](https://github.com/obra/superpowers/tree/522986dabe61efd8bee711a6ffe30df679cf6195) |
| 可选 | Web 体验检查 | [web-design-guidelines](../backend/app/official_skills/web-design-guidelines/SKILL.md) | Internal | 内部 |
| 可选 | 需求规格说明 | [write-spec](../backend/app/official_skills/write-spec/SKILL.md) | Apache-2.0 | [anthropics/knowledge-work-plugins@ac1fedc80c](https://github.com/anthropics/knowledge-work-plugins/tree/ac1fedc80c3113d3e2dee55b7c5a17ff887d0c25) |
| 办公 | Excel 数据工作簿 | [xlsx](../backend/app/official_skills/xlsx/SKILL.md) | Apache-2.0 | [anthropics/skills@c82f95bc9d](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0) |

## 能力范围

render_office 使用受限参数生成全新文件。支持分节 Word 文档与表格、静态 Excel 工作表、可编辑文字型 PPT 和中文 PDF 简报。不会覆盖现有文件。PDF 使用阅读器的标准中文字体映射。未实现复杂模板原样编辑、宏、公式重算、OCR、签章等功能。

env-secrets-guard 和 dependency-doctor 未作为独立工具上架。工号与 SMB 权限映射、企业连接器联调、Docker 镜像交付不属于本步骤。

本步骤只检查配置、动效和独立组件。原生员工实际完成研发和办公任务待 Step 3。
