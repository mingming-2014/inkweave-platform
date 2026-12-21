"""InkWeave MVP-C 测试：Streamable HTTP 无状态传输 + OAuth 2.1 + 能力令牌。

运行：python3 -m unittest discover -s tests -v
覆盖：OAuth 元数据 / 动态注册 / PKCE 授权码流 / refresh 轮换 / 令牌校验（exp/iss/aud/吊销）/
scope 强制 / 隐私上限不可提权 / 项目绑定 / 查询串 token 拒绝 / 限流 / 无状态发现 / 状态持久化。
"""
from __future__ import annotations

import http.client
import json
import re
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inkweave.mcp_http import (  # noqa: E402
    ALL_SCOPES, TOOL_SCOPES, OAuthApp, _make_handler, _s256, jwt_sign,
)
from inkweave.mcp_server import TOOLS  # noqa: E402
from inkweave.store import HubStore  # noqa: E402


def _req(port, method, path, *, body=None, form=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=data, headers=hdrs)
    resp = conn.getresponse()
    raw = resp.read()
    status, rh = resp.status, {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return status, rh, raw


def _rpc(port, token, method, params=None, mid=1, headers=None):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}
    hdrs = {"Authorization": f"Bearer {token}"}
    hdrs.update(headers or {})
    status, rh, raw = _req(port, "POST", "/mcp", body=msg, headers=hdrs)
    try:
        parsed = json.loads(raw) if raw else None
    except (ValueError, TypeError):
        parsed = None
    return status, rh, parsed


class HttpOAuthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.store = HubStore(Path(cls.tmp.name) / "inkweave.db")
        cls.pid = cls.store.create_project("HTTP 测试项目", {"topic": "老街"})
        cls.green_ref = cls.store.publish_artifact(
            cls.pid, "draft", "body", "老街的早晨，绿色正文。", "test")["ref"]
        cls.red_ref = cls.store.publish_artifact(
            cls.pid, "draft", "secret", "保密正文，不得出域。", "test", privacy="red")["ref"]
        cls.app = OAuthApp(cls.store, host="127.0.0.1", port=0, identity="cloud")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(cls.app))
        cls.port = cls.httpd.server_address[1]
        cls.app.issuer = f"http://127.0.0.1:{cls.port}"
        cls.app.resource = cls.app.issuer + "/mcp"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.full_token = cls.app.issue_capability_token(
            participant="agent:full", scopes=list(ALL_SCOPES), ttl=3600)["access_token"]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.store.close()
        cls.tmp.cleanup()

    # ------------------------------------------------------------ 工具方法
    def _register(self, redirect_uri="http://127.0.0.1:9999/cb", **extra):
        status, _, raw = _req(self.port, "POST", "/register",
                              body={"redirect_uris": [redirect_uri], "client_name": "测试客户端", **extra})
        self.assertEqual(status, 201, raw)
        return json.loads(raw)

    def _oauth_token(self, scope="project.read library.read", ceiling=None, project_id=None,
                     participant=None, redirect_uri="http://127.0.0.1:9999/cb"):
        client = self._register(redirect_uri)
        verifier = secrets.token_urlsafe(48)
        q = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect_uri,
             "code_challenge": _s256(verifier), "code_challenge_method": "S256",
             "state": "st-123", "resource": self.app.resource, "scope": scope}
        if ceiling:
            q["privacy_ceiling"] = ceiling
        if project_id:
            q["project_id"] = project_id
        if participant:
            q["participant_id"] = participant
        status, _, raw = _req(self.port, "GET", "/authorize?" + urllib.parse.urlencode(q))
        self.assertEqual(status, 200, raw)
        rid = re.search(r'name="rid" value="([^"]+)"', raw.decode("utf-8")).group(1)
        status, rh, _ = _req(self.port, "POST", "/authorize/decision",
                             form={"rid": rid, "decision": "approve"})
        self.assertEqual(status, 302)
        loc = urllib.parse.urlsplit(rh["location"])
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(loc.query).items()}
        self.assertEqual(qs["state"], "st-123")
        self.assertEqual(qs["iss"], self.app.issuer)  # RFC 9207
        status, _, raw = _req(self.port, "POST", "/token", form={
            "grant_type": "authorization_code", "code": qs["code"], "client_id": client["client_id"],
            "redirect_uri": redirect_uri, "code_verifier": verifier, "resource": self.app.resource})
        self.assertEqual(status, 200, raw)
        return json.loads(raw), client, verifier, qs["code"]

    # ------------------------------------------------------------ 元数据与健康
    def test_metadata_and_healthz(self):
        status, _, raw = _req(self.port, "GET", "/.well-known/oauth-authorization-server")
        self.assertEqual(status, 200)
        meta = json.loads(raw)
        self.assertEqual(meta["issuer"], self.app.issuer)
        self.assertEqual(meta["code_challenge_methods_supported"], ["S256"])
        self.assertTrue(meta["authorization_response_iss_parameter_supported"])
        self.assertTrue(meta["client_id_metadata_document_supported"])
        status, _, raw = _req(self.port, "GET", "/.well-known/oauth-protected-resource")
        self.assertEqual(status, 200)
        res = json.loads(raw)
        self.assertEqual(res["resource"], self.app.resource)
        self.assertEqual(res["bearer_methods_supported"], ["header"])
        status, _, raw = _req(self.port, "GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["server"]["version"], "2.4.0")

    # ------------------------------------------------------------ 认证门禁
    def test_missing_token_401_with_resource_metadata(self):
        status, rh, raw = _req(self.port, "POST", "/mcp",
                               body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 401)
        self.assertIn("resource_metadata=", rh.get("www-authenticate", ""))
        self.assertIn("/.well-known/oauth-protected-resource", rh["www-authenticate"])
        self.assertEqual(json.loads(raw)["error"], "invalid_token")

    def test_token_in_query_string_rejected(self):
        status, _, _ = _rpc(self.port, self.full_token, "tools/list",
                            headers={"Authorization": f"Bearer {self.full_token}"})
        self.assertEqual(status, 200)
        status, _, raw = _req(self.port, "POST", "/mcp?access_token=" + self.full_token,
                              body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                              headers={"Authorization": f"Bearer {self.full_token}"})
        self.assertEqual(status, 401)
        self.assertIn("查询串", json.loads(raw)["error_description"])

    def test_expired_token_rejected(self):
        tok = self.app.issue_capability_token(participant="agent:exp", scopes=["project.read"], ttl=-5)
        status, _, raw = _rpc(self.port, tok["access_token"], "tools/list")
        self.assertEqual(status, 401)
        self.assertIn("过期", raw["error_description"])

    def test_wrong_aud_and_iss_rejected(self):
        now = int(time.time())
        base = {"iss": self.app.issuer, "sub": "agent:x", "aud": self.app.resource,
                "iat": now, "exp": now + 600, "jti": "j1", "scopes": ["project.read"],
                "privacy_ceiling": "green"}
        bad_aud = jwt_sign({**base, "aud": "https://evil.example/mcp"}, self.app._key)
        bad_iss = jwt_sign({**base, "iss": "https://evil.example"}, self.app._key)
        for tok in (bad_aud, bad_iss):
            status, _, _ = _rpc(self.port, tok, "tools/list")
            self.assertEqual(status, 401)

    def test_tampered_signature_rejected(self):
        tok = self.full_token.rsplit(".", 1)[0] + "." + "A" * 43
        status, _, _ = _rpc(self.port, tok, "tools/list")
        self.assertEqual(status, 401)

    def test_revoked_jti_rejected(self):
        res = self.app.issue_capability_token(participant="agent:rev", scopes=["project.read"])
        status, _, _ = _rpc(self.port, res["access_token"], "tools/list")
        self.assertEqual(status, 200)
        self.app.revoke_jti(res["jti"])
        status, _, _ = _rpc(self.port, res["access_token"], "tools/list")
        self.assertEqual(status, 401)

    # ------------------------------------------------------------ OAuth 完整流程
    def test_oauth_full_flow_tools_list_and_call(self):
        tok, _, _, _ = self._oauth_token(scope="project.read library.read", participant="agent:reader")
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/list")
        self.assertEqual(status, 200)
        tools = resp["result"]["tools"]
        self.assertEqual(len(tools), 28)
        self.assertEqual([t["name"] for t in tools], sorted(t["name"] for t in TOOLS))
        self.assertEqual(resp["result"]["ttlMs"], 300_000)
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/call",
                               {"name": "inkweave_list_projects", "arguments": {}})
        self.assertEqual(status, 200)
        self.assertFalse(resp["result"]["isError"])
        self.assertIn("structuredContent", resp["result"])
        self.assertEqual(resp["result"]["resultType"], "complete")
        # 审计追溯到令牌参与方
        conn = sqlite3.connect(self.store.db_path)
        row = conn.execute("SELECT participant FROM audit_log ORDER BY rowid DESC LIMIT 1").fetchone()
        conn.close()
        self.assertEqual(row[0], "agent:reader")

    def test_stateless_discover_without_initialize(self):
        status, _, resp = _rpc(self.port, self.full_token, "server/discover",
                               {"_meta": {"protocolVersion": "2026-07-28",
                                          "clientInfo": {"name": "t", "version": "0"}}})
        self.assertEqual(status, 200)
        self.assertEqual(resp["result"]["protocolVersion"], "2026-07-28")
        self.assertEqual(resp["result"]["serverInfo"]["version"], "2.4.0")

    def test_unsupported_protocol_version_32022(self):
        status, _, resp = _rpc(self.port, self.full_token, "tools/list",
                               {"_meta": {"protocolVersion": "1999-01-01"}})
        self.assertEqual(status, 200)
        self.assertEqual(resp["error"]["code"], -32022)

    def test_unknown_method_32601(self):
        status, _, resp = _rpc(self.port, self.full_token, "no/such/method")
        self.assertEqual(resp["error"]["code"], -32601)

    def test_notification_202_and_get_delete_405(self):
        status, _, raw = _req(self.port, "POST", "/mcp",
                              body={"jsonrpc": "2.0", "method": "notifications/initialized"},
                              headers={"Authorization": f"Bearer {self.full_token}"})
        self.assertEqual(status, 202)
        self.assertEqual(raw, b"")
        for m in ("GET", "DELETE"):
            status, rh, _ = _req(self.port, m, "/mcp",
                                 headers={"Authorization": f"Bearer {self.full_token}"})
            self.assertEqual(status, 405)
            self.assertEqual(rh.get("allow"), "POST")

    def test_mcp_method_header_mismatch(self):
        status, _, resp = _rpc(self.port, self.full_token, "tools/list",
                               headers={"Mcp-Method": "tools/call"})
        self.assertEqual(status, 400)
        self.assertEqual(resp["error"]["code"], -32600)

    # ------------------------------------------------------------ OAuth 负向用例
    def test_register_requires_redirect_uris(self):
        status, _, raw = _req(self.port, "POST", "/register", body={"client_name": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"], "invalid_client_metadata")

    def test_cimd_unreachable_rejected(self):
        # client_id 为 https URL 时须能拉到 CIMD 文档；本机拒绝端口模拟不可达（不出外网）
        status, _, raw = _req(self.port, "POST", "/register", body={
            "client_id": "https://127.0.0.1:1/client.json",
            "redirect_uris": ["http://127.0.0.1:9999/cb"]})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"], "invalid_client_metadata")

    def test_authorize_requires_pkce_and_registered_client(self):
        q = {"response_type": "code", "client_id": "nope", "redirect_uri": "http://127.0.0.1:9999/cb",
             "resource": self.app.resource}
        status, _, raw = _req(self.port, "GET", "/authorize?" + urllib.parse.urlencode(q))
        self.assertEqual(status, 400)
        client = self._register()
        q["client_id"] = client["client_id"]
        status, _, raw = _req(self.port, "GET", "/authorize?" + urllib.parse.urlencode(q))
        self.assertEqual(status, 400)
        self.assertIn("PKCE", json.loads(raw)["error_description"])

    def test_authorize_wrong_resource_rejected(self):
        client = self._register()
        verifier = secrets.token_urlsafe(32)
        q = {"response_type": "code", "client_id": client["client_id"],
             "redirect_uri": "http://127.0.0.1:9999/cb",
             "code_challenge": _s256(verifier), "code_challenge_method": "S256",
             "resource": "https://evil.example/mcp"}
        status, _, raw = _req(self.port, "GET", "/authorize?" + urllib.parse.urlencode(q))
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"], "invalid_target")

    def test_wrong_verifier_rejected(self):
        client = self._register()
        verifier = secrets.token_urlsafe(48)
        q = {"response_type": "code", "client_id": client["client_id"],
             "redirect_uri": "http://127.0.0.1:9999/cb",
             "code_challenge": _s256(verifier), "code_challenge_method": "S256",
             "state": "s", "resource": self.app.resource}
        _, _, raw = _req(self.port, "GET", "/authorize?" + urllib.parse.urlencode(q))
        rid = re.search(r'name="rid" value="([^"]+)"', raw.decode()).group(1)
        _, rh, _ = _req(self.port, "POST", "/authorize/decision", form={"rid": rid, "decision": "approve"})
        code = urllib.parse.parse_qs(urllib.parse.urlsplit(rh["location"]).query)["code"][0]
        status, _, raw = _req(self.port, "POST", "/token", form={
            "grant_type": "authorization_code", "code": code, "client_id": client["client_id"],
            "redirect_uri": "http://127.0.0.1:9999/cb", "code_verifier": "wrong-verifier",
            "resource": self.app.resource})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"], "invalid_grant")

    def test_code_replay_rejected(self):
        tok, client, verifier, code = self._oauth_token()
        status, _, raw = _req(self.port, "POST", "/token", form={
            "grant_type": "authorization_code", "code": code, "client_id": client["client_id"],
            "redirect_uri": "http://127.0.0.1:9999/cb", "code_verifier": verifier,
            "resource": self.app.resource})
        self.assertEqual(status, 400)  # 一次性授权码

    def test_deny_flow_redirects_access_denied_with_iss(self):
        client = self._register()
        verifier = secrets.token_urlsafe(32)
        q = {"response_type": "code", "client_id": client["client_id"],
             "redirect_uri": "http://127.0.0.1:9999/cb",
             "code_challenge": _s256(verifier), "code_challenge_method": "S256",
             "state": "s2", "resource": self.app.resource}
        _, _, raw = _req(self.port, "GET", "/authorize?" + urllib.parse.urlencode(q))
        rid = re.search(r'name="rid" value="([^"]+)"', raw.decode()).group(1)
        status, rh, _ = _req(self.port, "POST", "/authorize/decision", form={"rid": rid, "decision": "deny"})
        self.assertEqual(status, 302)
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(rh["location"]).query)
        self.assertEqual(qs["error"][0], "access_denied")
        self.assertEqual(qs["iss"][0], self.app.issuer)

    def test_refresh_rotation_old_refresh_dead(self):
        tok, client, _, _ = self._oauth_token()
        status, _, raw = _req(self.port, "POST", "/token", form={
            "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
            "client_id": client["client_id"], "resource": self.app.resource})
        self.assertEqual(status, 200)
        new = json.loads(raw)
        self.assertNotEqual(new["refresh_token"], tok["refresh_token"])
        status, _, _ = _rpc(self.port, new["access_token"], "tools/list")
        self.assertEqual(status, 200)
        status, _, raw = _req(self.port, "POST", "/token", form={
            "grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
            "client_id": client["client_id"]})
        self.assertEqual(status, 400)  # 旧 refresh 已轮换失效

    # ------------------------------------------------------------ scope / 隐私 / 项目绑定
    def test_scope_enforcement(self):
        tok = self.app.issue_capability_token(participant="agent:ro", scopes=["project.read"])
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/call",
                               {"name": "inkweave_publish_artifact",
                                "arguments": {"project_id": self.pid, "kind": "draft", "name": "x",
                                              "content": "y", "author": "a"}})
        self.assertEqual(status, 200)
        self.assertTrue(resp["result"]["isError"])
        self.assertIn("artifact.publish", resp["result"]["content"][0]["text"])
        # 只读令牌读项目正常
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/call",
                               {"name": "inkweave_get_brief", "arguments": {"project_id": self.pid}})
        self.assertFalse(resp["result"]["isError"])

    def test_admin_scope_covers_all_tools(self):
        tok = self.app.issue_capability_token(participant="agent:admin", scopes=["admin"])
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/call",
                               {"name": "inkweave_list_projects", "arguments": {}})
        self.assertFalse(resp["result"]["isError"])

    def test_ceiling_capped_by_server_identity(self):
        # cloud 身份下申请 red 上限 → 压回 green
        res = self.app.issue_capability_token(participant="agent:c",
                                              scopes=["project.read", "library.read"], ceiling="red")
        self.assertEqual(res["privacy_ceiling"], "green")
        # red 产物越权读 → 与不存在同一错误（不泄露存在性）
        for ref in (self.red_ref, "proj_nonexist/draft/nope@1"):
            status, _, resp = _rpc(self.port, res["access_token"], "tools/call",
                                   {"name": "inkweave_read_artifact", "arguments": {"ref": ref}})
            self.assertTrue(resp["result"]["isError"])
            self.assertIn("找不到产物", resp["result"]["content"][0]["text"])
        # 请求参数 privacy_ceiling=red 不能提权
        status, _, resp = _rpc(self.port, res["access_token"], "tools/call",
                               {"name": "inkweave_search_sources",
                                "arguments": {"project_id": self.pid, "privacy_ceiling": "red"}})
        self.assertFalse(resp["result"]["isError"])
        sc = resp["result"]["structuredContent"]
        self.assertIn("privacy_ceiling", sc.get("ignored_params", []))

    def test_project_binding(self):
        other = self.store.create_project("另一个项目", {})
        tok = self.app.issue_capability_token(participant="agent:bound", scopes=["project.read"],
                                              project_id=self.pid)
        # 绑定项目内正常
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/call",
                               {"name": "inkweave_get_brief", "arguments": {}})
        self.assertFalse(resp["result"]["isError"])
        self.assertEqual(resp["result"]["structuredContent"]["project"]["id"], self.pid)
        # 跨项目拒绝
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/call",
                               {"name": "inkweave_get_brief", "arguments": {"project_id": other}})
        self.assertTrue(resp["result"]["isError"])
        # list_projects 只回绑定项目
        status, _, resp = _rpc(self.port, tok["access_token"], "tools/call",
                               {"name": "inkweave_list_projects", "arguments": {}})
        ids = [p["id"] for p in resp["result"]["structuredContent"]["projects"]]
        self.assertEqual(ids, [self.pid])

    def test_rate_limit_429(self):
        old = self.app.rate_limit
        self.app.rate_limit = 3
        try:
            tok = self.app.issue_capability_token(participant="agent:rate", scopes=["project.read"])
            codes = [_rpc(self.port, tok["access_token"], "ping")[0] for _ in range(4)]
            self.assertEqual(codes[:3], [200, 200, 200])
            self.assertEqual(codes[3], 429)
        finally:
            self.app.rate_limit = old

    # ------------------------------------------------------------ 直发令牌与持久化
    def test_direct_capability_token_and_state_persistence(self):
        res = self.app.issue_capability_token(participant="agent:direct", scopes=["project.read"], ttl=600)
        status, _, resp = _rpc(self.port, res["access_token"], "tools/list")
        self.assertEqual(status, 200)
        # 重启（新实例读同一状态文件）后旧令牌仍可验证：密钥持久化
        app2 = OAuthApp(self.store, host="127.0.0.1", port=self.port, identity="cloud")
        claims = app2._verify_bearer(res["access_token"])
        self.assertEqual(claims["sub"], "agent:direct")
        self.assertTrue(self.app.state_path.exists())

    def test_tool_scope_map_covers_all_tools(self):
        self.assertEqual(set(TOOL_SCOPES), {t["name"] for t in TOOLS})
        self.assertTrue(set(TOOL_SCOPES.values()) <= set(ALL_SCOPES))


if __name__ == "__main__":
    unittest.main()
