# Bluejay V2 RC8 内网安装、升级与验收

## 安装顺序

1. 在内网 Linux x86_64 主机核对 SHA256SUMS。使用支持 Compose v2 的 Docker，准备独立数据卷及仅运维可读的凭据。离线部署只需导入镜像，禁止在业务主机拉取依赖。执行下文的加载与启动命令。
2. 默认 HTTP 监听宿主回环地址 8787。由受信内网反向代理提供 HTTPS，员工访问 /chat/。独立管理站解压到另一内网站点根目录，将该站点 /api/ 路径原样反向代理到同一后端，仅允许管理员网络访问。员工与管理员分别登录。初始安装后从运行环境移除首次口令，保留已生成的安装密钥。
3. 可选的 compose.tls.yaml 随基础文件叠加使用。设置 BLUEJAY_TLS_HOST 为内网 DNS 名，BLUEJAY_TLS_BIND 和 BLUEJAY_TLS_PORT 默认为回环地址和 8443。通过受控渠道分发 employee-tls 卷内 tls/root.crt，独立比对启动日志的 SHA256。保密并备份该卷中的私钥，不要把它复制到客户端。使用企业证书时可改由现有内网代理终止 TLS。
4. 个人目录只选一种叠加文件。compose.personal.read.yaml 仅允许只读，compose.personal.write.yaml 另要求预建本人 _agent_output 目录并允许服务账号 UID 10001 写入。BLUEJAY_PERSONAL_ROOT 为服务器挂载的个人子目录，BLUEJAY_TENANT_ID 和 BLUEJAY_USER_ID 必须对应已登录用户。服务端挂载与桌面手动授权相互独立。
5. Windows x64 先退出旧版，保留原安装包及用户设置，安装 Alpha 5，在连接设置输入内网 HTTPS 地址。遇到异常先退出，保留工作文件，再用原版安装包和备份配置恢复。在重试可能写文件的操作前核对目标目录。

## 先用隔离副本升级

停止副本写入，备份数据库、配置与原密钥，验证备份可恢复。保留原版本镜像。使用副本调用 app.db.database.init_db，核对 SQLModel.metadata.create_all 注册表和既有列。建表不会自动修正同名旧表的列类型。遇到不兼容结构先停止升级并核对版本。回退时一并恢复同一快照的数据库、配置、密钥及程序。

|模型或表|核验内容|
|---|---|
|DifyApp|agent_id、tenant、name、endpoint、encrypted、mode 六列。重复启动不覆盖冲突或恢复停用员工|
|DifyConflictBackup|管理员处置冲突前的快照，按租户与操作人追溯，禁止导出密钥|
|UserQuota、TokenCall、UsageCorrection|按 UTC 自然月核对限额、调用占位与补录，未知用量单列，带 meter_id 的历史事件不重复计量|
|bluejay_dify_server、bluejay_dify_policy|服务注册与应用授权分开，核对租户、员工、部门与资源|
|bluejay_dify_session、bluejay_dify_turn|核对账号、会话、应用绑定，调岗或撤权后重试历史会话|
|bluejay_mcp_use|检查受管调用凭证重复使用被拒绝|

并发测试应覆盖同账号多窗口和跨月。限额检查发生在调用前，最终用量可能超过余额。不要把未知用量填零或改写历史审计。

停写后用 docker compose stop 停服务。记录项目名和镜像 ID，完整复制原卷、配置及所有挂载业务文件，单独保存凭据。在验收主机以同名项目及复制卷验证登录、部门、会话、模型和应用绑定。原版 RC7 应保留旧应用，加过多应用补丁的库应保留现场记录与限额。出现冲突时先核对备份，管理员在独立管理站逐项处理。禁止直接删除冲突行。

回退时停止新服务，保留故障快照。将同一时刻的升级前卷、密钥、业务文件和原版 Compose 恢复到隔离环境，导入原镜像，核对镜像 ID 后执行 docker compose up -d --no-build。登录检查历史消息及原应用凭据可用性，再恢复业务访问。不要让旧程序打开迁移后的卷，也不要用 down -v 删除数据。

## 只读业务查询

在服务端为 BLUEJAY_READONLY_QUERIES 提供如下结构，替换租户与内网地址。凭证由服务运行环境注入。出站只放行指定内网服务。

    {"tenant_demo":{"prices":{"readonly":true,"credential_env":"BLUEJAY_PRICES_SECRET","endpoint":"<内网只读查询 HTTPS 地址>"}}}

应用配置绑定 prices 并明确授予资源。Dify HTTP 节点把 bluejay_delegate 仅作为 Bearer 凭证传给内网 POST /api/bluejay/dify/query，禁止放入模型上下文、回答、追踪或日志。委托有效期 120 秒，绑定租户、用户、应用、授权指纹和操作。请求示例为 {"operation":"prices","resource":"甲"}。空资源表示所有已授权资源。上游按 {"rows":[{"resource":"甲","price":120}]} 返回，业务服务仍须独立执行身份及权限检查。

