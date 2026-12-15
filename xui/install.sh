#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $EUID -ne 0 ]]; then
    echo '请使用 sudo bash xui/install.sh' >&2
    exit 1
fi
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || {
    echo '需要 Python 3.10 或更新版本。' >&2
    exit 1
}
src=$(cd -- "$(dirname -- "$0")" && pwd -P)
app=/opt/urnetwork-xui
cfg=/etc/urnetwork-xui
install -d -m 0755 "$app" "$app/xui" "$app/xui/web"
install -d -m 0700 "$cfg"

if [[ ! -e "$cfg/xui.env" ]]; then
    if [[ ! -t 0 || ! -t 1 ]]; then
        echo '非交互安装前请按 xui/.env.example 准备 /etc/urnetwork-xui/xui.env。' >&2
        exit 1
    fi
    read -r -s -p '3x-ui 完整面板地址（含安全入口，输入隐藏） ' panel
    printf '\n'
    read -r -s -p '3x-ui 管理 API Token（输入隐藏） ' token
    printf '\n'
    read -r -p '目标入站标签，多个用英文逗号隔开 [vless-ws-ur] ' tags
    tags=${tags:-vless-ws-ur}
    if [[ ! $panel =~ ^https?://[a-zA-Z0-9./:_~-]+$ || ! $token =~ ^[a-zA-Z0-9._~-]+$ || ! $tags =~ ^[a-zA-Z0-9.,_-]+$ ]]; then
        echo '请检查地址、Token 和标签。自定义参数请按模板预先准备 xui.env。' >&2
        exit 1
    fi
    password=$(/usr/bin/python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
    (
        set -o noclobber
        printf 'XUI_URL=%s\nXUI_TOKEN=%s\nXUI_INBOUND_TAGS=%s\nXUI_OUTBOUND_TAG=urnetwork-out\nPANEL_PASSWORD=%s\nLISTEN_PORT=28788\n' \
            "$panel" "$token" "$tags" "$password" > "$cfg/xui.env"
    )
    printf '请保存新控制台密码（仅本次显示） %s\n' "$password"
    unset password token
fi
chmod 0600 "$cfg/xui.env"
for file in __init__.py app.py services.py switcher.py web/index.html web/ui.js web/style.css; do
    install -m 0644 "$src/$file" "$app/xui/$file"
done
install -m 0644 "$src/urnetwork-xui.service" /etc/systemd/system/urnetwork-xui.service
systemctl daemon-reload
systemctl enable urnetwork-xui.service
systemctl restart urnetwork-xui.service
sleep 1
systemctl is-active --quiet urnetwork-xui.service || {
    echo '启动失败，请检查 journalctl -u urnetwork-xui.service -n 20' >&2
    exit 1
}
echo '控制台已启动，默认监听 127.0.0.1:28788。请按文档通过 SSH 隧道或 HTTPS 访问。'
