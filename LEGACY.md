# urnetwork-hy2-gateway

> 这是独立 Hysteria2 旧版网关。[新版 3x-ui 换国控制台](xui/README.md) 使用独立的安装入口。旧版一键换国会删除账号下已有的托管代理，请避免和新版或其他设备共用同一账号操作代理。请勿在公开消息中粘贴密码或令牌。

将 **URnetwork**（免费档 30 GiB/天，去中心化社区住宅出口）以**零额外转发容器**的方式接入 **Hysteria2** 服务端的超轻量开源控制面板。

> 纯 Python 3 标准库单文件实现（零第三方依赖），常驻内存仅 ~15 MB，专为 512 MB / 1 GB 内存 VPS 优化。

## 架构特点

```text
数据面（零中间转发损耗，延迟最优）：
Clash Verge (Mihomo) ──► Hysteria2 (:38443 / UDP端口跳跃) ──► URnetwork 免费 HTTPS 托管代理 ──► 目标网站

控制面（纯 Python 3 标准库，常驻 ~15 MB）：
https://ur.yourdomain.com (Caddy 自动 HTTPS)
  └── 127.0.0.1:28787 (urnetwork-gateway.service)
        ├── 调 api.bringyour.com 删旧建新（适配免费档 1 活跃代理限制）
        ├── 原子更新 /etc/hysteria/config-urnetwork.yaml 并热重载 Hysteria2
        └── GET /sub/<SUB_TOKEN>.yaml 自动下发 Clash Verge 订阅配置
```

## 核心特性

- **零第三方依赖**：仅依赖 Python 3.10+ 标准库，单文件 `app.py` 即可运行。
- **支持 3 种凭据导入方式**：
  1. URnetwork 邮箱/手机号 + 密码登录（`POST /auth/login-with-password`）
  2. 直接粘贴 `by_jwt` / `urn_` API Key，或兑换一次性登录码（`POST /auth/code-login`）
  3. 零登录兜底：直接粘贴 `https://ur.io/app/proxies` 生成的免费 HTTPS 代理 URL
- **适配免费档 1 个活跃代理限制**：切换国家/城市时自动先删除旧代理再创建新代理，并自动热重载 Hysteria2、通过 `ipinfo.io` 实测新出口 IP 与 ISP。
- **内置 Clash Verge（Mihomo）在线订阅**：支持带随机 `SUB_TOKEN` 的安全订阅路径，自动配置 `fake-ip-filter` 防环路。
- **安全加固**：管理面板强制密码登录 + `HttpOnly` Session Cookie，推荐仅监听 `127.0.0.1` 并由 Caddy / OpenResty 提供 HTTPS 反代。

## 快速部署

### 方式一：AI Agent 全自动一键部署
直接打开本项目中的 [`DEPLOY_FOR_GPT.md`](./DEPLOY_FOR_GPT.md)，填入你的 VPS IP、root 密码和域名，发给任意具备终端能力的 AI Agent 即可完成全套部署与验收。

### 方式二：手动安装（Linux VPS）

```bash
git clone https://github.com/futureManOne/urnetwork-hy2-gateway.git
cd urnetwork-hy2-gateway
chmod +x install.sh
sudo ./install.sh
```

然后编辑 `/etc/urnetwork-gateway/gateway.env`，设置强密码 `PANEL_PASSWORD`、你的 Hysteria2 参数与 `SUB_TOKEN`，重启服务即可：

```bash
sudo systemctl restart urnetwork-gateway
```

配合 Caddy 自动 HTTPS 反代示例（`/etc/caddy/Caddyfile`）：

```caddyfile
ur.yourdomain.com {
    reverse_proxy 127.0.0.1:28787
}
```

## 开源协议

[MIT License](./LICENSE)
