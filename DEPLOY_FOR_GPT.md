```text
==================================================
【⚠️ 发送前请先替换下面 4 项信息】
==================================================
我的 VPS IP：【替换为你的 VPS 公网 IP】
我的 SSH 账号密码：root；【替换为你的 root 密码】
我的 Cloudflare 域名：【替换为你的根域名，例如 example.com】
我的 Cloudflare Zone ID：【选填：替换成你的 Zone ID，留空则用 cf zones list 自动获取】
==================================================

请帮我在上述 VPS 上全套部署：**BBR 调优 + 3x-ui + 1Panel（原生 OpenResty 可视化反向代理）+ Cloudflare 小黄云双路 + 双 Hysteria2（UDP 端口跳跃）+ URnetwork 免费动态住宅 IP 换国控制台（开源项目 https://github.com/futureManOne/urnetwork-hy2-gateway）**，并生成一份面向小白用户的极简 **Clash Verge（Mihomo 内核）在线 HTTPS 订阅链接**。

请严格按以下 6 步一次性执行到位，不要做多余操作或中途反复切换架构；所有面板端口/路径/账号密码/UUID/密钥/订阅 Token 均自动随机生成，禁止残留明文临时脚本：

### 1. 系统底座调优与避坑（OS / SSH / Swap / BBR / UFW）
- **操作系统与脚本传参避坑**：优先推荐全新 **Ubuntu 24.04 LTS**；Windows 下统一使用 Python `paramiko` 通过 `stdin` 管道把脚本喂给远程 `bash -s`，防止密码含 `%`、`(`、`)`、`$` 等特殊字符被 Shell 拆参；调用本地 `cf` CLI 必须用 Python `subprocess.run([cf, ...])` 防 PowerShell 吞引号（注意新版 `cf` CLI 指定 Zone 参数为 `-z <ZONE_ID>`，不是 `--zone-id`）；校验域名真实解析时查询 Cloudflare DoH（`https://cloudflare-dns.com/dns-query`），避免本机代理 Fake-IP（`198.18.x.x`）干扰。
- **内存与内核调优**：若未开启 Swap 且物理内存 ≤ 1 GB，创建 ≥ 1 GB `/swapfile`（写入 `/etc/fstab`）防 1 GB 内存 OOM；写入 `/etc/sysctl.d/99-bbr-tuning.conf` 并 `sysctl --system` 生效：
  - `net.core.default_qdisc = fq`、`net.ipv4.tcp_congestion_control = bbr`
  - `net.core.rmem_max = 16777216`、`net.core.wmem_max = 16777216`（16 MB，供 Hysteria2 / QUIC 使用）
  - `net.ipv4.tcp_fastopen = 3`
  - **`net.ipv4.tcp_mtu_probing = 0`**（严禁设为 `1`，否则跨境丢包下 TCP `mss` 会塌缩至 `48` 字节，导致握手全部卡死在 `FIN-WAIT-1`）
- **防火墙安全**：开启 UFW 前必须先 `ufw allow 22/tcp`、`80/tcp`、`443/tcp`，严禁锁死 SSH，也禁止将 1Panel/3x-ui/URnetwork 内部端口暴露给公网。

### 2. 部署 3x-ui 与基础双入站
- 非交互安装 `MHSanaei/3x-ui`（配置随机高端口 `<XUI_PORT>`、随机路径 `<XUI_BASE>`、随机强账密），安装后立即删除 `/etc/x-ui/install-result.env`。
- 添加 2 个基础入站（后续步骤 4 会再追加第 3 个 URnetwork 专用 WS 入站）：
  - **直连备用（`VPS-REALITY-Vision`）**：`0.0.0.0:2053`，VLESS + TCP + REALITY + `xtls-rprx-vision`，SNI 选用精简 TLS 1.3 + `h2` 域名 `aws.amazon.com`（注意新版 `xray x25519` 输出字段名为 `PrivateKey` / `Password`，其中 `Password` 即客户端 `public-key`），UFW 放行 `2053/tcp`。
  - **小黄云直出（`VPS-CF-CDN-WS`）**：`127.0.0.1:10001`，VLESS + WebSocket（随机路径 `/ws-<8hex>`，`security: none`）。

### 3. 部署 1Panel + 应用商店原生 OpenResty + Cloudflare 小黄云反代（重点避坑）
- 先通过系统官方源安装 `docker.io` 并启动 `docker`（兼容 Ubuntu 新版本无第三方 Docker 源的问题），再非交互安装 `1Panel` 到随机高端口 `<PANEL_PORT>`、随机安全入口 `<PANEL_ENTRANCE>` 与随机强账密（务必记录安装脚本实际生效的最终密码）。
- **1Panel 原生 OpenResty 安装三大避坑（严禁踩坑！）**：
  1. **严禁在 1 GB 内存 VPS 上安装带 `build:` 源码编译指令的 OpenResty 版本**（如 `1.31.9.1-2-1-noble`），否则容器构建极易触发 OOM 杀掉 `sshd`！必须选用**预编译镜像版本**（如 `1panel/openresty:1.21.4.3-3-3-focal`，`network_mode: host`，监听 `80/tcp` 与 `443/tcp`），并确保在 1Panel「网站」菜单中可原生识别。
  2. 若 1Panel 应用商店同步 `apps.1panel.pro` 遇到 `429 Too Many Requests`，直接从官方 `https://github.com/1Panel-dev/appstore` 拉取 `apps/openresty` 预编译版本并注册为 `key='openresty'` 后安装。
  3. 通过 1Panel API 创建反向代理网站时，**网站类型字段 `type` 必须是 `"proxy"`（严禁填 `"reverse"`）**，确认 `openresty -t` 校验通过后再重载。
