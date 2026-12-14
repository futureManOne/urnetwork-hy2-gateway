#!/usr/bin/env python3
"""
urnetwork-hy2-gateway
Lightweight open-source control plane that connects URnetwork decentralized
residential HTTPS proxies to a Hysteria2 server outbound with a clean Web UI.
Zero third-party Python dependencies (Python 3.10+ stdlib only).
"""

import hashlib
import hmac
import http.cookies
import json
import os
import secrets
import select
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

API_BASE = os.environ.get("URNETWORK_API_BASE", "https://api.bringyour.com").rstrip("/")
LISTEN_HOST = os.environ.get("LISTEN_HOST", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "28787"))
PANEL_PASSWORD = os.environ.get("PANEL_PASSWORD", "changeme")
STATE_FILE = Path(os.environ.get("STATE_FILE", "/etc/urnetwork-gateway/state.json"))
HY2_CONFIG_PATH = Path(os.environ.get("HY2_CONFIG_PATH", "/etc/hysteria/config-urnetwork.yaml"))
HY2_SERVICE = os.environ.get("HY2_SERVICE", "hysteria-urnetwork")
HY2_LISTEN = os.environ.get("HY2_LISTEN", ":38443")
HY2_CERT = os.environ.get("HY2_CERT", "/etc/hysteria/bing.crt")
HY2_KEY = os.environ.get("HY2_KEY", "/etc/hysteria/bing.key")
HY2_PASSWORD = os.environ.get("HY2_PASSWORD", "")
PUBLIC_HOST = os.environ.get("PUBLIC_HOST", "")
HY2_PORT_HOP = os.environ.get("HY2_PORT_HOP", "38000-38999")
HY2_DIRECT_PASS = os.environ.get("HY2_DIRECT_PASS", "")
HY2_DIRECT_PORT = os.environ.get("HY2_DIRECT_PORT", "36443")
HY2_DIRECT_HOP = os.environ.get("HY2_DIRECT_HOP", "36000-36999")
SUB_TOKEN = os.environ.get("SUB_TOKEN", "")
DOMAIN_ROOT = os.environ.get("DOMAIN_ROOT", "")
VPS_DIRECT_IP = os.environ.get("VPS_DIRECT_IP", "")
LOCAL_PROXY_PORT = int(os.environ.get("LOCAL_PROXY_PORT", "0") or 0)
WS_DIRECT_UUID = os.environ.get("WS_DIRECT_UUID", "")
WS_DIRECT_PATH = os.environ.get("WS_DIRECT_PATH", "")
WS_UR_UUID = os.environ.get("WS_UR_UUID", "")
WS_UR_PATH = os.environ.get("WS_UR_PATH", "")
REALITY_UUID = os.environ.get("REALITY_UUID", "")
REALITY_PORT = os.environ.get("REALITY_PORT", "2053")
REALITY_SNI = os.environ.get("REALITY_SNI", "aws.amazon.com")
REALITY_PUBKEY = os.environ.get("REALITY_PUBKEY", "")
REALITY_SHORTID = os.environ.get("REALITY_SHORTID", "")

SESSION_SECRET = secrets.token_hex(32)
SESSIONS: dict[str, float] = {}
SESSION_TTL = 86400 * 7


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "token": os.environ.get("URNETWORK_TOKEN", ""),
        "user_auth": os.environ.get("URNETWORK_USER", ""),
        "active_proxy_url": "",
        "active_client_id": "",
        "active_location_name": "VPS 原生直连（未绑定 URnetwork）",
        "last_exit_info": None,
        "updated_at": 0,
    }


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(STATE_FILE)


def ur_api(path: str, method: str = "GET", body: dict | None = None, token: str = "") -> dict:
    url = f"{API_BASE}{path}"
    headers = {
        "Accept": "application/json",
        "User-Agent": "urnetwork-hy2-gateway/1.0",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="ignore")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": {"message": raw or str(e)}}
        parsed["_http_status"] = e.code
        return parsed
    except Exception as e:
        return {"error": {"message": str(e)}, "_http_status": 0}


def extract_jwt(resp: dict) -> str:
    if not isinstance(resp, dict):
        return ""
    if resp.get("by_jwt"):
        return str(resp["by_jwt"])
    net = resp.get("network")
    if isinstance(net, dict) and net.get("by_jwt"):
        return str(net["by_jwt"])
    return ""


def build_https_proxy_url(pcr: dict) -> str:
    if not isinstance(pcr, dict):
        return ""
    url = (pcr.get("https_proxy_url") or "").strip()
    auth_token = (pcr.get("auth_token") or "").strip()
    host = (pcr.get("proxy_host") or "").strip()
    port = pcr.get("https_proxy_port") or 443
    if url:
        parsed = urllib.parse.urlparse(url)
        hn = (parsed.hostname or "").lower()
        tok_l = auth_token.lower()
        if tok_l and hn and not hn.startswith(tok_l + "."):
            p = parsed.port or port
            return f"https://{tok_l}.{hn}:{p}"
        return url
    if auth_token and host:
        return f"https://{auth_token.lower()}.{host}:{port}"
    return ""


