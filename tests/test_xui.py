import copy
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from xui.app import serve
from xui.services import Operator, Panel, Problem, Snapshot, https_outbound
from xui.switcher import Store, Switcher

KEY = "urn_test_key_only"
TAG = "urnetwork-out"
INBOUND = "vless-ws-ur"
JAPAN = {"id": "jp", "name": "Japan", "code": "JP", "count": 3}
CANADA = {"id": "ca", "name": "Canada", "code": "CA", "count": 2}
LEGACY = {"tag": TAG, "protocol": "http", "settings": {
    "servers": [{"address": "127.0.0.1", "port": 7929}]}}
RULE = {"type": "field", "inboundTag": [INBOUND], "outboundTag": TAG}


def initial():
    return Snapshot({
        "stats": {}, "dns": {"servers": ["localhost"]},
        "outbounds": [{"tag": "direct", "protocol": "freedom"},
                      {"tag": "blocked", "protocol": "blackhole"}],
        "routing": {"rules": [
            {"type": "field", "inboundTag": ["api"], "outboundTag": "api"},
            {"type": "field", "ip": ["geoip:private"], "outboundTag": "blocked"},
            {"type": "field", "network": "tcp,udp", "outboundTag": "direct"},
        ]},
    }, ["api", INBOUND], "https://test.example/204")


class FakePanel:
    def __init__(self):
        self.snapshot = initial()
        self.updates = []
        self.stop = False
        self.fail_probe = False
        self.fail_route = False
        self.after_probe = None
        self.after_write = None

    def running(self):
        if self.stop:
            raise Problem("Xray stopped")

    def read(self):
        return copy.deepcopy(self.snapshot)

    def probe(self, outbound):
        if self.after_probe:
            self.after_probe()
        if self.fail_probe:
            raise Problem("probe")
        return 130

    def verify_routes(self, inbounds, tag):
        if self.fail_route:
            raise Problem("route mismatch")

    def write(self, snapshot):
        self.snapshot = copy.deepcopy(snapshot)
        self.updates.append(snapshot)
        if self.after_write:
            fn, self.after_write = self.after_write, None
            fn()


class FakeProvider:
    def __init__(self):
        self.pro = False
        self.clients = {}
        self.operations = []
        self.created = 0
        self.fail_remove = self.fail_create = False

    def request(self, service, url, *, token="", body=None, **kwargs):
        if url.endswith("/provider-locations"):
            return {"locations": [
                {"location_type": "country", "location_id": c["id"], "name": c["name"],
                 "country_code": c["code"].lower(), "provider_count": c["count"]}
                for c in (JAPAN, CANADA)
            ]}
        if token != KEY:
            raise Problem("bad credential")
        if url.endswith("/proxies"):
            return {"clients": list(self.clients.values()), "plan": {"pro": self.pro}}
        if url.endswith("/remove-client"):
            cid = body["client_id"]
            self.operations.append(("delete", cid))
            if self.fail_remove:
                return {"error": {"message": "private-" + KEY}}
            del self.clients[cid]
            return {}
        if url.endswith("/auth-client"):
            target = body["proxy_config"]["initial_device_state"]["location"]["connect_location_id"]
            self.operations.append(("create", target))
            if self.fail_create:
                return {"error": {"message": "private-" + KEY}}
            self.created += 1
            cid = str(self.created)
            proxy = {"auth_token": "T" + cid, "https_proxy_url": "https://proxy.example.org:9443"}
            self.clients[cid] = {"client_id": cid, "proxy_client": proxy}
            return {"client_id": cid, "proxy_config_result": proxy}
        raise AssertionError(url)


