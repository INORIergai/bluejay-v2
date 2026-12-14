# Bluejay v2 安装与升级

Windows 预览包请按 [RC1 试用说明](Bluejay-acceptance/RC1.md) 安装。以下命令适用于新版源码和由该源码构建的 Linux 容器。RC1 不含容器镜像。

## 准备镜像

在含有 `compose.yaml` 的目录使用 Docker Compose v2。先运行 `docker context show` 确认部署目标，选择以下一种方式。

### 从完整源码构建

```powershell
docker compose config --images
docker compose build
```

默认生成 `bluejay-v2:2.0.0-rc3`。根目录 Dockerfile 也支持 `docker build -t bluejay-v2:2.0.0-rc3 .`。构建需要基础镜像和软件包源，隔离环境应使用企业镜像源，或导入已构建的镜像。请勿使用旧的开发镜像覆盖本次构建。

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

## RC3 个人 M 盘与命令沙箱

浏览器不会把本机盘符交给容器。未挂载时请上传文件。仅供 IT 在 Linux amd64 试点。先在服务器用受限身份挂载员工本人的 SMB 子目录，按受信任的工号台账核对登录账号与 /api/auth/me 的 tenant_id 和 id，不接受对话中的身份声明。将以下内容另存为 compose.personal.yaml，替换示例源目录、租户及用户 ID。每人一条绑定，严禁直接挂整盘或共享根。保留原有 /data 卷。

~~~yaml
services:
  bluejay:
    volumes:
      - type: bind
        source: /srv/bluejay/employee-001
        target: /mnt/bluejay-m/tenant_demo/user_REPLACE
        read_only: true
        bind:
          create_host_path: false
~~~

先用 docker compose -f compose.yaml -f compose.personal.yaml config --volumes 检查卷名，再用相同的 -f 组合执行 up -d --no-build --wait。在线部署将 compose.yaml 换成 compose.ghcr.yaml。源目录必须已经挂载，UID 10001 需要只读权限，挂载中断后先停止服务再检查来源。撤权后移除对应绑定并重建容器。

在会话中明确要求用 bluejay_drive 列出 M:/download 或读取 M:/download/demo.txt。映射只对该用户生效。目录最多返回 100 项，文件仅支持 UTF-8 的 txt、md、csv、json，限 64 KiB。拒绝链接、其他盘符、越界路径和可写挂载。切换“仅限沙箱”禁用该工具。不会自动写回 M 盘，不支持员工电脑直连、统一密码或临时跨用户放行。

使用 docker compose exec bluejay /app/harness-engine/native/landlock-run/packages/linux-x64/bin/landlock-run --probe 检查内核。若拒绝或没有完整强制执行，请先让 IT 验证内核和容器配置。不要启用特权模式。RC3 命令入口仅允许默认 /data/workspaces 下当前会话内只读的 ls、pwd、cat、wc、head、tail 和有限选项。文件生成走原有工作区工具。宿主机不支持 Landlock 时保留拒绝行为。