- 通过本地 `cf` CLI 配置 Cloudflare：
  - 创建/更新 DNS 记录：`direct.<DOMAIN>`（**灰云 `proxied: false`**），以及 `<DOMAIN>`、`panel.<DOMAIN>`、`xui.<DOMAIN>`、`ur.<DOMAIN>`（**全部小黄云 `proxied: true`**）；
  - 将 Zone 的 `websockets` 设为 `on`；若签发 15 年通配符 Origin CA 证书上传至 1Panel 网站 SSL 则将 SSL 设为 `strict`，若使用 10 年期通配符自签证书（覆盖 `<DOMAIN>` 与 `*.<DOMAIN>`）则将 SSL 设为 `full`。
- 在 **1Panel「网站」菜单中原生创建 4 个 HTTPS 站点**（全部绑定通配符证书，确保在 1Panel 网页的「网站」列表中清晰可见、可点鼠标管理）：
  1. `panel.<DOMAIN>`（反向代理 `proxy`）→ `http://127.0.0.1:<PANEL_PORT>`（带 `Host $host`、`X-Forwarded-Proto https`、`client_max_body_size 100m` 与 WebSocket 升级头）；
  2. `xui.<DOMAIN>`（反向代理 `proxy`）→ `http://127.0.0.1:<XUI_PORT>`（带 WebSocket 升级头）；
  3. `ur.<DOMAIN>`（反向代理 `proxy`）→ `http://127.0.0.1:28787`；
  4. `<DOMAIN>`（静态站点 `static`）→ `/` 返回 200，追加 location `/ws-<8hex>` 反代 `http://127.0.0.1:10001`（带 WebSocket 升级头与 `proxy_read_timeout 3600s`）。

### 4. 部署开源 URnetwork 动态住宅 IP 控制面板 + 3x-ui 联动出站
- **URnetwork 协议与 API 避坑**：
  - 严禁使用尚未上线的 `ur.io/docs/sign-in-with-urnetwork`；统一使用已上线的官方 Operator API（`https://api.bringyour.com`）+ 免费档 HTTPS 托管代理（30 GiB/天，活跃代理上限 1 个）。
  - 直接从开源仓库拉取已实测修复全部 Bug（含 `auth_token` 大小写防重复拼接、免费档先删旧再新建、`ipinfo.io` 归属地探测、内置 `127.0.0.1:7929` 本地动态转发桥、`VPS_DIRECT_IP` 防回环直连规则）的单文件零依赖源码：
    `curl -fsSL https://raw.githubusercontent.com/futureManOne/urnetwork-hy2-gateway/main/app.py -o /opt/urnetwork-hy2-gateway/app.py`
- 写入 `/etc/urnetwork-gateway/gateway.env`（`chmod 600`）：
  - `LISTEN_HOST=127.0.0.1`、`LISTEN_PORT=28787`（绝不对外暴露 28787）、`LOCAL_PROXY_PORT=7929`；
  - 填入随机 18 位 `PANEL_PASSWORD`、随机 24 位 `SUB_TOKEN`、`PUBLIC_HOST=direct.<DOMAIN>`、`DOMAIN_ROOT=<DOMAIN>`、`VPS_DIRECT_IP=<VPS_IP>`，以及双路 Hysteria2 与 3x-ui 3 个节点的参数，注册并启动 `urnetwork-gateway.service`。
- 持久化更新 3x-ui 的 `xrayTemplateConfig` 与入站：
  - 新增 `http` 出站 `urnetwork-out`（`127.0.0.1:7929`）；
  - 新增入站 **`URnetwork-CF-CDN-WS`**（`127.0.0.1:10002`，随机路径 `/ws-ur-<8hex>`，标签 `vless-ws-ur`），添加路由规则将 `inboundTag: ["vless-ws-ur"]` 转发到 `urnetwork-out`；
  - 在 1Panel 的 `<DOMAIN>` 站点追加 `/ws-ur-<8hex>` 反代至 `http://127.0.0.1:10002`（带 WebSocket 升级头）。由此在 `https://ur.<DOMAIN>` 点一次换国，**Hysteria2 与小黄云直通两条线会同步热切换国家！**