class WireTests(unittest.TestCase):
    def test_token_is_not_duplicated(self):
        for record in [
            {"https_proxy_url": "https://AbCd.proxy.example.org:4545", "auth_token": "ABCD"},
            {"https_proxy_url": "https://proxy.example.org:4545", "auth_token": "abcd"},
            {"proxy_host": "proxy.example.org", "https_proxy_port": 4545, "auth_token": "abcd"},
        ]:
            output = https_outbound(record, TAG)
            self.assertEqual(output["settings"], {"address": "abcd.proxy.example.org", "port": 4545})
            tls = output["streamSettings"]
            self.assertEqual(tls["security"], "tls")
            self.assertEqual(tls["tlsSettings"]["serverName"], "abcd.proxy.example.org")
            self.assertNotIn("allowInsecure", tls["tlsSettings"])

    def test_reject_wrong_proxy_address(self):
        for bad in ("http://token.proxy.example", "https://evil@proxy.example.org",
                    "https://127.0.0.1:443", "https://x.y.local", "https://x.y.org:70000",
                    "https://x.y.org/path"):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                https_outbound({"https_proxy_url": bad}, TAG)

    def test_panel_rejects_remote_cleartext(self):
        with self.assertRaises(Problem):
            Panel("http://panel.example.net/test", "secret")

    @patch("xui.services.request")
    def test_real_panel_shapes(self, http):
        panel = Panel("http://127.0.0.1:43210/base/", "token")
        first = initial()
        http.return_value = {"success": True, "obj": json.dumps({
            "xraySetting": first.template, "inboundTags": first.tags, "outboundTestUrl": first.test_url,
        })}
        self.assertEqual(panel.read(), first)
        self.assertEqual(http.call_args.args[1], "http://127.0.0.1:43210/base/panel/api/xray/")
        panel.write(first)
        self.assertTrue(http.call_args.kwargs["form"])
        self.assertEqual(http.call_args.kwargs["body"]["outboundTestUrl"], first.test_url)
        http.return_value = {"success": True, "obj": {"success": False, "error": KEY}}
        with self.assertRaises(Problem) as ctx:
            panel.probe(LEGACY)
        self.assertNotIn(KEY, str(ctx.exception))

    @patch("xui.services.request")
    def test_route_verification_checks_each_inbound(self, http):
        panel = Panel("http://127.0.0.1/base", "token")
        http.side_effect = [
            {"success": True, "obj": {"matched": True, "outboundTag": TAG}},
            {"success": True, "obj": {"matched": True, "outboundTag": "direct"}},
        ]
        with self.assertRaises(Problem):
            panel.verify_routes([INBOUND, "another"], TAG)
        self.assertEqual([c.kwargs["body"]["inboundTag"] for c in http.call_args_list],
                         [INBOUND, "another"])
        self.assertTrue(http.call_args.args[1].endswith("/xray/routeTest"))

    @patch("xui.services.request", return_value={"unknown": []})
    def test_dont_treat_invalid_list_as_empty(self, http):
        with self.assertRaises(Problem):
            Operator(KEY).inventory()

    @patch("xui.services.request")
    def test_explicit_provision_only_persists_the_new_key(self, http):
        http.side_effect = [{"by_jwt": "short-session"}, {"clients": []}, {"api_key": KEY}]
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "state.json")
            tool = Switcher(FakePanel(), store, TAG, [INBOUND])
            tool.act("provision", {"revision": "", "code": "single-use"})
            self.assertEqual(store.read()["key"], KEY)
            self.assertNotIn("short-session", store.path.read_text())
            self.assertNotIn("single-use", store.path.read_text())
            self.assertEqual(http.call_args.kwargs["token"], "short-session")
            self.assertTrue(http.call_args.args[1].endswith("/account/api-key"))
            with self.assertRaises(Problem):
                tool.act("provision", {"revision": tool.status()["revision"], "code": "again"})
            self.assertEqual(http.call_count, 3)

    @patch("xui.services.request", return_value={"error": {"message": "expired"}})
    def test_expired_code_stops_before_key_creation(self, http):
        with self.assertRaises(Problem):
            Operator.provision("fixture")
        self.assertEqual(http.call_count, 1)


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider()
        self.panel = FakePanel()
        wire = patch("xui.services.request", side_effect=self.provider.request)
        wire.start()
        self.addCleanup(wire.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "state.json")
        self.tool = Switcher(self.panel, self.store, TAG, [INBOUND])
        self.act("key", key=KEY)

    def act(self, action="switch", **kwargs):
        self.tool.act(action, {"revision": self.tool.status()["revision"], **kwargs})

    def test_config_is_scoped_and_secrets_never_returned(self):
        original = self.panel.read()
        self.act(country="jp")
        current = self.panel.read()
        self.assertEqual(current.template["outbounds"][:-1], original.template["outbounds"])
        self.assertEqual(current.template["routing"]["rules"].pop(2), RULE)
        current.template["outbounds"].pop()
        self.assertEqual(current, original)
        self.assertEqual(self.tool.status()["active"], JAPAN)
        self.assertNotIn(KEY, json.dumps(self.tool.status()))
        self.assertNotIn("proxy.example", self.store.path.read_text())
        if os.name == "posix":
            self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)

    def test_migrate_existing_bridge(self):
        original = self.panel.snapshot.template
        original["outbounds"].append(LEGACY)
        original["routing"]["rules"].insert(2, RULE)
        self.act(country="auto")
        self.assertEqual(self.provider.operations, [("create", {"best_available": True})])
        self.assertEqual(self.panel.snapshot.template["routing"], original["routing"])
        self.assertEqual(len(self.panel.snapshot.template["outbounds"]), 3)
        self.assertNotIn("7929", json.dumps(self.panel.snapshot.template))

    def test_free_tier_replaces_only_its_own_client(self):
        self.act(country="jp")
        self.act(country="ca")
        self.assertEqual(self.provider.operations, [
            ("create", {"location_id": "jp"}), ("delete", "1"), ("create", {"location_id": "ca"})])
        self.assertEqual(len(self.panel.snapshot.template["outbounds"]), 3)
        self.assertEqual(self.panel.snapshot.template["routing"]["rules"].count(RULE), 1)

    def test_never_delete_an_unmanaged_proxy(self):
        self.provider.clients["external"] = {"client_id": "external"}
        with self.assertRaises(Problem):
            self.act(country="jp")
        self.assertFalse(self.provider.operations)
        self.assertFalse(self.panel.updates)

    def test_delete_failure_prevents_creation(self):
        self.act(country="jp")
        self.provider.fail_remove = True
        with self.assertRaises(Problem) as ctx:
            self.act(country="ca")
        self.assertNotIn(KEY, str(ctx.exception))
        self.assertEqual(self.tool.status()["active"], JAPAN)
        self.assertEqual(self.provider.created, 1)

    def test_create_failure_is_visible(self):
        self.act(country="jp")
        self.provider.fail_create = True
        with self.assertRaises(Problem):
            self.act(country="ca")
        self.assertTrue(self.tool.status()["interrupted"])
        self.assertIsNone(self.tool.status()["active"])

    def test_pro_keeps_old_proxy_until_success_and_retries_cleanup(self):
        self.provider.pro = True
        self.act(country="jp")
        self.panel.fail_probe = True
        with self.assertRaises(Problem):
            self.act(country="ca")
        self.assertEqual(set(self.provider.clients), {"1", "2"})
        self.assertEqual(self.tool.status()["active"], JAPAN)
        self.panel.fail_probe = False
        self.provider.fail_remove = True
        with self.assertRaises(Problem):
            self.act("retry")
        self.assertTrue(self.tool.status()["cleanup"])
        self.provider.fail_remove = False
        self.act("retry")
        self.assertEqual(set(self.provider.clients), {"2"})
        self.assertEqual(self.tool.status()["active"], CANADA)

    def test_retry_survives_restart_without_second_create(self):
        self.panel.fail_probe = True
        with self.assertRaises(Problem):
            self.act(country="jp")
        self.assertFalse(self.panel.updates)
        self.panel.fail_probe = False
        self.tool = Switcher(self.panel, self.store, TAG, [INBOUND])
        self.act("retry")
        self.assertEqual(self.provider.created, 1)
        self.assertIsNone(self.tool.status()["pending"])

    def test_concurrent_changes_preserved(self):
        self.panel.after_probe = lambda: self.panel.snapshot.template.update(log={"loglevel": "info"})
        with self.assertRaises(Problem):
            self.act(country="jp")
        self.assertFalse(self.panel.updates)
        self.assertEqual(self.panel.snapshot.template["log"]["loglevel"], "info")

    def test_same_country_reuses_pending_proxy(self):
        self.panel.fail_probe = True
        with self.assertRaises(Problem):
            self.act(country="jp")
        self.panel.fail_probe = False
        self.act(country="jp")
        self.assertEqual(self.provider.created, 1)
        self.assertEqual(self.tool.status()["active"], JAPAN)

    def test_no_rollback_over_later_manual_edit(self):
        self.panel.after_write = lambda: self.panel.snapshot.template.update(log={"loglevel": "info"})
        with self.assertRaises(Problem):
            self.act(country="jp")
        self.assertEqual(self.panel.snapshot.template["log"]["loglevel"], "info")
        self.assertEqual(len(self.panel.updates), 1)

    def test_conflicting_and_shared_routes(self):
        for rule in [dict(RULE, outboundTag="direct"), dict(RULE, inboundTag=["other"])]:
            self.panel.snapshot = initial()
            self.panel.snapshot.template["routing"]["rules"].append(rule)
            with self.assertRaises(Problem):
                self.act(country="jp")
        self.assertFalse(self.provider.operations)

    def test_route_mismatch_rolls_back_before_retiring_pro_proxy(self):
        self.provider.pro = True
        self.act(country="jp")
        before = self.panel.read()
        self.panel.fail_route = True
        with self.assertRaisesRegex(Problem, "route mismatch"):
            self.act(country="ca")
        self.assertEqual(self.panel.read(), before)
        self.assertEqual(set(self.provider.clients), {"1", "2"})
        self.assertEqual(self.tool.status()["active"], JAPAN)
        self.panel.fail_route = False
        self.act("retry")
        self.assertEqual(set(self.provider.clients), {"2"})
        self.assertEqual(self.tool.status()["active"], CANADA)

    def test_rollback_on_partial_commit(self):
        before = self.panel.read()

        def fail():
            raise Problem("reload failed")

        self.panel.after_write = fail
        with self.assertRaises(Problem):
            self.act(country="ca")
        self.assertEqual(self.panel.read(), before)
        self.assertEqual(len(self.panel.updates), 2)
        self.assertEqual(self.tool.status()["pending"], CANADA)

    def test_refuse_conflicts_before_delete(self):
        self.act(country="jp")
        self.panel.snapshot.template["outbounds"][-1]["settings"]["port"] = 42
        with self.assertRaises(Problem):
            self.act(country="ca")
        self.assertEqual(len(self.provider.operations), 1)

    def test_missing_inbound_stopped_core_stale_page_and_double_click(self):
        revision = self.tool.status()["revision"]
        self.act(country="jp")
        with self.assertRaises(Problem):
            self.tool.act("switch", {"revision": revision, "country": "ca"})
        with self.tool.lock, self.assertRaises(Problem):
            self.act(country="ca")
        with self.assertRaises(Problem):
            self.act(country="unknown")
        self.panel.stop = True
        with self.assertRaises(Problem):
            self.act(country="ca")
        self.panel.stop = False
        self.panel.snapshot.tags.remove(INBOUND)
        with self.assertRaises(Problem):
            self.act(country="ca")
        self.assertEqual(len(self.provider.operations), 1)

    def test_invalid_key_does_not_replace_valid_key(self):
        with self.assertRaises(Problem):
            self.act("key", key="urn_invalid_key")
        self.assertEqual(self.store.read()["key"], KEY)

    def test_session_boundary(self):
        password = "local-fixture-password"
        with serve(0, password, self.tool) as srv:
            worker = threading.Thread(target=srv.serve_forever, daemon=True)
            worker.start()
            try:
                def post(action, body=None, **extra):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=3)
                    conn.request("POST", "/api/" + action, json.dumps(body or {}),
                                 {"Content-Type": "application/json", "X-URX-Client": "web", **extra})
                    res = conn.getresponse()
                    text = res.read().decode()
                    conn.close()
                    self.assertNotIn(KEY, text)
                    return res
                self.assertEqual(post("status").status, 401)
                auth = post("login", {"password": password})
                cookie = auth.getheader("Set-Cookie")
                self.assertIn("HttpOnly", cookie)
                sid = cookie.split(";")[0]
                self.assertEqual(post("status", Cookie=sid).status, 200)
                self.assertEqual(post("switch", Cookie=sid, Origin="https://wrong.example").status, 403)
                self.assertEqual(post("logout", Cookie=sid).status, 200)
                self.assertEqual(post("status", Cookie=sid).status, 401)
            finally:
                srv.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