受管 MCP 在 BLUEJAY_MANAGED_SERVICES 对应服务中配置 tenant、workspace、credential_env，broker 指向内网 /api/bluejay/adapter，url 指向 /api/bluejay/adapter/mcp。设置 dify_tools 为 {"review":"<agent_id>"} 并将 review 列入 readonly_tools。仅接入经审核的只读流程。

## Linux 构建与交付

在受控构建机准备 Linux amd64 和内部软件镜像源。在干净的源码副本根目录放置 dsh-42235f12.tar.gz，来源提交 42235f1263a2e7bd2e07617d27f498dcbb77a261，SHA256 应为 a8d8272405fa27f59e688aaa9a3747f70c0ed8db6b47e54328a250ae69437c94。归档仅是构建输入。使用根 Dockerfile 的 app 目标。不要将测试目录、服务器配置、数据库、密钥或本地交接打入构建上下文。

    docker build --target app -t bluejay-v2:2.0.0-rc8 .
    docker compose config --quiet
    docker save -o bluejay-v2.tar bluejay-v2:2.0.0-rc8

生产构建由 prepare.py 读取 BLUEJAY_DSH_ARCHIVE，经 candidate.py 校验归档及工具链，runtime.py 仅复制清单中的 sdk-minimal 运行资产和依赖许可证。镜像使用 Node 26.13.1、DSH 0.3.0-rc.5 和原生 Landlock。员工任务需要 Linux x86_64 上可用的 Landlock ABI 4 或更新版本。不满足时停止部署并核对内核，禁止关闭隔离。原有仓内引擎及 REF 用于 RC7 对照。更换引擎须重新验证导入清单、许可证和实际工具调用。

在隔离验收主机验证附件摘要后加载镜像。首次启动前从内网凭据管理注入 BLUEJAY_INITIAL_ADMIN_PASSWORD，已有数据库沿用原密钥与账号。禁止在命令历史或配置文件内写入口令。保留原 Compose 项目名称、数据卷和个人目录映射。

    docker load -i bluejay-v2.tar
    docker compose up -d --no-build
    docker compose exec bluejay node /app/harness-engine/apps/cli/lib/bin.js --version
    docker compose exec bluejay /usr/local/bin/bluejay-landlock --probe

员工服务默认只绑定回环端口。IT 可为隔离测试指定 BLUEJAY_HTTP_BIND 和 BLUEJAY_HOST_PORT。HTTP 传输明文，仅使用测试账号与脱敏数据。管理站单独部署至内网 HTTPS 静态站点，使用同源内网反向代理转发 /api/。不得将管理站加入桌面安装目录。单点登录、受管服务保持 HTTPS。后端使用内部 CA 时，将公开信任链只读挂载到容器，并将 BLUEJAY_INTERNAL_CA 指向容器内文件。业务凭据单独注入与 credential_env 同名的变量。

## 可选的内网 HTTPS

指定 BLUEJAY_TLS_HOST 为企业内部 DNS 名称，BLUEJAY_TLS_BIND 为经批准的内网接口地址，BLUEJAY_TLS_PORT 默认 8443。不要将员工 TLS 端口误作管理端入口。保持后端 HTTP 端口只绑定回环。

    docker compose -f compose.yaml -f compose.tls.yaml up -d --no-build
    docker compose -f compose.yaml -f compose.tls.yaml logs employee-tls
    docker compose -f compose.yaml -f compose.tls.yaml cp employee-tls:/data/tls/root.crt ./bluejay-root.crt

核对导出的公开证书 SHA256 与控制台打印值。由 IT 通过可信渠道分发和安装该公开根证书。根私钥和服务私钥只存放在独立 employee-tls 卷，禁止复制入客户端或发布包。服务每日检查 90 天叶证书，剩余 30 天时续签。根证书有效期五年，提前至少 100 天安排更换。更换主机名或信任根须使用独立新卷并验证后切换，勿覆盖原卷。异常证书应拒绝连接。

## 验收进度

|验收项|本机证据与后续检查|
|---|---|
|内核和工具|断网重建、真实 Node 进程、首段先于末段、十步任务、权限及取消已在临时 Linux 根验证。模型为脚本服务|
|Dify 与 MCP|本机 TLS 委托、JSON-RPC 调用及模拟 Dify SSE 通过。仍需公司对真实多应用、分权、调岗、文件网关联调|
|员工端与桌面|四种宽度、侧栏、长表格、图表、PDF 翻页和源码切换已在浏览器验证。Windows 新装及升级使用模拟登录与服务。仍需实际域账号和共享盘|
|交付目录|合成个人只读挂载与独立可写输出目录已验证拒绝、重放、同名及 Word、Excel 内容回读|
|未完成的发布条件|本机已用候选镜像验证全新安装、重启、恢复及两类合成 RC7 数据的升级与回退。发布以同提交产物的随包报告和摘要为准|

在业务系统侧独立核对每次查询的员工身份、授权范围与审计结果。验收时不要使用实际员工文件或在截图中暴露服务地址、凭据和业务数据。
