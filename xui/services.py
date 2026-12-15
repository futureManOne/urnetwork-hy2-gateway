"""Wire formats used by the URnetwork Operator API and 3x-ui v3.12."""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

UR_API = "https://api.bringyour.com"
MAX_RESPONSE = 8 * 1024 * 1024


class Problem(Exception):
    """Only fixed, non-sensitive messages may cross the web boundary."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        # Neither an API key nor the Xray template should follow a redirect.
        return None


def request(service, url, *, token="", body=None, form=False):
    headers = {"Accept": "application/json", "User-Agent": "urnetwork-xui/1.0"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        headers["Content-Type"] = ("application/x-www-form-urlencoded" if form
                                   else "application/json")
        data = (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(req, timeout=25) as response:
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise Problem(f"{service} 响应过大，已停止操作。")
            result = json.loads(raw)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise Problem(f"{service} 拒绝访问，请检查凭证和权限。") from None
        if exc.code == 429:
            raise Problem(f"{service} 操作过于频繁，请稍后再试。") from None
        raise Problem(f"{service} 返回 HTTP {exc.code}，请检查接口地址或配额。") from None
    except (ValueError, OSError, http.client.HTTPException):
        raise Problem(f"无法读取 {service} 的响应，请检查网络、证书和接口地址。") from None
    if not isinstance(result, dict):
        raise Problem(f"{service} 返回的数据格式异常。")
    return result


def client_id(item):
    if not isinstance(item, dict):
        return ""
    proxy = item.get("proxy_client") or item.get("proxy_config_result") or {}
    value = item.get("client_id") or (proxy.get("client_id") if isinstance(proxy, dict) else "")
    return value if isinstance(value, str) else ""


@dataclass(frozen=True)
class Inventory:
    clients: dict
    pro: bool


class Operator:
    def __init__(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"urn_[!-~]{8,2048}", key):
            raise Problem("请填写以 urn_ 开头的 URnetwork API Key。")
        self.key = key

    def call(self, path, body=None):
        answer = request("URnetwork", UR_API + "/network/" + path, token=self.key, body=body)
        if answer.get("error"):
            raise Problem("URnetwork 未完成请求，请检查 Key 权限、代理名额和地区可用性。")
        return answer

    def inventory(self):
        data = self.call("proxies")
        return self._inventory(data)

    @staticmethod
    def _inventory(data):
        clients = data.get("clients", data.get("proxies", data.get("proxy_clients")))
        if "clients" in data and clients is None:
            clients = []
        if not isinstance(clients, list) or any(not client_id(c) for c in clients):
            raise Problem("无法核实已有代理清单，已停止操作。")
        return Inventory({client_id(c): c for c in clients}, (data.get("plan") or {}).get("pro") is True)

    @classmethod
    def provision(cls, code):
        """Only called by the explicit 'create dedicated key' action on first setup."""
        if not isinstance(code, str) or not 1 <= len(code) <= 512 or code.startswith("urn_"):
            raise Problem("请提供官方账号设置页生成的一次性登录码。")
        res = request("URnetwork", UR_API + "/auth/code-login", body={"auth_code": code})
        jwt = res.get("by_jwt")
        if not isinstance(jwt, str) or not jwt or res.get("error"):
            raise Problem("登录码错误、已使用或超时，请重新生成。")
        inventory = request("URnetwork", UR_API + "/network/proxies", token=jwt)
        if inventory.get("error"):
            raise Problem("登录码未取得代理权限。")
        cls._inventory(inventory)
        try:
            result = request("URnetwork", UR_API + "/account/api-key", token=jwt,
                             body={"name": "3x-ui URnetwork switcher"})
            return cls(result.get("api_key")).key
        except Problem:
            raise Problem("未能确认密钥创建结果，请先在 URnetwork 核对专用密钥，避免重复创建。") from None

    @staticmethod
    def countries():
        data = request("URnetwork", UR_API + "/network/provider-locations")
        choices = []
        for row in data.get("locations") or []:
            if row.get("location_type") != "country" or not row.get("location_id"):
                continue
            choices.append({
                "id": row["location_id"], "name": row.get("name") or row.get("country"),
                "code": (row.get("country_code") or "").upper(),
                "count": row.get("provider_count") or 0,
            })
        if not choices:
            raise Problem("暂时没有可用国家，请刷新列表。")
        return sorted(choices, key=lambda row: -row["count"])

    def create(self, country):
        target = ({"best_available": True} if country["id"] == "auto"
                  else {"location_id": country["id"]})
        return self.call("auth-client", {
            "description": "3x-ui / URnetwork",
            "proxy_config": {"initial_device_state": {"location": {"connect_location_id": target}}},
        })

    def remove(self, identifier):
        self.call("remove-client", {"client_id": identifier})


def https_outbound(proxy, tag):
    """The proxy token is a DNS label, not the Operator API key."""
    bad = Problem("URnetwork 没有返回有效的 HTTPS 代理，未写入 3x-ui。")
    if not isinstance(proxy, dict):
        raise bad
    try:
        url = urllib.parse.urlsplit((proxy.get("https_proxy_url") or "").strip())
        token = (proxy.get("auth_token") or "").strip().lower()
        host = (url.hostname or proxy.get("proxy_host") or "").strip().lower()
        port = int(url.port or proxy.get("https_proxy_port") or 443)
    except (TypeError, AttributeError, ValueError):
        raise bad from None
    if proxy.get("https_proxy_url") and (
        url.scheme != "https" or not url.hostname or url.username is not None or
        url.path not in ("", "/") or url.query or url.fragment
    ):
        raise bad
    if not url.hostname and not token:
        raise bad
    if token and not host.startswith(token + "."):
        host = token + "." + host
    labels = host.split(".")
    if (not 1 <= port <= 65535 or len(host) > 253 or len(labels) < 3 or
            not labels[-1].isalpha() or labels[-1] in {"local", "localhost", "internal", "lan"}
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in labels)):
        raise bad
    return {
        "tag": tag, "protocol": "http",
        "settings": {"address": host, "port": port},
        "streamSettings": {
            "network": "tcp", "security": "tls",
            "tlsSettings": {"serverName": host, "alpn": ["http/1.1"]},
        },
    }


def decode(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            raise Problem("3x-ui 配置不是有效的 JSON。") from None
    return value


@dataclass(frozen=True)
class Snapshot:
    template: dict
    tags: list
    test_url: str


class Panel:
    def __init__(self, url, token):
        try:
            parsed = urllib.parse.urlsplit(url)
            local = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            allowed = parsed.scheme == "https" or (local and parsed.scheme == "http")
            valid = (allowed and parsed.hostname and not parsed.username and
                     not parsed.password and not parsed.query and not parsed.fragment)
        except ValueError:
            valid = False
        if not valid or not token or not token.isascii() or any(c.isspace() for c in token):
            raise Problem("请检查 XUI_URL 和 XUI_TOKEN。非本机地址必须使用 HTTPS。")
        self.url = url.rstrip("/") + "/panel/api/"
        self.token = token

    def call(self, method, body=None):
        res = request("3x-ui", self.url + method, token=self.token, body=body, form=True)
        if res.get("success") is not True:
            raise Problem("3x-ui 操作失败，请检查 API 权限和 Xray 运行状态。")
        return decode(res.get("obj"))

    def read(self):
        obj = self.call("xray/", {})
        if not isinstance(obj, dict):
            raise Problem("无法读取 3x-ui 当前配置。")
        config, tags = decode(obj.get("xraySetting")), decode(obj.get("inboundTags"))
        if not isinstance(config, dict) or not isinstance(tags, list):
            raise Problem("3x-ui 缺少配置模板或入站标签。")
        return Snapshot(config, tags, obj.get("outboundTestUrl") or "")

    def running(self):
        status = self.call("server/status")
        if not isinstance(status, dict) or (status.get("xray") or {}).get("state") != "running":
            raise Problem("请先在 3x-ui 中启动 Xray。")

    def probe(self, outbound):
        result = self.call("xray/testOutbound", {
            "outbound": json.dumps(outbound), "mode": "real",
        })
        if not isinstance(result, dict) or result.get("success") is not True:
            raise Problem("新代理连通测试失败，未修改出站。请稍后重试同步。")
        return result.get("delay")

    def verify_routes(self, inbounds, tag):
        # 3x-ui simulates routing for a TCP connection to a reserved example domain.
        for name in inbounds:
            result = self.call("xray/routeTest", {
                "inboundTag": name, "domain": "www.example.org", "port": 443, "network": "tcp",
            })
            if not (isinstance(result, dict) and result.get("matched") is True
                    and result.get("outboundTag") == tag):
                raise Problem("路由测试未匹配目标出站，请检查入站标签和规则顺序。")

    def write(self, snapshot):
        # This endpoint reconciles the running core itself in v3.12.
        self.call("xray/update", {
            "xraySetting": json.dumps(snapshot.template, separators=(",", ":")),
            "outboundTestUrl": snapshot.test_url,
        })
