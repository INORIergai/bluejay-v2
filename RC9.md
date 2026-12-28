# Bluejay RC9 私有部署和二次开发

升级前停止写入，备份卷、安装密钥、业务挂载、旧镜像与配置。先在隔离副本核对账号、应用密钥、历史消息、撤权和回退。旧库遇到冲突保留原记录并在独立管理站处理。不要将升级后的卷直接交给旧镜像。

## 在部署端配置

在服务端注入下列可选变量，重建容器后生效。不要提交真实地址、账号、补丁或密钥。默认不继承系统代理，不允许新增明文端点，拒绝回答中的未登记外链。

|变量|示例及范围|
|---|---|
|BLUEJAY_DIFY_HTTP_ORIGINS|逗号分隔的精确来源，如 http://dify.internal:9090,http://files.internal:9080 。不含路径，不支持通配符。应用登记地址仍要包含 /v1。仅在隔离网络启用，HTTP 会明文传输凭据和数据。由企业 DNS 和出站策略限制实际可达地址。|
|BLUEJAY_DIFY_PROXY|例如 http://proxy.internal:3128 。仅用于 Dify 参数、对话、上传和附件，不改变业务查询、模型或其他客户端。请确保该代理可达所有相关来源。HTTPS 保留证书校验。|
|BLUEJAY_ATTACHMENT_GATEWAY_URL|单个受信源，如 https://files.internal 。HTTP 还需登记上述来源。仅使用专门提供签名文件的网关，网关必须独立验证签名。|

聊天回答支持 Markdown 图片和附件，如 ![图](/files/example.png?sign=...) 或同一网关完整 URL。原查询串由后端转发，消息保存绑定账号、应用和授权范围的一小时加密票据。浏览器通过 POST /api/bluejay/dify/download 取件，不直接访问网关。单件上限 20 MiB，下载完成后复核权限，再返回 PNG、JPEG、GIF、WebP 或二进制下载。拒绝重定向、跨域、路径穿越、任意外链。结构化 Dify 文件继续走原服务的 /files/。变更网关后需重新生成。网关端也应关闭签名查询日志。

独立管理站随附 admin-web.zip。解压至独立管理 HTTPS 站点根目录，按包内 nginx.conf.example 配置同源 /api/，限制管理网访问。账号管理中搜索并选择成员，保存月限额或勾选隐藏员工，再以该成员验证。0 表示不限，管理员豁免。主站账号页提供指引。运行设置中的 SRT 开关不关闭受管内核隔离。

## 在内网构建机维护差异

使用 Python 3.12、Git、Docker 和内部依赖镜像。在干净的 RC9 源码检出根目录放入同批 dsh-42235f12.tar.gz。将审核过的 git diff 放在 vendor/patches/，例如 010-routing.patch、020-policy.patch。补丁具有构建代码权限，只接受可信来源。不要把凭据写进补丁。运行以下命令。

    python scripts/build-local.py --check
    python scripts/build-local.py
    BLUEJAY_IMAGE=bluejay-v2:2.0.0-rc9-local docker compose up -d --no-build

每次从 HEAD 新建临时源码树，按文件名字典序应用补丁，冲突立即退出。检查模式仅验补丁，不构建镜像。未提交的普通改动不会参与。镜像 /app/distribution/local-build.json 记录基线和每个补丁的 SHA-256。将该记录与测试结果、镜像摘要归档。补丁目录默认忽略，需在内部单独备份。应急修改运行中 JS 不受支持，启动版本号不能证明内容未被修改。

## 内核重建与任务边界

随附 deepseek-harness 源码提交 42235f1263a2e7bd2e07617d27f498dcbb77a261，归档 SHA-256 为 a8d8272405fa27f59e688aaa9a3747f70c0ed8db6b47e54328a250ae69437c94。根 Dockerfile 经 prepare.py 调用 backend/vendor/harness-v3 下的 candidate.py 与 runtime.py。固定 Node 26.13.1、pnpm 11.28.5、DSH 0.3.0-rc.5。私有内核改动可用补丁在 candidate.py 校验解包后、build 编译前应用经审核的源码差异。保留原始归档校验并独立记录差异摘要。

runtime-files.txt 是受审查的运行文件清单。升级时在隔离构建树跟踪最小 SDK 启动、对话和工具回归实际读取的文件，核对动态导入，按相对路径逐行维护清单。runtime.py 补齐包元数据、许可证和原生隔离程序，裁掉开发源码、无关包与供应商目录数据。重新跑版本检查、断网启动、工具、越界拒绝和现场业务样例。不要直接把整个开发树放进生产镜像。

exec_command 保持只读。不允许通用解释器。图表可用 ECharts 或 write_file 输出 SVG、HTML。PDF 可由浏览器打印导出。批量转换交给企业审核的固定操作服务，经授权的 Dify 工作流调用，限制输入、输出、超时并审计。不能将用户提供的脚本直接交给服务执行。
