<p align="center"><img src="frontend-enterprise/src/assets/bluejay.svg" width="84" alt="蓝鸦"></p>

# Bluejay v2 · 企业智能体工作台

把需求交给数字员工，在同一个会话里查看执行过程、核对结果、下载交付物。

[下载 Windows 预览版](https://github.com/INORIergai/bluejay-v2/releases/tag/bluejay-v2.0.0-rc1) · [试用说明](Bluejay-acceptance/RC1.md) · [Docker 安装与升级](INSTALL.md)

## 从一件小事开始

| 数字员工 | 可以直接试的任务 | 如何核对 |
| --- | --- | --- |
| 全栈工程师 | 写一个进度百分比函数，处理总量为零的情况，并附变更说明。 | 下载代码，检查零值分支，再对照评审说明。 |
| 办公助手 | 把本周例会笔记整理成 Word，按负责人、行动项、截止日期列出表格。 | 在任务侧栏预览摘录，下载原件核对表格。 |

先用虚构材料试跑。打开右上角的「任务」查看进度和生成文件。Office 文件显示摘录，HTML 以源码展示。模型生成的内容请在使用前复核。

## 本机试用

1. 从发布页下载 Windows x64 预览包，按试用说明解压并启动。升级前请停止旧服务并备份用户目录下的 `.bluejay-v2`。
2. 首次启动时设置管理员密码。打开 [本机工作台](http://127.0.0.1:8787/)，由管理员配置可用模型。
3. 选择数字员工并发送任务。个人工作区与官方技能目录分开管理。企业共享盘需要单独配置和验收。

## 开发进度

当前 Windows 预览包为 RC1。开发分支已加入蓝鸦思考与执行动效，正在验证容器部署和 Dify 应用接入。容器工作区不会自动获得员工电脑上的文件权限。

[本机验收记录](Bluejay-acceptance/Local-v2.md) · [共享目录验收步骤](Bluejay-acceptance/SMB.md)

## 来源与许可

Bluejay v2 基于 StaffDeck 开发，保留上游版权及 [Apache 2.0 许可证](LICENSE)。另见[第三方声明](harness-engine/THIRD_PARTY_NOTICES.md)。
