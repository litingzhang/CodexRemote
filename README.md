# Codex Remote

Codex Remote 是一个只保留网页模式的自托管远程 Codex 工作台。手机、平板或电脑浏览器只负责显示界面；读取文件、查看 Git 修改、运行 `codex exec` 都在服务器上的项目目录里完成。

## 功能

- 浏览服务器上配置好的项目目录。
- 打开和保存文本文件。
- 查看 `git status` 与左右对比 diff。
- 在浏览器里启动、继续或停止 Codex 任务。
- 可作为 PWA 安装到支持的移动浏览器。

## 一键启动

服务器需要先准备好：

- Linux/macOS 或其他可运行 Python 的环境。
- `python3`、`git`。
- 已安装并登录的 Codex CLI，命令名默认是 `codex`。
- 一个要远程操作的代码目录，例如 `/srv/code/my-project`。

克隆后运行一条命令即可启动：

```bash
git clone https://github.com/litingzhang/CodexRemote.git
cd CodexRemote
PROJECT_PATH=/srv/code/my-project ./start.sh
```

脚本会自动生成 `server/config.json`、创建随机 Token，并启动服务。终端会打印类似下面的信息：

```text
Token:   <random-token>
URL:     http://127.0.0.1:8765
```

在浏览器打开：

```text
http://服务器IP:8765
```

填入终端里打印的 Token，选择项目后即可使用。

## 常用部署参数

`start.sh` 支持用环境变量覆盖默认配置：

```bash
HOST=0.0.0.0 \
PORT=8765 \
PROJECT_NAME=main \
PROJECT_PATH=/srv/code/my-project \
TOKEN='replace-with-a-long-random-token' \
CODEX_BIN=codex \
./start.sh
```

参数说明：

- `PROJECT_PATH`：必须指向服务器上的真实代码目录；未设置时默认使用当前目录。
- `PROJECT_NAME`：网页里显示的项目名，默认 `main`。
- `TOKEN`：访问令牌；未设置时脚本每次启动会生成一个新的随机值。
- `HOST`：监听地址，默认 `0.0.0.0`，便于同一网络内其他设备访问。
- `PORT`：监听端口，默认 `8765`。
- `CODEX_BIN`：Codex CLI 命令或绝对路径，默认 `codex`。

## 手动配置

也可以复制示例配置后手动启动：

```bash
cp server/config.example.json server/config.json
python3 server/codex_remote_server.py --config server/config.json
```

示例配置：

```json
{
  "host": "0.0.0.0",
  "port": 8765,
  "token": "change-this-token",
  "codex_bin": "codex",
  "max_file_bytes": 1048576,
  "max_task_output_bytes": 200000,
  "projects": {
    "main": "/srv/code/your-project"
  }
}
```

## 后台运行

临时后台运行可以用：

```bash
PROJECT_PATH=/srv/code/my-project TOKEN='replace-with-a-long-random-token' nohup ./start.sh > codex-remote.log 2>&1 &
```

长期使用建议放到 `systemd`、反向代理或内网穿透工具后面。`systemd` 示例：

```ini
[Unit]
Description=Codex Remote
After=network.target

[Service]
Type=simple
WorkingDirectory=/opt/CodexRemote
Environment=PROJECT_PATH=/srv/code/my-project
Environment=TOKEN=replace-with-a-long-random-token
ExecStart=/opt/CodexRemote/start.sh
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
```

## 安全建议

- 不要把 `server/config.json`、Token、日志或本地项目路径提交到仓库。
- 使用足够长的随机 Token，并定期更换。
- 不建议把端口直接暴露到公网；优先放在 VPN、SSH 隧道、反向代理 TLS、Cloudflare Tunnel 或可信内网后面。
- 服务端拥有配置项目目录下的读写权限，也能在该目录执行 Codex 任务，请只配置你信任的目录。

## 项目结构

```text
server/codex_remote_server.py  # Python HTTP 服务和 API
server/config.example.json     # 示例配置
server/web/                    # 网页/PWA 前端
start.sh                       # 一键启动脚本
```
