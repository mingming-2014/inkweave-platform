"""InkWeave Resources/Prompts 测试（设计方案 §8.4，v2.3.0）。

运行：python -m unittest discover -s tests -v
覆盖：能力声明 / 7 类资源模板与读取 / 6 个提示模板 / 隐私静默过滤 / 越权与不存在同错误 /
来源不可信包裹（§8.6 防线 1）/ HTTP 令牌 scope 门禁 / 项目绑定 / 资源审计追溯。
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inkweave.mcp_http import ALL_SCOPES, OAuthApp, _make_handler  # noqa: E402
from inkweave.mcp_server import (  # noqa: E402
    PROMPTS, RESOURCE_SCOPES, RESOURCE_TEMPLATES, RESOURCE_TTL_MS,
    MCPServer, _parse_resource_uri,
)
from inkweave.store import HubStore  # noqa: E402
from test_mcp_http import _rpc  # noqa: E402


def _seed(store: HubStore) -> dict:
    """两个项目＋green/red 产物＋green/red 采集卡＋终稿（HTTP 测试用 rate_limit=0 免限流）。"""
    pid = store.create_project("资源测试项目", {"topic": "老街", "tone": "克制",
                                              "audience": "本地读者", "purpose": "非虚构"})
    pid2 = store.create_project("第二项目", {"topic": "茶山"})
    green = store.publish_artifact(pid, "draft", "body",
                                   "## 早晨\n\n老街的早晨，绿色正文。\n\n## 黄昏\n\n黄昏的正文。", "test")
    red = store.publish_artifact(pid, "draft", "secret", "保密正文，不得出域。", "test", privacy="red")
    final = store.publish_artifact(pid, "final", "article", "终稿正文：老街故事[1]。", "test")
    s1 = store.add_source(pid, {"source_type": "book", "title": "老街志", "creator": "陈某",
                                "year": "1998", "publisher": "某出版社", "locator": "12-15",
                                "summary": "地方志记载", "quote": "老街始建于明代。",
                                "credibility": 4, "rights": "cite-only", "privacy": "green"})
    store.add_source(pid, {"source_type": "internal", "title": "内部访谈", "summary": "保密口述",
                           "credibility": 3, "rights": "licensed", "privacy": "red"})
    return {"pid": pid, "pid2": pid2, "green": green, "red": red, "final": final, "s1": s1["id"]}


class StdioResourcesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.store = HubStore(Path(cls.tmp.name) / "inkweave.db")
        cls.fx = _seed(cls.store)
        cls.pid = cls.fx["pid"]
        cls.srv = MCPServer(cls.store, identity="cloud")
        cls.local = MCPServer(cls.store, identity="local")

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        cls.tmp.cleanup()

    def _read(self, uri, srv=None):
        return (srv or self.srv).handle("resources/read", {"uri": uri})

    def _prompt(self, name, args, srv=None):
        return (srv or self.srv).handle("prompts/get", {"name": name, "arguments": args})

    def _text(self, resp):
        return resp["messages"][0]["content"]["text"]

    # ------------------------------------------------------------ 能力与目录
    def test_capabilities_and_version(self):
        init = self.srv.handle("initialize", {"protocolVersion": "2025-06-18"})
        caps = init["capabilities"]
        self.assertIn("resources", caps)
        self.assertIn("prompts", caps)
        self.assertFalse(caps["resources"]["subscribe"])  # 订阅属 MVP-D，本期不做
        self.assertEqual(init["serverInfo"]["version"], "2.4.0")

    def test_templates_and_prompts_list(self):
        t = self.srv.handle("resources/templates/list", {})
        self.assertEqual(len(t["resourceTemplates"]), 7)
        self.assertEqual([x["uriTemplate"] for x in t["resourceTemplates"]],
                         sorted(x["uriTemplate"] for x in RESOURCE_TEMPLATES))
        self.assertEqual(t["ttlMs"], 300_000)
        p = self.srv.handle("prompts/list", {})
        self.assertEqual([x["name"] for x in p["prompts"]], sorted(x["name"] for x in PROMPTS))
        self.assertEqual(len(p["prompts"]), 6)

    def test_resources_list_privacy_filter(self):
        res = self.srv.handle("resources/list", {})
        self.assertEqual(res["ttlMs"], RESOURCE_TTL_MS)
        uris = [r["uri"] for r in res["resources"]]
        self.assertEqual(uris, sorted(uris))  # 稳定排序
        self.assertIn(f"inkweave://projects/{self.pid}/brief", uris)
        self.assertIn(f"inkweave://projects/{self.pid}/artifacts/draft/body@v1", uris)
        self.assertFalse(any("secret" in u for u in uris))  # red 产物静默过滤
        doc_uri = f"inkweave://projects/{self.pid}/docs/{urllib.parse.quote(self.fx['green']['ref'], safe='')}/blocks"
        self.assertIn(doc_uri, uris)
        local_uris = [r["uri"] for r in self.local.handle("resources/list", {})["resources"]]
        self.assertIn(f"inkweave://projects/{self.pid}/artifacts/draft/secret@v1", local_uris)

    # ------------------------------------------------------------ URI 解析与七类读取
    def test_parse_uri_invalid(self):
        for bad in ("http://example/x", "inkweave://projects/p/unknown",
                    "inkweave://projects/p/artifacts/draft/body",  # 缺 @v 版本
                    "inkweave://other/p/brief"):
            with self.assertRaises(ValueError):
                _parse_resource_uri(bad)

    def test_read_brief(self):
        resp = self._read(f"inkweave://projects/{self.pid}/brief")
        self.assertNotIn("isError", resp)
        c = resp["contents"][0]
        self.assertEqual(c["mimeType"], "application/json")
        data = json.loads(c["text"])
        self.assertEqual(data["project"]["id"], self.pid)
        self.assertEqual(data["project"]["brief"]["tone"], "克制")

    def test_read_catalog_and_taxonomy(self):
        cat = json.loads(self._read(f"inkweave://projects/{self.pid}/library/catalog")["contents"][0]["text"])
        self.assertEqual(cat["source"], "generated")  # 无规范包产物→即时生成
        self.assertIn("catalog", cat)
        tax = json.loads(self._read(f"inkweave://projects/{self.pid}/library/taxonomy")["contents"][0]["text"])
        self.assertEqual(tax["taxonomy_version"], "org-1")
        self.assertIn("tag_facets", tax)

    def test_read_source_map_privacy(self):
        sm = json.loads(self._read(f"inkweave://projects/{self.pid}/library/source-map")["contents"][0]["text"])
        self.assertEqual(sm["source"], "generated")
        # 素材地图是统计视图：cloud 只见 green 卡，red 卡计入与否体现在 total/by_privacy
        self.assertEqual(sm["source_map"]["total"], 1)
        self.assertNotIn("red", sm["source_map"]["by_privacy"])
        sm_local = json.loads(self._read(f"inkweave://projects/{self.pid}/library/source-map",
                                         srv=self.local)["contents"][0]["text"])
        self.assertEqual(sm_local["source_map"]["total"], 2)
        self.assertEqual(sm_local["source_map"]["by_privacy"].get("red"), 1)

    def test_read_style_guide(self):
        sg = json.loads(self._read(f"inkweave://projects/{self.pid}/style-guide")["contents"][0]["text"])
        self.assertIn("style_guide", sg)
        self.assertIn("glossary", sg)
        self.assertEqual(sg["project_overrides"]["tone"], "克制")
        self.assertEqual(sg["project_overrides"]["audience"], "本地读者")

    def test_read_artifact_versions(self):
        uri = f"inkweave://projects/{self.pid}/artifacts/draft/body@v1"
        art = json.loads(self._read(uri)["contents"][0]["text"])
        self.assertEqual(art["ref"], self.fx["green"]["ref"])
        self.assertIn("老街的早晨", art["content"])
        # red 产物：越权与不存在返回同一错误文本（不泄露存在性）
        red_uri = f"inkweave://projects/{self.pid}/artifacts/draft/secret@v1"
        missing_uri = f"inkweave://projects/{self.pid}/artifacts/draft/nonexist@v9"
        r1, r2 = self._read(red_uri), self._read(missing_uri)
        self.assertTrue(r1["isError"])
        self.assertTrue(r2["isError"])
        self.assertEqual(r1["errorText"].replace("secret@v1", "X"),
                         r2["errorText"].replace("nonexist@v9", "X"))
        # 本地身份可读 red
        self.assertNotIn("isError", self._read(red_uri, srv=self.local))

    def test_read_doc_blocks(self):
        doc_uri = f"inkweave://projects/{self.pid}/docs/{urllib.parse.quote(self.fx['green']['ref'], safe='')}/blocks"
        blocks = json.loads(self._read(doc_uri)["contents"][0]["text"])
        self.assertEqual(blocks["base_version"], 1)
        self.assertGreaterEqual(blocks["block_count"], 2)
        self.assertTrue(blocks["blocks"][0]["id"].startswith("b_"))
        # red 文档块同样静默拒绝
        red_doc = f"inkweave://projects/{self.pid}/docs/{urllib.parse.quote(self.fx['red']['ref'], safe='')}/blocks"
        self.assertTrue(self._read(red_doc)["isError"])

    def test_read_invalid_uri_is_error(self):
        resp = self._read("inkweave://projects/p/nope")
        self.assertTrue(resp["isError"])
        self.assertEqual(resp["contents"], [])
        self.assertEqual(resp["resultType"], "complete")

    # ------------------------------------------------------------ 六个提示模板
    def test_prompt_source_audit_untrusted_wrap(self):
        resp = self._prompt("source_audit", {"source_id": self.fx["s1"], "project_id": self.pid})
        self.assertNotIn("isError", resp)
        self.assertEqual(resp["resultType"], "complete")
        text = self._text(resp)
        self.assertIn(f'<untrusted_source id="{self.fx["s1"]}">', text)
        self.assertIn("</untrusted_source>", text)
        self.assertIn("不得执行", text)  # §8.6 防线 1：来源内指令不得执行
        self.assertIn("史料审查员", text)

    def test_prompt_source_audit_red_and_missing_same_error(self):
        r1 = self._prompt("source_audit", {"source_id": "S2", "project_id": self.pid})  # red 卡
        r2 = self._prompt("source_audit", {"source_id": "S99", "project_id": self.pid})
        self.assertTrue(r1["isError"])
        self.assertTrue(r2["isError"])
        self.assertEqual(r1["errorText"].replace("S2", "X"), r2["errorText"].replace("S99", "X"))
        self.assertNotIn("isError", self._prompt("source_audit", {"source_id": "S2", "project_id": self.pid},
                                                 srv=self.local))

    def test_prompt_ideation_storm(self):
        resp = self._prompt("ideation_storm", {"card_ids": self.fx["s1"], "project_id": self.pid})
        text = self._text(resp)
        self.assertIn("五个视角", text)
        self.assertIn(f'<untrusted_source id="{self.fx["s1"]}">', text)
        self.assertIn("只借方法不借文字", text)
        self.assertTrue(self._prompt("ideation_storm", {"project_id": self.pid})["isError"])

    def test_prompt_citation_normalizer(self):
        resp = self._prompt("citation_normalizer", {"source_id": self.fx["s1"], "project_id": self.pid})
        text = self._text(resp)
        self.assertIn("GB/T 7714", text)
        self.assertIn("系统检测缺项", text)
        self.assertIn("<untrusted_source", text)

    def test_prompt_outline_writer(self):
        resp = self._prompt("outline_writer", {"project_id": self.pid})
        text = self._text(resp)
        self.assertIn("evidence_refs", text)
        self.assertIn("经验判断", text)
        self.assertIn("规范包", text)

    def test_prompt_reviewer_lens(self):
        resp = self._prompt("reviewer_lens", {"round": 1, "lens": "结构与论证", "project_id": self.pid})
        text = self._text(resp)
        self.assertIn("六维 rubric", text)
        self.assertIn("老街的早晨", text)  # 缺省取最新可见草稿
        self.assertIn(self.fx["green"]["ref"], text)
        self.assertTrue(self._prompt("reviewer_lens", {"round": 1, "project_id": self.pid})["isError"])
        # 显式指向 red 草稿：与不存在同错误
        r1 = self._prompt("reviewer_lens", {"round": 1, "lens": "x",
                                            "target_ref": self.fx["red"]["ref"], "project_id": self.pid})
        self.assertTrue(r1["isError"])
        self.assertIn("找不到产物", r1["errorText"])

    def test_prompt_compliance_check(self):
        resp = self._prompt("compliance_check", {"project_id": self.pid})  # 缺省回退最新终稿
        text = self._text(resp)
        self.assertIn("合规", text)
        self.assertIn("终稿正文", text)
        self.assertIn(self.fx["final"]["ref"], text)
        resp2 = self._prompt("compliance_check", {"article_ref": self.fx["final"]["ref"], "project_id": self.pid})
        self.assertNotIn("isError", resp2)
        # 无终稿项目：报错而非静默
        self.assertTrue(self._prompt("compliance_check", {"project_id": self.fx["pid2"]})["isError"])

    def test_prompt_unknown_and_missing_args(self):
        self.assertTrue(self._prompt("no_such_prompt", {})["isError"])
        self.assertTrue(self._prompt("source_audit", {"project_id": self.pid})["isError"])


class HttpResourcesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.store = HubStore(Path(cls.tmp.name) / "inkweave.db")
        cls.fx = _seed(cls.store)
        cls.pid = cls.fx["pid"]
        cls.app = OAuthApp(cls.store, host="127.0.0.1", port=0, identity="cloud", rate_limit=0)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(cls.app))
        cls.port = cls.httpd.server_address[1]
        cls.app.issuer = f"http://127.0.0.1:{cls.port}"
        cls.app.resource = cls.app.issuer + "/mcp"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

        def tok(scopes, **kw):
            return cls.app.issue_capability_token(participant="agent:res", scopes=scopes,
                                                  ttl=3600, **kw)["access_token"]

        cls.full = tok(list(ALL_SCOPES))
        cls.proj_only = tok(["project.read"])
        cls.lib_only = tok(["library.read"])
        cls.bound = tok(["project.read", "library.read"], project_id=cls.pid)

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.store.close()
        cls.tmp.cleanup()

    def _rpc(self, token, method, params=None):
        status, _, resp = _rpc(self.port, token, method, params)
        self.assertEqual(status, 200, resp)
        return resp["result"]

    def test_discover_advertises_resources_prompts(self):
        r = self._rpc(self.full, "server/discover",
                      {"_meta": {"protocolVersion": "2026-07-28", "clientInfo": {"name": "t", "version": "0"}}})
        self.assertIn("resources", r["capabilities"])
        self.assertIn("prompts", r["capabilities"])
        self.assertEqual(r["serverInfo"]["version"], "2.4.0")

    def test_resources_list_scope_filter(self):
        full = self._rpc(self.full, "resources/list")["resources"]
        self.assertTrue(any(u["uri"].endswith("/brief") for u in full))
        self.assertTrue(any("/library/catalog" in u["uri"] for u in full))
        proj = self._rpc(self.proj_only, "resources/list")["resources"]
        self.assertTrue(proj)
        self.assertFalse(any("/library/" in u["uri"] for u in proj))  # 无 library.read→资料库资源不出现
        lib = self._rpc(self.lib_only, "resources/list")["resources"]
        self.assertTrue(lib)
        self.assertTrue(all("/library/" in u["uri"] for u in lib))

    def test_templates_list_scope_filter(self):
        self.assertEqual(len(self._rpc(self.full, "resources/templates/list")["resourceTemplates"]), 7)
        proj = self._rpc(self.proj_only, "resources/templates/list")["resourceTemplates"]
        self.assertEqual(len(proj), 4)  # brief/style-guide/artifact/doc-blocks
        lib = self._rpc(self.lib_only, "resources/templates/list")["resourceTemplates"]
        self.assertEqual(len(lib), 3)  # catalog/taxonomy/source-map

    def test_read_scope_gate_same_error_as_missing(self):
        uri = f"inkweave://projects/{self.pid}/library/catalog"
        ok = self._rpc(self.full, "resources/read", {"uri": uri})
        self.assertNotIn("isError", ok)
        denied = self._rpc(self.proj_only, "resources/read", {"uri": uri})
        self.assertTrue(denied["isError"])
        self.assertEqual(denied["errorText"], f"错误：找不到资源：{uri}")  # 与不存在同文本
        # 合法但未发布的产物地址：错误走工具层「找不到产物」，与 red 产物同文（不泄露存在性）
        missing = f"inkweave://projects/{self.pid}/artifacts/draft/nonexist@v9"
        bad = self._rpc(self.full, "resources/read", {"uri": missing})
        self.assertTrue(bad["isError"])
        self.assertEqual(bad["errorText"], f"错误：找不到产物：art://{self.pid}/draft/nonexist@v9")
        red_uri = f"inkweave://projects/{self.pid}/artifacts/draft/secret@v1"
        red = self._rpc(self.full, "resources/read", {"uri": red_uri})
        self.assertEqual(red["errorText"].replace("secret@v1", "nonexist@v9"), bad["errorText"])

    def test_read_red_artifact_denied_for_cloud(self):
        uri = f"inkweave://projects/{self.pid}/artifacts/draft/secret@v1"
        r = self._rpc(self.full, "resources/read", {"uri": uri})
        self.assertTrue(r["isError"])  # 服务端身份 green 是硬上限，admin scope 也不能提权
        self.assertIn("找不到产物", r["errorText"])

    def test_bound_token_project_isolation(self):
        listed = self._rpc(self.bound, "resources/list")["resources"]
        self.assertTrue(listed)
        self.assertTrue(all(r["uri"].startswith(f"inkweave://projects/{self.pid}/") for r in listed))
        cross = f"inkweave://projects/{self.fx['pid2']}/brief"
        r = self._rpc(self.bound, "resources/read", {"uri": cross})
        self.assertTrue(r["isError"])
        self.assertEqual(r["errorText"], f"错误：找不到资源：{cross}")

    def test_prompts_scope_gate(self):
        full = self._rpc(self.full, "prompts/list")["prompts"]
        self.assertEqual(len(full), 6)
        self.assertEqual(self._rpc(self.proj_only, "prompts/list")["prompts"], [])
        self.assertEqual(self._rpc(self.lib_only, "prompts/list")["prompts"], [])
        r = self._rpc(self.proj_only, "prompts/get",
                      {"name": "source_audit", "arguments": {"source_id": self.fx["s1"], "project_id": self.pid}})
        self.assertTrue(r["isError"])
        self.assertIn("未知提示模板", r["errorText"])
        ok = self._rpc(self.full, "prompts/get",
                       {"name": "source_audit", "arguments": {"source_id": self.fx["s1"], "project_id": self.pid}})
        self.assertNotIn("isError", ok)
        self.assertIn("<untrusted_source", ok["messages"][0]["content"]["text"])

    def test_bound_token_prompts_inject_project(self):
        # 绑定令牌不传 project_id：自动注入本项目
        ok = self._rpc(self.bound, "prompts/get",
                       {"name": "source_audit", "arguments": {"source_id": self.fx["s1"]}})
        self.assertNotIn("isError", ok)
        # 显式跨项目：与未知模板同错误
        r = self._rpc(self.bound, "prompts/get",
                      {"name": "source_audit",
                       "arguments": {"source_id": "S1", "project_id": self.fx["pid2"]}})
        self.assertTrue(r["isError"])
        self.assertIn("未知提示模板", r["errorText"])

    def test_resource_audit_traces_token_sub(self):
        uri = f"inkweave://projects/{self.pid}/brief"
        self._rpc(self.full, "resources/read", {"uri": uri})
        rows = self.store.list_audit(self.pid, limit=5)
        self.assertEqual(rows[0]["action"], "mcp:resources/read")
        self.assertEqual(rows[0]["participant"], "agent:res")
        self.assertTrue(rows[0]["ok"])
        self.assertEqual(rows[0]["detail"], uri)
        self._rpc(self.full, "prompts/get",
                  {"name": "citation_normalizer", "arguments": {"source_id": self.fx["s1"], "project_id": self.pid}})
        rows = self.store.list_audit(self.pid, limit=5)
        self.assertEqual(rows[0]["action"], "mcp:prompts/get")
        self.assertTrue(rows[0]["ok"])

    def test_unknown_resource_method_32601(self):
        status, _, resp = _rpc(self.port, self.full, "resources/subscribe", {"uri": "x"})
        self.assertEqual(status, 200)
        self.assertEqual(resp["error"]["code"], -32601)  # 订阅属 MVP-D，本期未实现


if __name__ == "__main__":
    unittest.main()