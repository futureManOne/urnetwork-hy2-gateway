# URnetwork 动态住宅 IP + 双路 Hysteria2 全栈一键部署指南（AI Agent 执行版）

> 本文档专为 AI 编程/运维 Agent（如 GPT-6.3 等）设计，包含**已实测验证的架构、URnetwork 官方 Operator API 精确字段、避坑指南、完整源码与端到端验收标准**。
> 请先替换下方 3 项信息，然后整篇发给 AI Agent 自动执行即可。

```text
==================================================
【⚠️ 发送前请先替换下面 3 项信息】
==================================================
目标 VPS IP：<替换为你的 VPS 公网 IP>
VPS SSH 账号与密码：root；<替换为你的 root 密码>
Cloudflare 根域名：<替换为你的域名，例如 example.com>
Cloudflare API Token 或已登录的 cf CLI：<若本地已配置 cf CLI 可留空，否则填具备 Zone DNS Edit 权限的 API Token>
（可选）URnetwork 登录凭证：<可留空，部署完成后在 HTTPS 网页后台自行导入更安全>
==================================================
```

---

## 一、部署目标与最终架构

在一台干净的 Ubuntu/Debian VPS（≥ 512 MB / 1 GB 内存即可）上，以**最低内存占用（常驻仅 ~25 MB）与零流量转发损耗**的方式，部署双路 Hysteria2（UDP 端口跳跃）+ **URnetwork 免费动态住宅出口（30 GiB/天）** + **Caddy 自动 HTTPS 换国控制台** + **Clash Verge（Mihomo）在线 HTTPS 订阅**。

```text
数据面（零额外 Docker/SOCKS5 转发层，延迟最优）：
Clash Verge (Mihomo)
  ├── ⚡ VPS 原生高速  ──► Hysteria2 (:36443 / UDP 跳跃 36000-36999) ──► VPS 原生直连
  └── 🌍 URnetwork 出口 ──► Hysteria2 (:38443 / UDP 跳跃 38000-38999) ──► URnetwork 免费 HTTPS 托管代理

控制面（纯 Python 3 标准库单文件，零第三方依赖，常驻 ~15 MB）：
https://ur.<DOMAIN> (Caddy 自动 Let's Encrypt HTTPS)
  └── 127.0.0.1:28787 (urnetwork-gateway.service)
        ├── 网页后台一键导入 URnetwork 凭证、搜索全球在线节点、一键换国/换 IP
        ├── 调 api.bringyour.com 删旧建新 → 原子重写 /etc/hysteria/config-urnetwork.yaml → 热重启 Hysteria2
        └── GET /sub/<RANDOM_SUB_TOKEN>.yaml → 自动下发 Clash Verge 订阅配置
```

---

## 二、执行铁律与已验证避坑清单（AI 必须严格遵守）

1. **安全与脚本传参避坑**：
   - 所有管理员密码、Hysteria2 密码、`SUB_TOKEN` 必须使用 `secrets` 随机生成（≥ 18 位字母数字），禁止硬编码弱密码。
   - 若从 Windows 宿主机连接 VPS，统一使用 Python `paramiko` 通过 `stdin` 管道喂给远程 `bash -s`，严禁在 PowerShell 命令行中直接拼接含 `%`、`(`、`)`、`$` 的密码或长脚本。
   - 禁止在 VPS `/tmp` 或 `/root` 残留含明文密码的临时脚本；所有凭据文件权限必须 `chmod 600`。
2. **URnetwork API 核心避坑（血泪实测结论）**：
   - **不要使用 `ur.io/docs/sign-in-with-urnetwork`**（官方标明开发中未上线，`auth.bringyour.com` 无法解析）。必须使用已上线的 **Operator API**（`https://api.bringyour.com`）+ **Hosted HTTPS Proxies**。
   - **免费档限制**：每天 30 GiB，**活跃代理上限 = 1 个**（每分钟新建上限 5 次）。切换国家/地区时**必须先调 `GET /network/proxies` 获取已有 `client_id` 并调 `POST /network/remove-client` 删除旧代理，再调 `POST /network/auth-client` 新建代理**，否则会报 `client_limit_exceeded`。
   - **Token 大小写重复拼接 Bug（必防）**：`POST /network/auth-client` 返回的 `proxy_config_result.auth_token` 为**大写**，而 `https_proxy_url` 中的主机名前缀为**小写**。判断是否已包含 token 前缀时**必须转为小写比对（`hn.startswith(tok.lower() + ".")`）**，绝不能区分大小写，否则会把 token 拼两遍导致无法解析。
   - **出口 IP 归属地探测**：优先通过代理请求 `https://ipinfo.io/json`（可直接拿到 `ip`/`country`/`region`/`city`/`org`），仅在失败时回退到 `https://api.bringyour.com/my-ip-info`。
