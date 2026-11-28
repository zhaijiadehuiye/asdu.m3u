#!/usr/bin/env bash
# ==============================================================================
# 腾讯云服务器（或其他 Linux VPS）一键全自动部署 IPTV 监听守护服务
# 支持系统: TencentOS / CentOS / Ubuntu / Debian / Rocky / AlmaLinux
# 特点: 自动检测安装 Python3、注册 systemd 守护进程、开机自启、崩溃重启、全天候秒级同步
# ==============================================================================

set -e

# 确保以 root 权限运行
if [ "$(id -u)" -ne 0 ]; then
    echo "请使用 sudo 或 root 用户运行此脚本！例如: sudo bash $0"
    exit 1
fi

TOKEN="$1"

echo "=========================================================="
echo "    腾讯云服务器 IPTV 直播源变动秒级监听服务一键部署"
echo "=========================================================="

# 若未传参则提示输入 Token
if [ -z "$TOKEN" ]; then
    echo -n "请输入你的 GitHub Personal Access Token: "
    read -r TOKEN
fi

if [ -z "$TOKEN" ]; then
    echo "错误: 未输入 Token，部署终止。"
    exit 1
fi

# 1. 自动检测并安装 Python 3
echo "[1/5] 检查 Python 3 环境..."
if ! command -v python3 &>/dev/null; then
    echo "未检测到 Python 3，正在自动安装..."
    if command -v apt-get &>/dev/null; then
        apt-get update -y && apt-get install -y python3 curl
    elif command -v yum &>/dev/null; then
        yum install -y python3 curl
    elif command -v dnf &>/dev/null; then
        dnf install -y python3 curl
    else
        echo "未识别的包管理器，请先手动安装 Python 3。"
        exit 1
    fi
fi

PYTHON_BIN="$(which python3)"
echo "Python 3 路径: $PYTHON_BIN"

# 2. 创建部署目录
INSTALL_DIR="/opt/m3u-watcher"
echo "[2/5] 初始化服务目录 $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR"

# 3. 部署监听脚本 (优先使用本地文件，否则从多源下载)
SCRIPT_TARGET="$INSTALL_DIR/watch_upstream.py"
DIRNAME="$(dirname "$0")"

if [ -f "$DIRNAME/watch_upstream.py" ]; then
    cp "$DIRNAME/watch_upstream.py" "$SCRIPT_TARGET"
elif [ -f "./scripts/watch_upstream.py" ]; then
    cp "./scripts/watch_upstream.py" "$SCRIPT_TARGET"
else
    echo "从远程镜像拉取最新监听脚本..."
    # 针对国内服务器的多镜像重试策略
    curl -fsSL --connect-timeout 8 "https://cdn.jsdelivr.net/gh/zhaijiadehuiye/asdu.m3u@main/scripts/watch_upstream.py" -o "$SCRIPT_TARGET" || \
    curl -fsSL --connect-timeout 8 "https://raw.githubusercontent.com/zhaijiadehuiye/asdu.m3u/main/scripts/watch_upstream.py" -o "$SCRIPT_TARGET" || \
    curl -fsSL --connect-timeout 8 "https://ghfast.top/https://raw.githubusercontent.com/zhaijiadehuiye/asdu.m3u/main/scripts/watch_upstream.py" -o "$SCRIPT_TARGET" || {
        echo "下载监听脚本失败，请检查网络连接。"
        exit 1
    }
fi

chmod +x "$SCRIPT_TARGET"

# 4. 安全保存 Token (权限 600，仅 root 可读)
echo "[3/5] 保存 Token 配置..."
TOKEN_FILE="$INSTALL_DIR/.watcher_token"
echo "$TOKEN" > "$TOKEN_FILE"
chmod 600 "$TOKEN_FILE"

# 5. 校验 Token 有效性
echo "[4/5] 验证 GitHub Token 权限与有效性..."
USER_LOGIN=$(curl -s -H "Authorization: Bearer $TOKEN" "https://api.github.com/user" | grep '"login"' | head -n 1 | awk -F'"' '{print $4}' || true)
if [ -n "$USER_LOGIN" ]; then
    echo "✓ 验证通过！关联 GitHub 用户名: @$USER_LOGIN"
else
    echo "⚠️ 提示: Token 验证未能直接返回用户名（可能是网络短暂超时或 Token 权限受限），服务将继续安装。"
fi

# 6. 配置 systemd 守护进程
SERVICE_FILE="/etc/systemd/system/m3u-watcher.service"
echo "[5/5] 创建系统守护服务 $SERVICE_FILE ..."

cat << EOF > "$SERVICE_FILE"
[Unit]
Description=IPTV Upstream Realtime Watcher
After=network.target network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$INSTALL_DIR
Environment="PYTHONUNBUFFERED=1"
ExecStart=$PYTHON_BIN $SCRIPT_TARGET --interval 60
Restart=always
RestartSec=10
StandardOutput=append:/var/log/m3u-watcher.log
StandardError=append:/var/log/m3u-watcher.log

[Install]
WantedBy=multi-user.target
EOF

# 7. 启动并设置开机自启
systemctl daemon-reload
systemctl enable m3u-watcher.service
systemctl restart m3u-watcher.service

sleep 2

if systemctl is-active --quiet m3u-watcher.service; then
    echo ""
    echo "=========================================================="
    echo "🎉 恭喜！IPTV 直播源秒级监听服务已在你的腾讯云服务器上成功启动！"
    echo "=========================================================="
    echo "运行状态: 正在后台 7x24 小时常驻监听 (开机自启、崩溃自动重启)"
    echo "轮询间隔: 60 秒检测一次上游变化"
    echo ""
    echo "常用运维命令:"
    echo "  ▶ 查看实时监听日志: tail -f /var/log/m3u-watcher.log"
    echo "  ▶ 查看服务运行状态: systemctl status m3u-watcher"
    echo "  ▶ 重启服务:         systemctl restart m3u-watcher"
    echo "  ▶ 停止服务:         systemctl stop m3u-watcher"
    echo "=========================================================="
else
    echo "⚠️ 服务启动异常，请运行 'journalctl -u m3u-watcher -e' 查看详细日志。"
    exit 1
fi
