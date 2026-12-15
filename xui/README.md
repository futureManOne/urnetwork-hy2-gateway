# 3x-ui 换国控制台

这是一个独立的管理页面，通过 API 对接 3x-ui，无需修改面板源码。安装后先登录控制台，验证凭证，再选择国家。第一次点击「切换并同步」才会创建代理和修改出站。

## 安装前准备

- 在 3x-ui 创建一个专用入站，记下 **tag**。标签和节点备注可能不同，请在面板的 Xray 路由设置中核对。为方便首次使用，建议选择当前没有其他入站专用规则的标签。
- 在 3x-ui 的设置中创建独立 API Token。它需要读取服务状态、读取和更新 Xray 配置、测试出站和路由的权限。v3.12.0 可使用 admin 范围。不要把面板登录密码当成 Token。
- 准备完整面板地址，包含随机安全入口，例如 `http://127.0.0.1:45678/random-entry/`。同机优先走回环地址。远程面板必须使用系统信任的 HTTPS 证书。
- 备份当前 Xray 配置。先确认 3x-ui 的出站测试网址可从目标地区访问。客户端使用 [3x-ui 自己的订阅](https://docs.sanaei.dev/docs/config/subscription/) 时，请在面板内管理节点和订阅参数。

## 安装与升级

在仓库根目录执行以下命令。

```bash
sudo bash xui/install.sh
```

按提示输入面板地址、API Token 和目标入站标签。地址和 Token 输入时不回显。安装器只在首次安装时显示生成的控制台密码。重复执行会保留配置和状态，更新程序并重启新版服务。

自动化安装时，先将 [配置模板](.env.example) 复制到 `/etc/urnetwork-xui/xui.env`，设置权限为 `0600`，填好下表的值，再运行上面的安装命令。请将配置文件放在仓库外。

| 配置项 | 说明 |
| --- | --- |
| `XUI_URL` | 面板完整地址，止于安全入口，不含 `/panel/api` |
| `XUI_TOKEN` | 3x-ui API Token |
| `XUI_INBOUND_TAGS` | 目标入站标签，默认 `vless-ws-ur`。多个标签用英文逗号隔开 |
| `XUI_OUTBOUND_TAG` | 独立出站标签，默认 `urnetwork-out` |
| `PANEL_PASSWORD` | 新控制台登录密码，至少 16 位，请使用随机强密码 |
| `LISTEN_PORT` | 只监听 `127.0.0.1`，默认端口 `28788` |

通过 SSH 隧道访问时，在自己的电脑上运行 `ssh -N -L 28788:127.0.0.1:28788 user@server`，保持窗口打开，访问 [控制台](http://127.0.0.1:28788/)。

## 使用 HTTPS

给新控制台分配独立子域名。可在 1Panel 创建 HTTPS 反代站点，目标为 `http://127.0.0.1:28788`。保留请求的 Host，关闭缓存和请求体日志。不要在防火墙中放行 28788。以下内容放在已启用 TLS 的 OpenResty 站点中。

```nginx
location / {
    proxy_pass http://127.0.0.1:28788;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 180s;
    client_max_body_size 8k;
    proxy_cache off;
}
```

## 首次授权

1. 使用安装器生成的管理密码登录。
2. 已有 `urn_` 开头的长期密钥时，粘贴后点「验证并保存」。更换密钥时会核对当前代理归属。
3. 没有密钥时，点击「没有 API Key？使用一次性登录码」。在 [URnetwork 账号设置](https://ur.io/app/account/settings) 生成登录码，5 分钟内提交。点击「生成并保存专用密钥」会使用这次授权创建名为 `3x-ui URnetwork switcher` 的长期 API Key。该操作仅适用于首次设置。登录码和临时 JWT 不会写入状态文件。
4. 搜索国家，选中后点击「切换并同步」。在客户端选中对应节点，重新建立连接并验证出口。已有连接可能继续使用原出口。

控制台服务以 systemd 动态用户运行。新密钥以明文保存在仅该服务用户和系统管理员可读的 `/var/lib/urnetwork-xui/state.json`，权限为 `0600`。Xray 出站中的代理主机名包含代理令牌。请保护面板、配置导出、日志和备份。分享故障信息前请删除令牌、真实域名和安全入口。长期密钥的创建和撤销方式见 [Operator API](https://ur.io/docs/api)。

## 从旧版网关迁移

旧版的 [安装脚本](../install.sh)、[网关程序](../app.py) 和 [部署文档](../DEPLOY_FOR_GPT.md) 仍然可用。安装新版不会停掉旧版服务。

| 项目 | 新版 | 旧版 |
| --- | --- | --- |
| 安装命令 | `sudo bash xui/install.sh` | `sudo bash install.sh` |
| systemd 服务 | `urnetwork-xui` | `urnetwork-gateway` |
| 管理端口 | 28788 | 28787 |
| 适用范围 | 3x-ui 管理的指定入站 | 独立 Hysteria2 和本地转发桥 |
| 配置文件 | `/etc/urnetwork-xui/xui.env` | `/etc/urnetwork-gateway/gateway.env` |

1. **保留旧订阅**。旧版的 `/sub/…yaml`、独立 Hysteria2 和本地代理桥依赖旧服务。请在完成订阅和节点迁移前保留原域名、反代和服务。
2. **核对代理名额**。在 [官方代理列表](https://ur.io/app/proxies) 查看已有代理。新版不会接管其他工具创建的托管代理。旧版会在切换国家时删除账号下的托管代理，两套工具请勿同时操作同一账号。
3. **核对标签**。对于原项目默认的 `vless-ws-ur` 入站和 `urnetwork-out` 出站，新版识别原来的 `127.0.0.1:7929` HTTP 桥。在首次同步通过测试后将其替换为带 TLS 的 HTTP 出站，保留现有匹配规则。其他同名出站、默认出站和冲突路由会阻止同步。
4. **核对两条线路**。单独运行的 `hysteria-urnetwork.service` 不会跟随 3x-ui 换国。如需同步，请先在 3x-ui 单独配置并验证对应入站，再把它的标签加入 `XUI_INBOUND_TAGS`。不要让两个服务争用同一端口。请在 3x-ui 确认订阅内容和跳端口设置后再替换旧订阅。
5. **回退**。停止 `urnetwork-xui`，在 3x-ui 恢复迁移前的出站和路由，并确认旧网关仍在运行。回退配置不会恢复已被释放的托管代理。

## 故障处理

- **名额已占用**。免费档仅允许一个活跃代理。其他设备、浏览器扩展、旧版网关创建的代理都可能占用名额。先核对用途，工具不会自动删除这些代理。
- **切换中断**。免费档先释放本工具的旧代理再创建新代理。新建失败时需重新选择国家。连通测试失败时保留新代理，点「重试同步」可复用它。Pro 档先建新代理并验证，成功后再释放本工具的旧代理。
- **同步失败**。工具在写入前重新读取模板，发现变化时会停止。写入后会回读配置并检查 Xray 状态。仅当当前配置与刚写入的模板完全一致时才尝试回滚。3x-ui 没有原子比较写入接口，同步期间请避免同时手动改动 Xray 设置。
- **检查路由**。原有 API 和拦截规则会保留，缺失的入站规则会加到一般转发规则之前。同步后会调用 3x-ui 的路由测试，模拟每个目标入站访问 `www.example.org:443` 的 TCP 连接。如果有入站未匹配目标出站，会尝试回滚。这个样例无法覆盖所有域名和协议，使用自定义规则、负载均衡或多节点时请另行验证实际业务流量。
- **防止误覆盖**。3x-ui v3.12.0 的普通 HTTP 出站表单可能移除 TLS 字段。请查看 JSON 配置，避免在表单里重存托管出站。测试通过仅表示代理可访问面板指定的测试网址，不能保证特定 IP 或住宅归属。

```bash
sudo systemctl status urnetwork-xui --no-pager
sudo journalctl -u urnetwork-xui -n 20 --no-pager
sudo systemctl restart urnetwork-xui
```

## 开发测试

在仓库根目录运行 `python3 -m unittest discover -s tests -v`。自动测试使用模拟上游，无需真实凭证。若要本机运行，设置上述环境变量并执行 `python3 -m xui.app`，默认状态目录为 `.urx-data/`。

接口参考见 [3x-ui 出站与路由](https://docs.sanaei.dev/docs/operations/outbounds-routing/)、[Xray HTTP 出站](https://xtls.github.io/en/config/outbounds/http.html) 和 [URnetwork 托管代理](https://ur.io/docs/hosted-proxies)。