3. **网络内核调优铁律**：
   - `/etc/sysctl.d/99-bbr-tuning.conf` 必须写入 `net.ipv4.tcp_mtu_probing = 0`（严禁设为 `1`，防止跨境丢包下 MSS 塌缩导致握手卡死），同时开启 BBR 与 16 MB QUIC 缓冲。
4. **防火墙最小暴露原则**：
   - `urnetwork-gateway` 仅监听 `127.0.0.1:28787`，**禁止放行 `28787/tcp` 到公网**，仅允许通过 Caddy 反代的 `80/tcp` + `443/tcp`（HTTPS）访问。

---

## 三、分步执行指令（共 5 步）

### 步骤 1：绑定 Cloudflare DNS（灰云直连）

将以下 2 条 A 记录指向 `<VPS_IP>`，**均关闭小黄云（`proxied: false`）**：
- `direct.<DOMAIN>` → `<VPS_IP>`（专供 Hysteria2 UDP 端口跳跃）
- `ur.<DOMAIN>` → `<VPS_IP>`（供 Caddy 自动申请 Let's Encrypt HTTPS 证书并反代控制面板与 Clash 订阅）

**验收**：使用 Cloudflare DoH（`https://cloudflare-dns.com/dns-query?name=<HOST>&type=A`，请求头 `Accept: application/dns-json`）校验两个域名均返回 `<VPS_IP>`（不要用本机 DNS 校验，避免被本地代理 Fake-IP 干扰）。

---

### 步骤 2：VPS 系统底座调优与双路 Hysteria2 部署

通过 SSH 在 VPS 上执行以下操作（提前随机生成 `HY2_DIRECT_PASS` 与 `HY2_UR_PASS` 两个 24 位强密码）：

1. **Swap 检查**：若系统无 Swap 且物理内存 ≤ 1 GB，创建 1 GB `/swapfile` 并写入 `/etc/fstab`。
2. **BBR + QUIC 内核调优**：写入 `/etc/sysctl.d/99-bbr-tuning.conf` 并 `sysctl --system`：
   ```ini
   net.core.default_qdisc = fq
   net.ipv4.tcp_congestion_control = bbr
   net.core.rmem_max = 16777216
   net.core.wmem_max = 16777216
   net.ipv4.tcp_fastopen = 3
   net.ipv4.tcp_mtu_probing = 0
   ```
3. **安装 Hysteria2**：`curl -fsSL https://get.hy2.sh/ | bash`
4. **生成伪装自签证书**（EC prime256v1，CN & SAN 均为 `www.bing.com`，有效期 3650 天）：
   - 证书路径：`/etc/hysteria/bing.crt`（`644`）
   - 私钥路径：`/etc/hysteria/bing.key`（`600`）
5. **写入双路 Hysteria2 配置**：
   - `/etc/hysteria/config.yaml`：监听 `:36443`，密码 `HY2_DIRECT_PASS`，伪装 `https://www.bing.com/`，`outbounds` 为 `direct`（`mode: 4`）。
   - `/etc/hysteria/config-urnetwork.yaml`：监听 `:38443`，密码 `HY2_UR_PASS`，伪装 `https://www.bing.com/`，**`disableUDP: true`**（HTTPS 代理仅支持 TCP），初始 `outbounds` 为 `direct-fallback`（导入 URnetwork 代理后由控制面自动改写为 `type: http`, `url: "https://<token>.<host>:<port>"`, `insecure: false`）。
6. **配置 systemd 单元**：创建 `hysteria-server.service` 与 `hysteria-urnetwork.service` 并 `systemctl enable --now`。
7. **配置 UDP 端口跳跃与开机持久化**：
   - 自动检测默认网卡：`NIC=$(ip route show default | awk '{print $5; exit}')`
   - 添加 `iptables -t nat -A PREROUTING` 规则：
     - `udp dpts 36000:36999` → `REDIRECT --to-ports 36443`
     - `udp dpts 38000:38999` → `REDIRECT --to-ports 38443`
   - 创建 `hy2-porthop.service`（`Type=oneshot`, `RemainAfterExit=yes`）并 `systemctl enable`，确保重启后规则不丢失。