def read_hy2_password() -> str:
    if HY2_PASSWORD:
        return HY2_PASSWORD
    if HY2_CONFIG_PATH.exists():
        for line in HY2_CONFIG_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s.startswith("password:"):
                return s.split(":", 1)[1].strip().strip('"').strip("'")
    return "changeme"


def write_hy2_config(proxy_url: str | None) -> tuple[bool, str]:
    pw = read_hy2_password()
    if proxy_url:
        outbound_block = (
            "outbounds:\n"
            "  - name: urnetwork-https\n"
            "    type: http\n"
            "    http:\n"
            f'      url: "{proxy_url}"\n'
            "      insecure: false\n"
        )
    else:
        outbound_block = (
            "outbounds:\n"
            "  - name: direct-fallback\n"
            "    type: direct\n"
            "    direct:\n"
            "      mode: 4\n"
        )

    cfg = (
        f"listen: {HY2_LISTEN}\n\n"
        "tls:\n"
        f"  cert: {HY2_CERT}\n"
        f"  key: {HY2_KEY}\n\n"
        "auth:\n"
        "  type: password\n"
        f"  password: {pw}\n\n"
        "masquerade:\n"
        "  type: proxy\n"
        "  proxy:\n"
        "    url: https://www.bing.com/\n"
        "    rewriteHost: true\n\n"
        "disableUDP: true\n\n"
        f"{outbound_block}"
    )

    HY2_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = HY2_CONFIG_PATH.with_suffix(".yaml.tmp")
    tmp.write_text(cfg, encoding="utf-8")
    tmp.replace(HY2_CONFIG_PATH)

    if shutil.which("systemctl"):
        r = subprocess.run(
            ["systemctl", "restart", HY2_SERVICE],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if r.returncode != 0:
            return False, (r.stderr or r.stdout or "systemctl restart failed").strip()
        time.sleep(0.5)
        st = subprocess.run(
            ["systemctl", "is-active", HY2_SERVICE],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return st.stdout.strip() == "active", st.stdout.strip()
    return True, "config-written-no-systemd"


def get_hy2_status() -> str:
    if not shutil.which("systemctl"):
        return "unknown"
    try:
        r = subprocess.run(["systemctl", "is-active", HY2_SERVICE], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "inactive"
    except Exception:
        return "unknown"


def check_exit_ip(proxy_url: str | None) -> dict:
    """Probe egress IP via curl through the configured HTTPS proxy (or direct)."""
    if not shutil.which("curl"):
        return {"ok": False, "error": "curl not installed"}
    cmd = ["curl", "-sS", "--max-time", "15"]
    if proxy_url:
        cmd += ["-x", proxy_url]
    # Prefer ipinfo.io for complete country/region/city/ISP, fallback to URnetwork my-ip-info
    for endpoint in ["https://ipinfo.io/json", "https://api.bringyour.com/my-ip-info"]:
        try:
            r = subprocess.run(cmd + [endpoint], capture_output=True, text=True, timeout=18)
            if r.returncode == 0 and r.stdout.strip():
                data = json.loads(r.stdout)
                if "info" in data and isinstance(data["info"], dict):
                    info = data["info"]
                    return {
                        "ok": True,
                        "ip": info.get("ip", ""),
                        "country": info.get("country_name") or info.get("country_code") or "",
                        "region": info.get("region_name") or "",
                        "city": info.get("city_name") or "",
                        "org": info.get("isp") or info.get("org") or "",
                        "source": endpoint,
                    }
                return {
                    "ok": True,
                    "ip": data.get("ip", ""),
                    "country": data.get("country", ""),
                    "region": data.get("region", ""),
                    "city": data.get("city", ""),
                    "org": data.get("org", ""),
                    "source": endpoint,
                }
        except Exception as e:
            last_err = str(e)
    return {"ok": False, "error": locals().get("last_err", "probe failed")}


def list_existing_proxies(token: str) -> list[dict]:
    resp = ur_api("/network/proxies", method="GET", token=token)
    if isinstance(resp, dict):
        for key in ("proxies", "proxy_clients", "clients"):
            if isinstance(resp.get(key), list):
                return resp[key]
    return []


def switch_location(token: str, location_id: str | None, best_available: bool, location_name: str) -> dict:
    # 1. Remove any existing hosted proxies (free tier cap = 1 active proxy)
    existing = list_existing_proxies(token)
    removed = []
    for item in existing:
        cid = item.get("client_id") or (item.get("proxy_client") or {}).get("client_id")
        if cid:
            ur_api("/network/remove-client", method="POST", body={"client_id": cid}, token=token)
            removed.append(cid)

    # 2. Build proxy_config for /network/auth-client
    if best_available or not location_id:
        loc_obj = {"connect_location_id": {"best_available": True}}
    else:
        loc_obj = {"connect_location_id": {"location_id": location_id}}

    payload = {
        "description": f"hy2-gateway-{int(time.time())}",
        "proxy_config": {
            "initial_device_state": {
                "location": loc_obj,
            }
        },
    }
    resp = ur_api("/network/auth-client", method="POST", body=payload, token=token)
    if resp.get("error"):
        return {"ok": False, "error": resp["error"].get("message") or str(resp["error"]), "raw": resp}

    pcr = resp.get("proxy_config_result") or {}
    proxy_url = build_https_proxy_url(pcr)
    client_id = resp.get("client_id") or pcr.get("client_id") or ""
    if not proxy_url:
        return {"ok": False, "error": "API did not return https_proxy_url", "raw": resp}

    ok, svc_msg = write_hy2_config(proxy_url)
    if not ok:
        return {"ok": False, "error": f"Hysteria2 reload failed: {svc_msg}"}

    exit_info = check_exit_ip(proxy_url)
    state = load_state()
    state["active_proxy_url"] = proxy_url
    state["active_client_id"] = client_id
    state["active_location_name"] = location_name or ("最佳可用 (Best Available)" if best_available else location_id)
    state["last_exit_info"] = exit_info
    state["updated_at"] = int(time.time())
    save_state(state)

    return {
        "ok": True,
        "client_id": client_id,
        "proxy_url_masked": mask_url(proxy_url),
        "removed": removed,
        "exit_info": exit_info,
        "hy2_status": get_hy2_status(),
    }


def mask_url(url: str) -> str:
    if not url:
        return ""
    try:
        p = urllib.parse.urlparse(url)
        host = p.hostname or ""
        parts = host.split(".")
        if len(parts) >= 3 and len(parts[0]) > 10:
            parts[0] = parts[0][:6] + "..." + parts[0][-4:]
        port = f":{p.port}" if p.port else ""
        return f"{p.scheme}://{'.'.join(parts)}{port}"
    except Exception:
        return "***"


def build_clash_yaml() -> str:
    host = PUBLIC_HOST or "YOUR_VPS_IP"
    cf_host = DOMAIN_ROOT or host
    ur_pw = read_hy2_password()
    ur_port = HY2_LISTEN.lstrip(":")
    domain_filters = ""
    if DOMAIN_ROOT:
        domain_filters = f'\n    - "{DOMAIN_ROOT}"\n    - "*.{DOMAIN_ROOT}"'
    vps_ip_rule = f"  - IP-CIDR,{VPS_DIRECT_IP}/32,DIRECT,no-resolve\n" if VPS_DIRECT_IP else ""

    proxies_blocks = []
    fast_group = []
    main_group = []

    if HY2_DIRECT_PASS:
        proxies_blocks.append(f"""  - name: "⚡ Hysteria2 端口跳跃（主力·最稳最快）"
    type: hysteria2
    server: {host}
    port: {HY2_DIRECT_PORT}
    ports: "{HY2_DIRECT_HOP}"
    hop-interval: 30
    password: "{HY2_DIRECT_PASS}"
    sni: www.bing.com
    skip-cert-verify: true""")
        fast_group.append('      - "⚡ Hysteria2 端口跳跃（主力·最稳最快）"')

    proxies_blocks.append(f"""  - name: "🌍 URnetwork 动态住宅IP（Hysteria2前置→后台自由换国）"
    type: hysteria2
    server: {host}
    port: {ur_port}
    ports: "{HY2_PORT_HOP}"
    hop-interval: 30
    password: "{ur_pw}"
    sni: www.bing.com
    skip-cert-verify: true""")

    if WS_DIRECT_UUID and WS_DIRECT_PATH:
        proxies_blocks.append(f"""  - name: "☁️ Cloudflare 小黄云（备用·抗干扰）"
    type: vless
    server: {cf_host}
    port: 443
    uuid: "{WS_DIRECT_UUID}"
    tls: true
    servername: {cf_host}
    network: ws
    ws-opts:
      path: "{WS_DIRECT_PATH}"
      headers:
        Host: {cf_host}
    client-fingerprint: chrome""")
        fast_group.append('      - "☁️ Cloudflare 小黄云（备用·抗干扰）"')

    if WS_UR_UUID and WS_UR_PATH:
        proxies_blocks.append(f"""  - name: "🌍 URnetwork 住宅IP·小黄云直通（备用·抗干扰）"
    type: vless
    server: {cf_host}
    port: 443
    uuid: "{WS_UR_UUID}"
    tls: true
    servername: {cf_host}
    network: ws
    ws-opts:
      path: "{WS_UR_PATH}"
      headers:
        Host: {cf_host}
    client-fingerprint: chrome""")

    if REALITY_UUID and REALITY_PUBKEY and REALITY_SHORTID:
        proxies_blocks.append(f"""  - name: "🔒 REALITY 直连（备用）"
    type: vless
    server: {host}
    port: {REALITY_PORT}
    uuid: "{REALITY_UUID}"
    tls: true
    udp: true
    flow: xtls-rprx-vision
    servername: {REALITY_SNI}
    network: tcp
    reality-opts:
      public-key: "{REALITY_PUBKEY}"
      short-id: "{REALITY_SHORTID}"
    client-fingerprint: chrome""")
        fast_group.append('      - "🔒 REALITY 直连（备用）"')

    extra_groups = ""
    if fast_group:
        main_group.append('      - "🚀 日常高速出口（VPS原生）"')
        extra_groups = (
            '\n  - name: "🚀 日常高速出口（VPS原生）"\n'
            '    type: select\n'
            '    proxies:\n'
            + "\n".join(fast_group)
            + "\n"
        )
    main_group.append('      - "🌍 URnetwork 动态住宅IP（Hysteria2前置→后台自由换国）"')
    if WS_UR_UUID and WS_UR_PATH:
        main_group.append('      - "🌍 URnetwork 住宅IP·小黄云直通（备用·抗干扰）"')
    main_group.append("      - DIRECT")

    return f"""mixed-port: 7890
allow-lan: false
mode: rule
log-level: info
ipv6: false

dns:
  enable: true
  ipv6: false
  listen: 0.0.0.0:1053
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  nameserver:
    - https://doh.pub/dns-query
    - https://dns.alidns.com/dns-query
  fake-ip-filter:
    - "*.lan"
    - "*.local"
    - "+.msftconnecttest.com"
    - "+.msftncsi.com"{domain_filters}

proxies:
{chr(10).join(proxies_blocks)}

proxy-groups:
  - name: "🎯 选出口模式（平时只点这里）"
    type: select
    proxies:
{chr(10).join(main_group)}
{extra_groups}
rules:
{vps_ip_rule}  - IP-CIDR,127.0.0.0/8,DIRECT,no-resolve
  - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve
  - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve
  - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve
  - IP-CIDR,100.64.0.0/10,DIRECT,no-resolve
  - IP-CIDR,169.254.0.0/16,DIRECT,no-resolve
  - DOMAIN-SUFFIX,local,DIRECT
  - DOMAIN-SUFFIX,lan,DIRECT
  - DOMAIN-SUFFIX,cn,DIRECT
  - GEOIP,PRIVATE,DIRECT,no-resolve
  - GEOIP,CN,DIRECT
  - MATCH,🎯 选出口模式（平时只点这里）
"""


LOGIN_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>URnetwork Hysteria2 网关登录</title>
<style>
  body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#0b1020;color:#e5e7eb;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
  .card{width:360px;background:#131b2e;border:1px solid #24304d;border-radius:16px;padding:28px;box-shadow:0 20px 50px rgba(0,0,0,.4)}
  h1{margin:0 0 8px;font-size:20px} p{margin:0 0 20px;color:#94a3b8;font-size:13px}
  input{width:100%;box-sizing:border-box;padding:12px 14px;border-radius:10px;border:1px solid #334155;background:#0b1020;color:#fff;font-size:14px;margin-bottom:14px}
  button{width:100%;padding:12px;border:0;border-radius:10px;background:#3b82f6;color:#fff;font-weight:600;font-size:14px;cursor:pointer}
  button:hover{background:#2563eb} .err{color:#f87171;font-size:13px;margin-bottom:12px}
</style></head><body>
<div class="card">
  <h1>🌍 URnetwork 住宅出口网关</h1>
  <p>请输入管理员密码进入换国控制台</p>
  <div id="err" class="err"></div>
  <form onsubmit="return doLogin(event)">
    <input id="pw" type="password" placeholder="管理面板密码" autofocus required>
    <button type="submit">登录</button>
  </form>
</div>
<script>
async function doLogin(e){
  e.preventDefault();
  const r = await fetch('/api/panel-login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:document.getElementById('pw').value})});
  const d = await r.json();
  if(d.ok){location.reload();}else{document.getElementById('err').textContent=d.error||'密码错误';}
  return false;
}
</script></body></html>
"""

APP_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>URnetwork 动态住宅 IP 控制台</title>
<style>
  :root{--bg:#0b1020;--card:#131b2e;--border:#24304d;--text:#e5e7eb;--muted:#94a3b8;--accent:#3b82f6;--ok:#10b981;--warn:#f59e0b;--err:#ef4444}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding:24px 16px}
  .wrap{max-width:920px;margin:0 auto}
  .header{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;gap:12px;flex-wrap:wrap}
  h1{margin:0;font-size:22px} .sub{color:var(--muted);font-size:13px;margin-top:4px}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px;margin-bottom:16px}
  .card{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:20px;margin-bottom:16px}
  .card h2{margin:0 0 12px;font-size:16px;display:flex;align-items:center;gap:8px}
  .badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600}
  .b-ok{background:rgba(16,185,129,.15);color:#34d399} .b-warn{background:rgba(245,158,11,.15);color:#fbbf24} .b-err{background:rgba(239,68,68,.15);color:#f87171}
  .kv{font-size:13px;line-height:1.8;color:var(--muted)} .kv strong{color:var(--text)}
  input,textarea{width:100%;padding:10px 12px;border-radius:10px;border:1px solid #334155;background:#0b1020;color:#fff;font-size:13px;margin-bottom:10px}
  button{padding:9px 14px;border:0;border-radius:9px;background:var(--accent);color:#fff;font-weight:600;font-size:13px;cursor:pointer}
  button:hover{filter:brightness(1.1)} button.sec{background:#1e293b;color:#cbd5e1;border:1px solid #334155}
  button.danger{background:#7f1d1d;color:#fecaca} button:disabled{opacity:.5;cursor:not-allowed}
  .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
  .chips{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px}
  .chip{background:#1e293b;border:1px solid #334155;color:#e2e8f0;padding:7px 12px;border-radius:999px;font-size:12px;cursor:pointer}
  .chip:hover{border-color:var(--accent);color:#fff}
  .list{max-height:280px;overflow-y:auto;border:1px solid var(--border);border-radius:10px}
  .item{display:flex;justify-content:space-between;align-items:center;padding:10px 12px;border-bottom:1px solid #1e293b;font-size:13px}
  .item:last-child{border-bottom:0}
  .tabs{display:flex;gap:8px;margin-bottom:12px}
  .tab{padding:6px 12px;border-radius:8px;background:#1e293b;color:#94a3b8;font-size:12px;cursor:pointer}
  .tab.active{background:var(--accent);color:#fff}
  .msg{padding:10px 12px;border-radius:10px;font-size:13px;margin-top:10px;display:none}
  .msg.ok{display:block;background:rgba(16,185,129,.15);color:#34d399}
  .msg.err{display:block;background:rgba(239,68,68,.15);color:#f87171}
  pre{background:#0b1020;border:1px solid var(--border);border-radius:10px;padding:12px;overflow:auto;font-size:12px;max-height:260px}
</style></head><body>
<div class="wrap">
  <div class="header">
    <div>
      <h1>🌍 URnetwork 动态住宅 IP 控制台</h1>
      <div class="sub">Hysteria2 原生零转发层接入 · 免费档 30 GiB/天 · 一键换国换 IP</div>
    </div>
    <div class="row">
      <button class="sec" onclick="refreshStatus()">刷新状态</button>
      <button class="sec" onclick="logoutPanel()">退出面板</button>
    </div>
  </div>

  <div class="grid">
    <div class="card">
      <h2>⚡ 网关运行状态 <span id="hy2Badge" class="badge b-warn">检测中</span></h2>
      <div class="kv" id="statusBox">加载中...</div>
      <div class="row" style="margin-top:12px">
        <button onclick="probeIp()">🔍 实测当前出口 IP</button>
        <button class="danger" onclick="resetDirect()">切回 VPS 直连兜底</button>
      </div>
      <div id="probeMsg" class="msg"></div>
    </div>

    <div class="card">
      <h2>🔑 导入 URnetwork 账号凭证 <span id="authBadge" class="badge b-warn">未导入</span></h2>
      <div class="tabs">
        <div class="tab active" onclick="showTab('pw',this)">邮箱/密码</div>
        <div class="tab" onclick="showTab('token',this)">JWT / API Key</div>
        <div class="tab" onclick="showTab('manual',this)">手动粘贴代理URL</div>
      </div>

      <div id="tab-pw">
        <input id="urUser" placeholder="URnetwork 邮箱或手机号">
        <input id="urPass" type="password" placeholder="URnetwork 密码">
        <button onclick="loginPassword()">登录并导入 Token</button>
      </div>

      <div id="tab-token" style="display:none">
        <input id="urToken" placeholder="粘贴 by_jwt / urn_ API Key，或一次性 auth_code">
        <div class="row">
          <button onclick="saveToken()">保存 JWT / API Key</button>
          <button class="sec" onclick="redeemCode()">用一次性登录码兑换</button>
        </div>
      </div>

      <div id="tab-manual" style="display:none">
        <input id="manualUrl" placeholder="粘贴 https://<token>.<host>:<port> (来自 ur.io/app/proxies)">
        <button onclick="applyManualUrl()">直接写入 Hysteria2 并生效</button>
      </div>
      <div id="authMsg" class="msg"></div>
    </div>
  </div>

  <div class="card">
    <h2>🌐 一键切换国家 / 动态住宅 IP</h2>
    <div class="chips">
      <div class="chip" onclick="switchLoc('',true,'最佳可用 (Best Available)')">✨ 最佳可用</div>
      <div class="chip" onclick="quickCountry('United States','us')">🇺🇸 美国</div>
      <div class="chip" onclick="quickCountry('Japan','jp')">🇯🇵 日本</div>
      <div class="chip" onclick="quickCountry('Singapore','sg')">🇸🇬 新加坡</div>
      <div class="chip" onclick="quickCountry('United Kingdom','gb')">🇬🇧 英国</div>
      <div class="chip" onclick="quickCountry('Germany','de')">🇩🇪 德国</div>
      <div class="chip" onclick="quickCountry('Canada','ca')">🇨🇦 加拿大</div>
      <div class="chip" onclick="quickCountry('Taiwan','tw')">🇹🇼 台湾</div>
      <div class="chip" onclick="quickCountry('Hong Kong','hk')">🇭🇰 香港</div>
      <div class="chip" onclick="quickCountry('South Korea','kr')">🇰🇷 韩国</div>
    </div>
    <div class="row" style="margin-bottom:10px">
      <input id="q" style="flex:1;margin:0" placeholder="输入英文国家/州/城市搜索在线住宅节点（如 Tokyo、New York、Netherlands）" onkeydown="if(event.key==='Enter')searchLoc()">
      <button onclick="searchLoc()">搜索节点</button>
    </div>
    <div id="switchMsg" class="msg"></div>
    <div id="locList" class="list" style="margin-top:10px;display:none"></div>
  </div>

  <div class="card">
    <h2>📋 Clash Verge (Mihomo) 配置</h2>
    <div class="row" style="margin-bottom:10px">
      <button class="sec" onclick="loadClash()">查看/刷新配置</button>
      <button onclick="copyClash()">复制 YAML 配置</button>
    </div>
    <pre id="clashBox">点击“查看/刷新配置”加载...</pre>
  </div>
</div>

<script>
function showTab(id, el){
  ['pw','token','manual'].forEach(t=>document.getElementById('tab-'+t).style.display=(t===id?'block':'none'));
  document.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  el.classList.add('active');
}
function setMsg(id, ok, text){
  const el=document.getElementById(id);
  el.className='msg '+(ok?'ok':'err');
  el.textContent=text;
}
async function api(url, body){
  const opt = body!==undefined ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {};
  const r = await fetch(url, opt);
  return await r.json();
}
async function refreshStatus(){
  const d = await api('/api/status');
  const hb = document.getElementById('hy2Badge');
  hb.textContent = d.hy2_status;
  hb.className = 'badge ' + (d.hy2_status==='active'?'b-ok':'b-err');
  const ab = document.getElementById('authBadge');
  ab.textContent = d.has_token ? '已导入 Token' : '未导入';
  ab.className = 'badge ' + (d.has_token?'b-ok':'b-warn');
  const ex = d.last_exit_info && d.last_exit_info.ok
    ? `${d.last_exit_info.ip} (${d.last_exit_info.country} ${d.last_exit_info.city} · ${d.last_exit_info.org})`
    : '尚未测速';
  document.getElementById('statusBox').innerHTML =
    `<div>当前地区：<strong>${d.active_location_name}</strong></div>` +
    `<div>上游代理：<strong>${d.active_proxy_masked || '直连兜底'}</strong></div>` +
    `<div>上次测得出口 IP：<strong>${ex}</strong></div>` +
    `<div>Hysteria2 监听：<strong>${d.hy2_listen} (跳跃 ${d.hy2_port_hop})</strong></div>`;
}
async function loginPassword(){
  setMsg('authMsg', true, '正在登录 URnetwork...');
  const d = await api('/api/ur-login', {user_auth:document.getElementById('urUser').value, password:document.getElementById('urPass').value});
  setMsg('authMsg', d.ok, d.ok ? '登录成功！JWT 已安全保存到 VPS。' : ('登录失败：' + (d.error||'未知错误')));
  if(d.ok) refreshStatus();
}
async function saveToken(){
  const d = await api('/api/ur-token', {token:document.getElementById('urToken').value});
  setMsg('authMsg', d.ok, d.ok ? 'Token 已保存！' : (d.error||'保存失败'));
  if(d.ok) refreshStatus();
}
async function redeemCode(){
  setMsg('authMsg', true, '正在兑换一次性登录码...');
  const d = await api('/api/ur-code-login', {auth_code:document.getElementById('urToken').value});
  setMsg('authMsg', d.ok, d.ok ? '兑换成功！JWT 已保存。' : ('兑换失败：' + (d.error||'未知错误')));
  if(d.ok) refreshStatus();
}
async function applyManualUrl(){
  setMsg('authMsg', true, '正在写入 Hysteria2 并重启...');
  const d = await api('/api/manual-proxy', {proxy_url:document.getElementById('manualUrl').value});
  setMsg('authMsg', d.ok, d.ok ? ('已生效！出口 IP：' + JSON.stringify(d.exit_info)) : ('失败：'+(d.error||'未知错误')));
  refreshStatus();
}
async function searchLoc(queryOverride){
  const q = queryOverride !== undefined ? queryOverride : document.getElementById('q').value.trim();
  const d = await api('/api/locations', {query: q});
  const list = document.getElementById('locList');
  if(!d.ok){ setMsg('switchMsg', false, d.error||'查询失败'); return; }
  const locs = d.locations || [];
  list.style.display = 'block';
  if(!locs.length){ list.innerHTML='<div class="item">未找到有在线提供者的地区</div>'; return; }
  list.innerHTML = locs.slice(0, 40).map(l=>{
    const label = [l.name, l.region, l.country].filter((v,i,a)=>v && a.indexOf(v)===i).join(', ');
    const safeLabel = label.replace(/'/g, "\\'");
    return `<div class="item"><div><strong>${label}</strong> <span style="color:#94a3b8">[${l.location_type} · ${l.provider_count} 在线节点]</span></div><button onclick="switchLoc('${l.location_id}',false,'${safeLabel}')">切换到此地</button></div>`;
  }).join('');
}
async function quickCountry(name, code){
  document.getElementById('q').value = name;
  const d = await api('/api/locations', {query: name});
  const locs = (d.locations||[]).filter(l=>l.location_type==='country' && (l.country_code||'').toLowerCase()===code);
  if(locs.length){
    await switchLoc(locs[0].location_id, false, `${locs[0].name} (${locs[0].provider_count} 节点)`);
  }else{
    await searchLoc(name);
  }
}
async function switchLoc(locId, best, name){
  setMsg('switchMsg', true, `正在切换到 ${name}，创建新代理并热重载 Hysteria2...`);
  const d = await api('/api/switch', {location_id:locId, best_available:best, location_name:name});
  if(d.ok){
    const ex = d.exit_info && d.exit_info.ok ? `${d.exit_info.ip} (${d.exit_info.country} ${d.exit_info.city})` : '已切换（测速超时，可稍后点实测）';
    setMsg('switchMsg', true, `切换成功！当前出口：${ex}`);
  }else{
    setMsg('switchMsg', false, '切换失败：' + (d.error||'请先导入 URnetwork 凭证'));
  }
  refreshStatus();
}
async function probeIp(){
  setMsg('probeMsg', true, '正在通过当前上游代理探测真实出口 IP...');
  const d = await api('/api/probe', {});
  if(d.ok){
    setMsg('probeMsg', true, `当前出口 IP：${d.ip} · ${d.country} ${d.region} ${d.city} · ${d.org}`);
  }else{
    setMsg('probeMsg', false, '探测失败：' + (d.error||'超时'));
  }
  refreshStatus();
}
async function resetDirect(){
  const d = await api('/api/reset-direct', {});
  setMsg('probeMsg', d.ok, d.ok ? '已切回 VPS 原生直连兜底' : (d.error||'操作失败'));
  refreshStatus();
}
async function loadClash(){
  const r = await fetch('/api/clash-yaml');
  document.getElementById('clashBox').textContent = await r.text();
}
async function copyClash(){
  const txt = document.getElementById('clashBox').textContent;
  if(!txt || txt.startsWith('点击')) await loadClash();
  await navigator.clipboard.writeText(document.getElementById('clashBox').textContent);
  alert('已复制 Clash Verge YAML 配置');
}
async function logoutPanel(){
  await api('/api/panel-logout', {});
  location.reload();
}
refreshStatus();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _is_authed(self) -> bool:
        raw_cookie = self.headers.get("Cookie", "")
        c = http.cookies.SimpleCookie()
        try:
            c.load(raw_cookie)
        except Exception:
            return False
        m = c.get("ur_sid")
        if not m:
            return False
        sid = m.value
        exp = SESSIONS.get(sid, 0)
        if exp > time.time():
            return True
        SESSIONS.pop(sid, None)
        return False

    def _send_json(self, obj: dict, status: int = 200, extra_headers: dict | None = None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text: str, ctype: str = "text/html; charset=utf-8", status: int = 200):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n <= 0 or n > 1024 * 1024:
            return {}
        raw = self.rfile.read(n).decode("utf-8", errors="ignore")
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/health":
            return self._send_json({"ok": True, "hy2_status": get_hy2_status()})
        if SUB_TOKEN and path == f"/sub/{SUB_TOKEN}.yaml":
            return self._send_text(build_clash_yaml(), ctype="text/yaml; charset=utf-8")
        if path == "/":
            if not self._is_authed():
                return self._send_text(LOGIN_HTML)
            return self._send_text(APP_HTML)
        if not self._is_authed():
            return self._send_json({"ok": False, "error": "unauthorized"}, status=401)
        if path == "/api/status":
            st = load_state()
            return self._send_json({
                "ok": True,
                "hy2_status": get_hy2_status(),
                "has_token": bool(st.get("token")),
                "user_auth": st.get("user_auth", ""),
                "active_location_name": st.get("active_location_name", ""),
                "active_proxy_masked": mask_url(st.get("active_proxy_url", "")),
                "active_client_id": st.get("active_client_id", ""),
                "last_exit_info": st.get("last_exit_info"),
                "hy2_listen": HY2_LISTEN,
                "hy2_port_hop": HY2_PORT_HOP,
            })
        if path == "/api/clash-yaml":
            return self._send_text(build_clash_yaml(), ctype="text/plain; charset=utf-8")
        return self._send_json({"ok": False, "error": "not found"}, status=404)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        body = self._read_json()

        if path == "/api/panel-login":
            pw = str(body.get("password", ""))
            if hmac.compare_digest(pw, PANEL_PASSWORD):
                sid = secrets.token_hex(24)
                SESSIONS[sid] = time.time() + SESSION_TTL
                return self._send_json(
                    {"ok": True},
                    extra_headers={"Set-Cookie": f"ur_sid={sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"},
                )
            return self._send_json({"ok": False, "error": "密码错误"}, status=403)

        if path == "/api/panel-logout":
            return self._send_json(
                {"ok": True},
                extra_headers={"Set-Cookie": "ur_sid=; Path=/; HttpOnly; Max-Age=0"},
            )

        if not self._is_authed():
            return self._send_json({"ok": False, "error": "unauthorized"}, status=401)

        if path == "/api/ur-login":
            user_auth = str(body.get("user_auth", "")).strip()
            password = str(body.get("password", ""))
            if not user_auth or not password:
                return self._send_json({"ok": False, "error": "请填写邮箱/手机号和密码"})
            resp = ur_api("/auth/login-with-password", method="POST", body={"user_auth": user_auth, "password": password})
            jwt = extract_jwt(resp)
            if not jwt:
                err = (resp.get("error") or {}).get("message") or str(resp)
                return self._send_json({"ok": False, "error": err})
            st = load_state()
            st["token"] = jwt
            st["user_auth"] = user_auth
            save_state(st)
            return self._send_json({"ok": True})

        if path == "/api/ur-token":
            tok = str(body.get("token", "")).strip()
            if not tok:
                return self._send_json({"ok": False, "error": "Token 不能为空"})
            st = load_state()
            st["token"] = tok
            save_state(st)
            return self._send_json({"ok": True})

        if path == "/api/ur-code-login":
            code = str(body.get("auth_code", "")).strip()
            if not code:
                return self._send_json({"ok": False, "error": "登录码不能为空"})
            resp = ur_api("/auth/code-login", method="POST", body={"auth_code": code})
            jwt = extract_jwt(resp)
            if not jwt:
                err = (resp.get("error") or {}).get("message") or str(resp)
                return self._send_json({"ok": False, "error": err})
            st = load_state()
            st["token"] = jwt
            save_state(st)
            return self._send_json({"ok": True})

        if path == "/api/manual-proxy":
            purl = str(body.get("proxy_url", "")).strip()
            if not purl.startswith("https://") and not purl.startswith("http://"):
                return self._send_json({"ok": False, "error": "代理 URL 必须以 https:// 或 http:// 开头"})
            ok, msg = write_hy2_config(purl)
            if not ok:
                return self._send_json({"ok": False, "error": f"Hysteria2 重载失败: {msg}"})
            ex = check_exit_ip(purl)
            st = load_state()
            st["active_proxy_url"] = purl
            st["active_location_name"] = "手动导入的 URnetwork 代理"
            st["last_exit_info"] = ex
            st["updated_at"] = int(time.time())
            save_state(st)
            return self._send_json({"ok": True, "exit_info": ex})

        if path == "/api/locations":
            q = str(body.get("query", "")).strip()
            resp = ur_api("/network/find-provider-locations", method="POST", body={"query": q})
            if resp.get("error"):
                return self._send_json({"ok": False, "error": resp["error"].get("message", "查询失败")})
            locs = resp.get("locations") or []
            locs.sort(key=lambda x: (0 if x.get("location_type") == "country" else 1, -(x.get("provider_count") or 0)))
            return self._send_json({"ok": True, "locations": locs})

        if path == "/api/switch":
            st = load_state()
            tok = st.get("token", "")
            if not tok:
                return self._send_json({"ok": False, "error": "请先在右上角导入 URnetwork 账号或 Token"})
            res = switch_location(
                token=tok,
                location_id=body.get("location_id") or None,
                best_available=bool(body.get("best_available")),
                location_name=str(body.get("location_name") or ""),
            )
            return self._send_json(res)

        if path == "/api/probe":
            st = load_state()
            ex = check_exit_ip(st.get("active_proxy_url") or None)
            if ex.get("ok"):
                st["last_exit_info"] = ex
                save_state(st)
            return self._send_json(ex)

        if path == "/api/reset-direct":
            ok, msg = write_hy2_config(None)
            if not ok:
                return self._send_json({"ok": False, "error": msg})
            st = load_state()
            st["active_proxy_url"] = ""
            st["active_location_name"] = "VPS 原生直连（兜底）"
            st["last_exit_info"] = check_exit_ip(None)
            save_state(st)
            return self._send_json({"ok": True})

        return self._send_json({"ok": False, "error": "not found"}, status=404)


def _relay_bidirectional(a: socket.socket, b: socket.socket):
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 120)
            if not r:
                break
            for s in r:
                data = s.recv(16384)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except Exception:
        pass
    finally:
        for s in (a, b):
            try:
                s.close()
            except Exception:
                pass


def _handle_local_proxy_client(client: socket.socket):
    upstream = None
    try:
        client.settimeout(20)
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 16384:
            chunk = client.recv(4096)
            if not chunk:
                return
            buf += chunk
        head, rest = buf.split(b"\r\n\r\n", 1)
        first_line = head.split(b"\r\n", 1)[0].decode("latin1", errors="ignore")
        parts = first_line.split()
        if len(parts) < 2:
            return
        method, target = parts[0].upper(), parts[1]

        proxy_url = load_state().get("active_proxy_url") or ""
        if proxy_url.startswith("https://"):
            p = urllib.parse.urlparse(proxy_url)
            raw = socket.create_connection((p.hostname, p.port or 443), timeout=15)
            ctx = ssl.create_default_context()
            upstream = ctx.wrap_socket(raw, server_hostname=p.hostname)
            upstream.sendall(buf)
            _relay_bidirectional(client, upstream)
        elif method == "CONNECT":
            host, _, port_s = target.rpartition(":")
            upstream = socket.create_connection((host.strip("[]"), int(port_s or 443)), timeout=15)
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            if rest:
                upstream.sendall(rest)
            _relay_bidirectional(client, upstream)
        else:
            p = urllib.parse.urlparse(target)
            upstream = socket.create_connection((p.hostname, p.port or 80), timeout=15)
            upstream.sendall(buf)
            _relay_bidirectional(client, upstream)
    except Exception:
        try:
            client.close()
        except Exception:
            pass
        if upstream:
            try:
                upstream.close()
            except Exception:
                pass


def start_local_http_bridge(port: int):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(128)
    print(f"urnetwork local HTTP bridge listening on 127.0.0.1:{port}", flush=True)
    while True:
        try:
            c, _ = srv.accept()
            threading.Thread(target=_handle_local_proxy_client, args=(c,), daemon=True).start()
        except Exception:
            time.sleep(0.1)


def main():
    if LOCAL_PROXY_PORT > 0:
        threading.Thread(target=start_local_http_bridge, args=(LOCAL_PROXY_PORT,), daemon=True).start()
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    print(f"urnetwork-hy2-gateway listening on http://{LISTEN_HOST}:{LISTEN_PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
