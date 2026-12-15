"""Serialize country changes and change only explicitly managed Xray entries."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading

from .services import Operator, Problem, Snapshot, client_id, https_outbound


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


class Store:
    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        try:
            result = json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise Problem("状态文件无法读取，请检查权限或从备份恢复。") from None
        if not isinstance(result, dict) or result.get("version") != 1:
            raise Problem("状态格式不匹配。请使用独立的新版数据目录。")
        return result

    def save(self, data):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        data.update(version=1, revision=secrets.token_hex(12))
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=".switch-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(data, out, ensure_ascii=False)
                out.flush()
                os.fsync(out.fileno())
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)


def is_legacy(outbound):
    servers = outbound.get("settings", {}).get("servers")
    return (outbound.get("protocol") == "http" and
            servers == [{"address": "127.0.0.1", "port": 7929}])


def plan(snapshot, state, tag, inbounds, replacement=None):
    """Validate ownership before touching the operator, then build a fresh template."""
    config = copy.deepcopy(snapshot.template)
    outputs = config.get("outbounds")
    rules = config.get("routing", {}).get("rules")
    if not isinstance(outputs, list) or not outputs or not isinstance(rules, list):
        raise Problem("Xray 模板缺少出站或路由列表。")
    if not inbounds or not set(inbounds).issubset(snapshot.tags):
        raise Problem("目标入站不存在，请检查 3x-ui 入站标签和 XUI_INBOUND_TAGS。")
    if config["routing"].get("script"):
        raise Problem("自定义路由脚本可能覆盖入站规则，请先检查 3x-ui。")
    hits = [i for i, item in enumerate(outputs) if item.get("tag") == tag]
    if len(hits) > 1 or hits == [0]:
        raise Problem("不能接管重复标签或默认出站。请使用独立出站标签。")
    if hits:
        target = outputs[hits[0]]
        known = fingerprint(target) in (state.get("applied"), state.get("writing"))
        if not known and not (is_legacy(target) and not state.get("applied")):
            raise Problem("同名出站已存在或被手动修改，未覆盖。请核对 XUI_OUTBOUND_TAG。")
        if replacement:
            outputs[hits[0]] = replacement
    elif replacement:
        outputs.append(replacement)

    # Retain API and deny rules. Never silently repurpose another inbound.
    wanted = set(inbounds)
    covered = set()
    for rule in rules:
        scope = rule.get("inboundTag") or []
        if not isinstance(scope, list):
            raise Problem("发现无法识别的入站路由，请在 3x-ui 检查。")
        if rule.get("outboundTag") == tag:
            if not scope or not set(scope) <= wanted:
                raise Problem("已有其他流量使用此出站，已停止修改。")
            if set(rule) - {"type", "inboundTag", "outboundTag", "ruleTag"}:
                raise Problem("现有出站带有额外匹配条件，请先核对路由。")
            covered.update(scope)
        elif wanted.intersection(scope):
            raise Problem("目标入站已有不同路由，请在 3x-ui 中先处理冲突。")
    missing = [name for name in inbounds if name not in covered]
    if missing:
        blocked = {o.get("tag") for o in outputs if o.get("protocol") == "blackhole"}
        at = next((i for i, r in enumerate(rules)
                   if not r.get("inboundTag") and r.get("outboundTag") not in blocked), len(rules))
        rules.insert(at, {"type": "field", "inboundTag": missing, "outboundTag": tag})
    return Snapshot(config, snapshot.tags, snapshot.test_url)


class Switcher:
    def __init__(self, panel, store, tag, inbounds, operator=Operator):
        self.panel, self.store, self.operator = panel, store, operator
        self.tag, self.inbounds = tag, inbounds
        self.lock = threading.Lock()

    def status(self):
        data = self.store.read()
        return {
            "revision": data.get("revision", ""),
            "connected": bool(data.get("key")),
            "tag": self.tag, "inbounds": self.inbounds,
            "active": (data.get("active") or {}).get("country"),
            "pending": (data.get("pending") or {}).get("country"),
            "cleanup": bool(data.get("retire")),
            "delay": data.get("delay"), "busy": self.lock.locked(),
            "interrupted": bool(data.get("interrupted")),
        }

    def countries(self):
        return [{"id": "auto", "name": "自动选择", "code": "", "count": 0},
                *self.operator.countries()]

    def _preflight(self, state):
        self.panel.running()
        snapshot = self.panel.read()
        plan(snapshot, state, self.tag, self.inbounds)
        return snapshot

    def act(self, action, request):
        if not self.lock.acquire(blocking=False):
            raise Problem("已有操作正在进行，请稍后刷新。")
        try:
            state = self.store.read()
            if request.get("revision") != state.get("revision", ""):
                raise Problem("状态已经更新，请刷新后重试。")
            if action == "provision":
                if state.get("key"):
                    raise Problem("已经设置过密钥。需要更换时请直接导入新 API Key。")
                self._preflight(state)
                self.store.save(state)
                state["key"] = self.operator.provision(request.get("code"))
                try:
                    self.store.save(state)
                except OSError:
                    raise Problem("专用密钥已创建但未保存。请先在 URnetwork 撤销该密钥。") from None
                return "已生成并保存专用密钥。"
            if action == "key":
                key = request.get("key", "")
                self._preflight(state)
                inventory = self.operator(key).inventory()
                owned = {state[k]["id"] for k in ("active", "pending") if state.get(k)}
                if state.get("retire"):
                    owned.add(state["retire"])
                if key != state.get("key") and not owned.issubset(inventory.clients):
                    raise Problem("新凭证不包含当前管理的代理，原凭证已保留。")
                state["key"] = key
                self.store.save(state)
                return "凭证和目标入站已验证。"
            if action not in {"switch", "retry"}:
                raise Problem("不支持该操作。")
            operator = self.operator(state.get("key"))
            snapshot = self._preflight(state)
            inventory = operator.inventory()
            if state.get("retire"):
                self._retire(operator, state, inventory)
                if action == "retry":
                    return "旧代理已释放。"
            pending = state.get("pending")
            reuse = (pending and pending["country"]["id"] == request.get("country")
                     and pending["id"] in inventory.clients)
            if action == "retry" or reuse:
                if not pending or pending["id"] not in inventory.clients:
                    raise Problem("没有可重试的代理。请刷新并重新选择国家。")
                proxy = inventory.clients[pending["id"]].get("proxy_client")
            else:
                country = next((row for row in self.countries()
                                if row["id"] == request.get("country")), None)
                if not country:
                    raise Problem("这个国家暂不可用，请刷新国家列表。")
                proxy = self._create(operator, state, inventory, country)
            return self._sync(operator, state, snapshot, proxy)
        finally:
            self.lock.release()

    def _create(self, operator, state, inventory, country):
        active = (state.get("active") or {}).get("id")
        pending = (state.get("pending") or {}).get("id")
        if not inventory.pro and set(inventory.clients) - {active, pending}:
            raise Problem("免费名额已被其他代理占用。请到 URnetwork 官网核对，本工具不会删除它。")
        # An unsynced candidate can be replaced. Keep a working Pro proxy until
        # its replacement has been tested and read back successfully.
        to_release = ["pending"] if inventory.pro else ["pending", "active"]
        self.store.save(state)  # Check write access before the first irreversible call.
        for role in to_release:
            old = state.get(role)
            if not old:
                continue
            if old["id"] in inventory.clients:
                operator.remove(old["id"])
            state.pop(role)
            if role == "active":
                state.pop("delay", None)
                state["interrupted"] = True
            self.store.save(state)
        result = operator.create(country)
        identifier = client_id(result)
        if not identifier or identifier in inventory.clients:
            raise Problem("未取得新代理的唯一编号，请到 URnetwork 官网核实后再试。")
        state["pending"] = {"id": identifier, "country": country}
        self.store.save(state)
        return result.get("proxy_config_result")

    def _sync(self, operator, state, previous, proxy):
        outbound = https_outbound(proxy, self.tag)
        updated = plan(previous, state, self.tag, self.inbounds, outbound)
        delay = self.panel.probe(outbound)
        if self.panel.read() != previous:
            raise Problem("检测到 3x-ui 配置变动，未覆盖。请重试同步。")
        state["writing"] = fingerprint(outbound)
        self.store.save(state)
        try:
            if previous != updated:
                self.panel.write(updated)
                if self.panel.read() != updated:
                    raise Problem("回读配置不一致。")
            self.panel.running()
            self.panel.verify_routes(self.inbounds, self.tag)
        except Problem as exc:
            # The panel may have saved the template before a failed hot reload.
            # Restore only our exact write, never somebody else's edit.
            try:
                current = self.panel.read()
                if current == updated and previous != updated:
                    self.panel.write(previous)
                    current = self.panel.read()
                if current != previous:
                    raise Problem("配置已变更。")
            except Problem:
                raise Problem("无法确定出站状态。请先检查 3x-ui，再重试同步。") from None
            raise Problem(f"{exc} 已核实原模板。新代理保留，可重试同步。") from None
        old = state.get("active")
        state.update(active=state.pop("pending"), delay=delay, applied=state.pop("writing"))
        state.pop("interrupted", None)
        if old:
            state["retire"] = old["id"]
        self.store.save(state)
        if old:
            self._retire(operator, state, operator.inventory())
        return "已通过连通测试，并同步到 3x-ui。"

    def _retire(self, operator, state, inventory):
        identifier = state["retire"]
        if identifier in inventory.clients and identifier != state["active"]["id"]:
            operator.remove(identifier)
        state.pop("retire")
        self.store.save(state)
