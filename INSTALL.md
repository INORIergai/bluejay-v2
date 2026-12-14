# Bluejay v2 安装与升级

Windows 预览包请按 [RC1 试用说明](Bluejay-acceptance/RC1.md) 安装。以下命令适用于新版源码和由该源码构建的 Linux 容器。RC1 不含容器镜像。

## 准备镜像

在含有 `compose.yaml` 的目录使用 Docker Compose v2。先运行 `docker context show` 确认部署目标，选择以下一种方式。

### 从完整源码构建

```powershell
docker compose config --images
docker compose build
```

默认生成 `bluejay-v2:source`。根目录 Dockerfile 也支持 `docker build -t bluejay-v2:source .`。构建需要基础镜像和软件包源，隔离环境应使用企业镜像源，或导入已构建的镜像。请勿使用旧的开发镜像覆盖本次构建。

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
