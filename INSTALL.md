# Bluejay v2 安装与升级

**RC8 部署请使用同批预发布附件内的 INSTALL.md、SHA256SUMS 和 Compose 文件。** 源码参考 [RC8 验收说明](RC8-ACCEPTANCE.md) 和 [版本与迁移记录](UPSTREAM.md)。下文仅供 RC5 历史环境查阅，勿混用镜像标签或覆盖现有卷。

本版 Web 服务使用 Linux amd64。离线部署在发布附件所在目录执行 `docker load -i bluejay-v2.tar`，配合本版 compose.yaml 使用。Windows 客户端另见 desktop/README.md。桌面端连接同一服务，岗位与技能由服务端加载。请先备份数据卷，保留原项目名、卷、密钥和管理员设置。

## RC5 更新

首次启动自动增加 10 个电子制造岗位和 4 个制造技能。RC4 原有管理设置与同名技能目录保留。预置标记为 .bluejay-presets-v2.json。部署后检查数字员工广场和技能绑定。新增 desktopsnapshot 表供桌面端自愿同步内网快照。

对话左下角“＋ → 操作电脑”内置单帧画面预览与本机文本处理，无需另装 StaffDeck 插件。浏览器截屏需要 HTTPS 或回环地址，不可用时选择已有截图。确认上传后再点发送，图片理解需要支持视觉的内网模型。选择本机文本文件可发给当前员工编辑，采纳后另存副本。不会自动接管任意应用的鼠标和键盘。

## 准备镜像

在含有 `compose.yaml` 的目录使用 Docker Compose v2。先运行 `docker context show` 确认部署目标，选择以下一种方式。

### 从完整源码构建

```powershell
docker compose config --images
docker compose build
```

默认生成 `bluejay-v2:2.0.0-rc5`。根目录 Dockerfile 也支持 `docker build -t bluejay-v2:2.0.0-rc5 .`。构建需要基础镜像和软件包源，隔离环境应使用企业镜像源，或导入已构建的镜像。请勿使用旧的开发镜像覆盖本次构建。

### 从内网仓库拉取

只需新版 compose.yaml 和管理员提供的完整镜像地址。请使用已推送的固定版本或摘要。当前没有公开的官方镜像地址。

```powershell
$env:BLUEJAY_IMAGE = Read-Host '内网仓库完整镜像地址'
docker compose pull --policy always
```

也可使用 `docker pull $env:BLUEJAY_IMAGE`。离线交付使用 `docker load -i` 导入归档后，把 BLUEJAY_IMAGE 设为导入的镜像名和标签。保留此设置供后续重建使用。默认启动不自动拉取。

## 首次启动

仅绑定本机回环地址。默认端口 8787，若本机已有服务，可先设置 `$env:BLUEJAY_HOST_PORT = '18788'`。下列命令适用于 PowerShell 7。初始密码至少 12 个字符，至少 8 种不同字符，首尾不能有空白。没有预设密码。

```powershell
$env:BLUEJAY_INITIAL_ADMIN_PASSWORD = Read-Host '首次 admin 密码' -MaskInput
try {
    docker compose up -d --no-build --wait --wait-timeout 120
    if ($LASTEXITCODE -ne 0) { throw '请检查 docker compose logs bluejay' }
} finally {
    Remove-Item Env:BLUEJAY_INITIAL_ADMIN_PASSWORD -ErrorAction SilentlyContinue
}
docker compose up -d --no-build --force-recreate --wait --wait-timeout 120
```

第二次启动复用数据卷，清除首次容器配置中的密码。不要将密码写入仓库、.env 或命令历史。容器管理者在首次启动期间可以查看容器环境变量。

打开 [工作台](http://127.0.0.1:8787/chat/)，按实际映射端口调整，使用 admin 登录。用 `docker compose ps` 检查健康状态。容器中的 localhost 指向容器自身，访问模型网关请使用容器可达的企业地址。

## 升级和数据

默认项目名为 bluejay，命名卷 bluejay_bluejay-data 挂载到 /data，保存数据库、安装密钥、技能和工作区。停止服务后备份整个卷，保留原镜像版本。不要执行 `docker compose down -v`。

只更新镜像时保持项目名、卷名及端口设置不变，重新构建或拉取后运行 `docker compose up -d --no-build --wait`。已有管理员的密码不会重置。遇到意外的首次密码提示先检查卷挂载。旧版其他项目的卷和 Windows 用户目录不会自动迁移，请勿直接混用。

## RC4 个人 M 盘

默认不挂载。服务端不会连接员工本机磁盘。由 IT 使用受限 SMB 身份在服务器挂载本人专属目录。禁止使用整盘、共享根、管理员凭据或可被其他员工替换的父目录。按工号核对受信任账号与 /api/auth/me 的 tenant_id、id，目录映射使用系统用户 ID。不要把 SMB 密码写进 Compose 或对话。

以下为单人 Bash 示例。在主机预先建立本人目录和 _agent_output 子目录。只读方案用 compose.personal.read.yaml，写入方案用 compose.personal.write.yaml，二者只选一个。写入方案仍要求个人根为只读，仅额外将同一个人的 _agent_output 子目录挂载为可写，UID 10001 需有对应权限。若 Docker、WSL 或 SMB 不支持这样的嵌套挂载，保持只读。不要改成可写根目录。

~~~bash
export BLUEJAY_PERSONAL_ROOT=/srv/bluejay/employee-001
export BLUEJAY_TENANT_ID=tenant_demo
export BLUEJAY_USER_ID=user_REPLACE
docker compose -f compose.yaml -f compose.personal.write.yaml config --volumes
docker compose -f compose.yaml -f compose.personal.write.yaml up -d --no-build --wait
~~~

在线版把 compose.yaml 换为 compose.ghcr.yaml。多人部署时按模板为每位用户添加独立绑定，目标路径和源目录均不可复用。重建前核对数据卷及挂载来源。断开或撤权后先停止服务核查，移除对应配置并重建。未挂载时可继续使用上传、下载。

在交付物旁选择「保存到 M 盘」，输入文件名或已有子目录下的文件名，核对来源和目标后点击「仅允许本次」。需要目录时先单独新建并确认。也可要求员工使用 bluejay_drive_write。每次仅新建一个文件或目录，确认有效期十分钟。禁止覆盖、删除、跨用户和路径逃逸。切换「仅限沙箱」可停止授权。记录保存在 exportrequest，含本人、租户、会话、目标、摘要与结果。断网或写入出错时可能留下不完整文件，请先核对再另存，系统不会自动覆盖重试。

支持已发布的 docx、xlsx、pptx、pdf、txt、md、csv、json，最大 16 MiB。文本工具最多 65536 字符。M 盘读取仍仅支持不超过 64 KiB 的 UTF-8 文本，列目录最多 100 项。脚本命令仍限 Landlock 会话目录只读白名单，禁止特权容器。

## 账号及会话升级

先备份原数据卷。SQLite 首次启动自动加 department 列。工号仍是 username。HR 批量建号文件为无表头 UTF-8，按工号、姓名、部门、可选 OIDC subject 排列，用逗号或制表符分隔。旧三列文件请勾选旧格式。建号最多 500 行，已有账号只更新非空部门。「仅回填已有账号部门」最多 15000 行，不新增账号。兼职工号须先确认主部门并去重。预览后再确认。

默认关闭启动时的孤立会话清理。已删除会话不会自动恢复。若旧会话不可见，请在备份中按租户和用户 ID 核对 sessions 记录、关联员工及团队归属，检查前端筛选，勿关闭隔离或直接改归属。