### 5. 部署双 Hysteria2 实例（服务端原生零转发层 + 持久化 UDP 端口跳跃）
- **核心架构避坑**：拒绝客户端 `dialer-proxy` 嵌套，采用服务端双实例原生部署：
  1. **`hysteria-server.service`**（`/etc/hysteria/config.yaml`，监听 `:36443/udp`，日常高速 VPS 直出）：必加 `outbounds: [{ name: direct, type: direct, direct: { mode: 4 } }]`，消除无 IPv6 路由报错。
  2. **`hysteria-urnetwork.service`**（`/etc/hysteria/config-urnetwork.yaml`，监听 `:38443/udp`，独立随机强密码，URnetwork 动态住宅 IP 专用）：**必设 `disableUDP: true`**（HTTPS 代理仅承载 TCP），初始使用 `direct-fallback` 兜底；用户在网页导入 URnetwork 凭证并选国后，由 `app.py` 自动热改写为原生 `type: http` + `url: "https://<token>.<host>:<port>"` 并重载（数据面零中间转发损耗）。
- 两套均使用自签 EC `www.bing.com` 证书（`/etc/hysteria/bing.crt` 与 `bing.key`）+ `masquerade`（`https://www.bing.com/`）；UFW 放行 `36000:36999/udp` 与 `38000:38999/udp`。
- 创建幂等脚本与 `hy2-porthop.service`（`After=network-online.target ufw.service docker.service`，用 `iptables -t nat -C || -A`，绝不清空 UFW/Docker 链），将默认外网网卡的 `36000:36999/udp` `REDIRECT` 到 `36443`、`38000:38999/udp` `REDIRECT` 到 `38443` 实现开机持久化。

### 6. 生成极简 2 分组 Clash Verge 在线订阅并 6 项硬性实测交付
- 订阅地址由 `urnetwork-gateway` 在 `https://ur.<DOMAIN>/sub/<SUB_TOKEN>.yaml` 直接提供（高熵 24 位随机 Token，无目录列表）。
- **极简扁平 2 分组（5 节点）**：
  1. `🎯 选出口模式（平时只点这里）`（`select`）：`🚀 日常高速出口（VPS原生）`、`🌍 URnetwork 动态住宅IP（Hysteria2前置→后台自由换国）`、`🌍 URnetwork 住宅IP·小黄云直通（备用·抗干扰）`、`DIRECT`。
  2. `🚀 日常高速出口（VPS原生）`（`select`）：`⚡ Hysteria2 端口跳跃（主力·最稳最快）`、`☁️ Cloudflare 小黄云（备用·抗干扰）`、`🔒 REALITY 直连（备用）`。
- DNS 使用 `fake-ip` + 国内 DoH（`doh.pub`、`dns.alidns.com`）+ `fake-ip-filter`（必含 `<DOMAIN>`、`*.<DOMAIN>`、`*.lan`、`*.local`、`+.msftconnecttest.com`、`+.msftncsi.com`）；**`rules` 顶部必加 `IP-CIDR,<VPS_IP>/32,DIRECT,no-resolve`**（防止本机开 Clash TUN 后 SSH 连 VPS 发生回环），其余保留私网 CIDR / `.cn` / `GEOIP,PRIVATE` / `GEOIP,CN` 直连，末尾 `MATCH,🎯 选出口模式（平时只点这里）`；YAML 中 `short-id` 与 `ports` 必加双引号并用 `yaml.safe_load` 校验。
- **交付前必须全部实测通过后才汇总输出**：
  1. **全部核心服务存活**：`1panel`、`x-ui`、`urnetwork-gateway`、`hysteria-server`、`hysteria-urnetwork`、`hy2-porthop` 及 1Panel 原生 OpenResty 容器全部 `active / Running`；
  2. **1Panel 网站可视化验收**：确认 1Panel「网站」列表中存在全部 4 个启用了 HTTPS 的站点（`panel.`、`xui.`、`ur.`、`<DOMAIN>`）；若部署中临时开启了 1Panel Open API，验收前务必关闭；
  3. **三大后台 HTTPS 实测**：从外部请求 `https://panel.<DOMAIN>/<PANEL_ENTRANCE>`、`https://xui.<DOMAIN>/<XUI_BASE>/`、`https://ur.<DOMAIN>/` 全部返回 `HTTP 200`（且 `panel.` 必须返回登录页而非 404 或 `Access Temporarily Unavailable`）；
  4. **Cloudflare 小黄云双路 WS 实测**：穿透 `<DOMAIN>:443` 验证 `/ws-<8hex>` 与 `/ws-ur-<8hex>` 均返回 `HTTP/1.1 101 Switching Protocols`；
  5. **双路 Hysteria2 与端口跳跃实测**：在 VPS 上用 `hysteria client` 实测 `:36443` 与 `:38443` 均返回 `HTTP 204`，且 `iptables -t nat -L PREROUTING -n -v` 确认两条 UDP `REDIRECT` 规则生效；
  6. **订阅拉取与清理收尾**：模拟 `User-Agent: clash-verge/v2.2.3` 拉取 `https://ur.<DOMAIN>/sub/<SUB_TOKEN>.yaml` 返回 `HTTP 200` 且 `yaml.safe_load` 校验通过（含全部 5 节点）；清理 `/tmp`、`/root` 临时脚本并核对 `free -m` 与 `df -h /` 后，汇总输出三大后台 HTTPS 地址与账密、Clash Verge 订阅地址、5 节点参数表及全部实测结果。
```