8. **配置 UFW 防火墙**：放行 `22/tcp`、`80/tcp`、`443/tcp`、`36000:36999/udp`、`38000:38999/udp`，确保未暴露 `28787/tcp`。

---

### 步骤 3：部署零依赖开源换国控制面板（`urnetwork-hy2-gateway`）

> 完整参考源码已开源在：`https://github.com/futureManOne/urnetwork-hy2-gateway`（可直接 `curl -fsSL https://raw.githubusercontent.com/futureManOne/urnetwork-hy2-gateway/main/app.py -o /opt/urnetwork-hy2-gateway/app.py` 拉取，无需手写）。

1. 在 VPS 上拉取或创建 `/opt/urnetwork-hy2-gateway/app.py`（纯 Python 3.10+ 标准库，无需 `pip install` 任何包），实现以下完整功能：
   - **面板鉴权**：读取 `PANEL_PASSWORD`，通过 `POST /api/panel-login` 签发 `HttpOnly; SameSite=Lax` Session Cookie；`GET /health` 返回 `{"ok": true, "hy2_status": "..."}`；`GET /sub/<SUB_TOKEN>.yaml` 返回 Clash Verge YAML。
   - **凭据持久化**：保存至 `/etc/urnetwork-gateway/state.json`（`chmod 600`），支持三种导入方式：
     - 账号密码：`POST https://api.bringyour.com/auth/login-with-password`（Body: `{"user_auth": "...", "password": "..."}`，从 `resp["by_jwt"]` 或 `resp["network"]["by_jwt"]` 提取 JWT）；
     - JWT / API Key 直接保存，或一次性登录码兑换：`POST https://api.bringyour.com/auth/code-login`（Body: `{"auth_code": "..."}`）；
     - 手动粘贴 `https://<token>.<host>:<port>` 立即写入 Hysteria2 并重载。
   - **全球节点搜索**：`POST https://api.bringyour.com/network/find-provider-locations`（Body: `{"query": "<英文国家或城市>"}`，无需鉴权即可调用，按国家优先、在线节点数降序排列）。
   - **一键换国 / 换 IP 流程**（`POST /api/switch`）：
     1. `GET /network/proxies`（Header: `Authorization: Bearer <token>`）遍历删除所有旧 `client_id`（`POST /network/remove-client`, Body: `{"client_id": "<uuid>"}`）；
     2. `POST /network/auth-client` 创建新代理：
        ```json
        {
          "description": "hy2-gateway-<timestamp>",
          "proxy_config": {
            "initial_device_state": {
              "location": {
                "connect_location_id": { "best_available": true }
              }
            }
          }
        }
        ```
        （若指定地区，则 `connect_location_id` 设为 `{"location_id": "<location_id>"}`。）
     3. 解析 `proxy_config_result` 组装 `https_proxy_url`（**务必小写比对防重复拼 token**）：
        ```python
        def build_https_proxy_url(pcr: dict) -> str:
            url = (pcr.get("https_proxy_url") or "").strip()
            auth_token = (pcr.get("auth_token") or "").strip()
            host = (pcr.get("proxy_host") or "").strip()
            port = pcr.get("https_proxy_port") or 443
            if url:
                parsed = urllib.parse.urlparse(url)
                hn = (parsed.hostname or "").lower()
                tok_l = auth_token.lower()
                if tok_l and hn and not hn.startswith(tok_l + "."):
                    return f"https://{tok_l}.{hn}:{parsed.port or port}"
                return url
            if auth_token and host:
                return f"https://{auth_token.lower()}.{host}:{port}"
            return ""
        ```
     4. 原子覆盖 `/etc/hysteria/config-urnetwork.yaml`（保留原有密码与 TLS 配置，仅替换 `outbounds` 为 `type: http`, `url: "<proxy_url>"`, `insecure: false`），执行 `systemctl restart hysteria-urnetwork`；
     5. 通过 `curl -sS --max-time 15 -x <proxy_url> https://ipinfo.io/json` 探测并返回新出口 IP、国家、城市与 ISP。
   - **Clash Verge YAML 生成**（`GET /sub/<SUB_TOKEN>.yaml`）：
     - `dns.enhanced-mode: fake-ip`，国内 DoH（`doh.pub`、`dns.alidns.com`），`fake-ip-filter` **必含 `<DOMAIN>` 与 `*.<DOMAIN>`**；
     - `proxies` 包含 `🌍 URnetwork 动态住宅IP（后台自由换国）`（`direct.<DOMAIN>:38443`, `ports: "38000-38999"`）和 `⚡ Hysteria2 端口跳跃（VPS原生高速）`（`direct.<DOMAIN>:36443`, `ports: "36000-36999"`），`ports` 字段必须加双引号；
     - `rules` 保留私网 CIDR / `.cn` / `GEOIP,PRIVATE` / `GEOIP,CN` 直连，末尾 `MATCH,🎯 选出口模式`。

