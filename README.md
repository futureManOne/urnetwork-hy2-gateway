# URnetwork × 3x-ui 换国控制台

在网页里选择国家，控制台会创建 URnetwork HTTPS 代理，测试连通性，然后通过 3x-ui API 更新指定入站的出口。客户端继续使用原来的节点和订阅。

| 使用场景 | 入口 |
| --- | --- |
| 已经使用 3x-ui，希望给指定入站切换国家 | [新版控制台](xui/) · [安装与迁移](xui/README.md) |
| 使用独立 Hysteria2、双路联动或五节点 Clash 订阅 | [旧版网关](LEGACY.md) · [旧版安装脚本](install.sh) · [六步部署文档](DEPLOY_FOR_GPT.md) |

**现有用户请先看[迁移说明](xui/README.md#从旧版网关迁移)。** 根目录的 `app.py` 和 `install.sh` 仍然运行旧版。新版单独安装，使用不同的端口、服务和配置目录。

## 新版如何使用

1. **连接 3x-ui**。安装时输入面板完整地址、管理 API Token 和目标入站标签。
2. **连接 URnetwork**。在控制台粘贴 `urn_` 开头的 API Key。只有登录码时，可以选择用它在账号内创建并保存一个专用长期密钥。无需提交 URnetwork 账号密码。
3. **选择国家**。支持中文、英文和两位国家代码。点击「切换并同步」，页面显示最近一次成功同步的国家和连通测试延迟。

![新版控制台的桌面布局和国家搜索](xui/docs/console.png)

*界面示例使用测试代理和模拟延迟。页面显示所选地区，实际 IP 及运营商由 URnetwork 分配。*

## 快速安装

适用于已运行 3x-ui 的 Linux 主机，需要 systemd 和 Python 3.10 以上版本。控制台只依赖 Python 标准库。开发测试使用 3x-ui v3.12.0 与 Xray v26.11.9。

```bash
git clone https://github.com/futureManOne/urnetwork-hy2-gateway.git
cd urnetwork-hy2-gateway
sudo bash xui/install.sh
```

记下安装时显示的控制台密码。在自己的电脑上建立 SSH 隧道，把下面的用户名和地址换成服务器的实际值。

```bash
ssh -N -L 28788:127.0.0.1:28788 user@server
```

用浏览器访问 [本机控制台](http://127.0.0.1:28788/)。也可以通过 [OpenResty 的 HTTPS 反向代理](xui/README.md#使用-https) 访问。

## 切换会改变什么

- **3x-ui 管节点和订阅**。新版仅调用面板 API 更新 Xray 出站和必要的入站路由。用户流量由 Xray 直接发给 URnetwork。控制台没有代理转发端口，也不会修改独立 Hysteria2 的配置。
- **只管理自己的代理**。免费档只有一个活跃名额，切换时会先释放本工具之前创建的代理，可能短暂断线。如果名额被其他代理占用，控制台会停止并提示处理。
- **失败可重试**。新代理创建成功后若连通测试或配置写入失败，可点击「重试同步」复用该代理。检测到其他人修改了 Xray 模板时，会停止写入。
- **连接范围**。托管 HTTPS 代理承载 TCP。普通代理的 IP 可能变化，部分出口可能属于数据中心。详见 [URnetwork 托管代理说明](https://ur.io/docs/hosted-proxies)。

[完整安装与排错](xui/README.md) · [URnetwork Operator API](https://ur.io/docs/api) · [3x-ui 出站和路由](https://docs.sanaei.dev/docs/operations/outbounds-routing/) · [MIT 许可证](LICENSE)