2. 写入 `/etc/urnetwork-gateway/gateway.env`（`chmod 600`）：
   ```env
   LISTEN_HOST=127.0.0.1
   LISTEN_PORT=28787
   PANEL_PASSWORD=<随机18位密码>
   STATE_FILE=/etc/urnetwork-gateway/state.json
   HY2_CONFIG_PATH=/etc/hysteria/config-urnetwork.yaml
   HY2_SERVICE=hysteria-urnetwork
   HY2_LISTEN=:38443
   HY2_PORT_HOP=38000-38999
   HY2_CERT=/etc/hysteria/bing.crt
   HY2_KEY=/etc/hysteria/bing.key
   HY2_PASSWORD=<HY2_UR_PASS>
   PUBLIC_HOST=direct.<DOMAIN>
   DOMAIN_ROOT=<DOMAIN>
   SUB_TOKEN=<随机24位Token>
   HY2_DIRECT_PASS=<HY2_DIRECT_PASS>
   HY2_DIRECT_PORT=36443
   HY2_DIRECT_HOP=36000-36999
   ```
3. 创建并启动 `/etc/systemd/system/urnetwork-gateway.service`（使用 `EnvironmentFile=/etc/urnetwork-gateway/gateway.env`）。

---

### 步骤 4：配置 Caddy 自动 HTTPS 反代

1. 安装 Caddy：`apt-get update -qq && apt-get install -y -qq caddy`
2. 写入 `/etc/caddy/Caddyfile`：
   ```caddyfile
   ur.<DOMAIN> {
       reverse_proxy 127.0.0.1:28787
   }
   ```
3. 启动并重载：`systemctl enable --now caddy && systemctl reload caddy`

---

### 步骤 5：端到端验收标准（全部通过后才允许交付）

AI Agent 必须在交付前实测以下 5 项并附上真实结果：

1. **服务状态**：`systemctl is-active caddy urnetwork-gateway hysteria-server hysteria-urnetwork` 全部返回 `active`。
2. **HTTPS 证书与面板**：从外部请求 `https://ur.<DOMAIN>/health` 与 `https://ur.<DOMAIN>/` 返回 `HTTP 200`（无 TLS 证书错误），且使用生成的 `PANEL_PASSWORD` 调用 `POST /api/panel-login` 返回 `{"ok": true}`。
3. **URnetwork 节点检索**：登录后调用 `POST /api/locations`（`{"query": "Japan"}`）返回 `ok: true` 且 `locations` 非空。
4. **Clash 订阅校验**：请求 `https://ur.<DOMAIN>/sub/<SUB_TOKEN>.yaml` 返回 `HTTP 200`，用 `yaml.safe_load` 校验语法无误，且确认包含 `direct.<DOMAIN>` 与 `fake-ip-filter`。
5. **双路 Hysteria2 实测**：在 VPS 上分别用 `/usr/local/bin/hysteria client` 连接 `:36443` 与 `:38443`，通过本地 SOCKS5 访问 `http://cp.cloudflare.com/generate_204` 均返回 `HTTP 204`；核对 `iptables -t nat -L PREROUTING -n -v` 存在两条 UDP `REDIRECT` 规则，且 `free -m` 确认内存充裕。

---

## 四、交付输出模板

全部实测通过后，向用户输出以下汇总信息（禁止泄露临时脚本或中间调试信息）：

1. **URnetwork 换国控制台地址**：`https://ur.<DOMAIN>` + 管理员密码
2. **Clash Verge 在线 HTTPS 订阅链接**：`https://ur.<DOMAIN>/sub/<SUB_TOKEN>.yaml`
3. **双路 Hysteria2 节点参数表**（域名、端口、跳跃范围、密码、SNI）
4. **5 项端到端实测结果摘要与 VPS 内存余量**
5. **3 步上手提示**：登录控制台 → 导入 URnetwork 账号/Token/免费代理 URL → 点选国家切换并在 Clash Verge 中选择 `🌍 URnetwork 动态住宅IP`。
