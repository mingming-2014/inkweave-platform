"""统一交换 schema（novel-asset-exchange/v1）测试：映射、往返、幂等、红线。

证据等级：L1 单元（映射/校验）＋ L2 流程（导出→导入往返）＋ L4 对抗（red 出域/入域、fact 拒收）。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inkweave.exchange import (  # noqa: E402
    SCHEMA, credibility_to_int, credibility_to_letter, exchange_id, export_inkweave,
    hebi_asset_to_record, hebi_evidence_to_record, hebi_fact_to_record, import_into_inkweave,
    make_envelope, record_to_hebi_asset, source_type_to_hebi, source_type_to_ink,
)
from inkweave.mcp_server import TOOLS, HubMCP, MCPServer  # noqa: E402
from inkweave.store import HubStore  # noqa: E402


def _card(title="建州府志", **kw):
    base = {"source_type": "local_gazetteer", "title": title, "creator": "佚名",
            "year": "1998", "publisher": "建州出版社", "locator": "卷三·舆地",
            "quote": "州治在瓯宁县。", "summary": "记载州治所在", "credibility": 4,
            "rights": "public-domain", "privacy": "green"}
    base.update(kw)
    return base


class ExchangeMappingTest(unittest.TestCase):
    """L1：字段映射与指纹。"""

    def test_credibility_letter_int(self):
        for letter, n in (("A", 5), ("B", 4), ("C", 3), ("D", 2)):
            self.assertEqual(credibility_to_int(letter), (n, []))
            self.assertEqual(credibility_to_letter(n), letter)
        self.assertEqual(credibility_to_letter(0), "D")
        self.assertEqual(credibility_to_letter(1), "D")
        n, warns = credibility_to_int("X")
        self.assertEqual(n, 3)
        self.assertTrue(warns)
        self.assertEqual(credibility_to_int(None), (3, []))
        self.assertEqual(credibility_to_int(9), (5, []))

    def test_source_type_mapping(self):
        self.assertEqual(source_type_to_ink("book"), ("professional_book", []))
        self.assertEqual(source_type_to_ink("web"), ("web", []))
        mapped, warns = source_type_to_ink("interview")
        self.assertEqual(mapped, "internal")
        self.assertTrue(warns)
        mapped, warns = source_type_to_ink("novel")
        self.assertEqual(mapped, "novel")  # InkWeave 原生类型直通
        self.assertFalse(warns)
        self.assertEqual(source_type_to_hebi("local_gazetteer")[0], "book")
        self.assertEqual(source_type_to_hebi("film_tv")[0], "script")
        self.assertEqual(source_type_to_hebi("forum")[0], "web")
        self.assertTrue(source_type_to_hebi("novel")[1])  # 有损要警告

    def test_exchange_id_stable(self):
        a = exchange_id("evidence", {"title": "T", "quote": "Q", "locator": "L", "claim": "C"})
        b = exchange_id("evidence", {"claim": "C", "locator": "L", "quote": "Q", "title": "T"})
        self.assertEqual(a, b)
        self.assertEqual(len(a), 16)
        c = exchange_id("evidence", {"title": "T", "quote": "Q2", "locator": "L", "claim": "C"})
        self.assertNotEqual(a, c)

    def test_hebi_evidence_row_to_record(self):
        row = {"id": "ev_1", "title": "访谈", "source_type": "interview", "relation": "支持",
               "excerpt": "原文摘录", "locator": "第2段", "credibility": "B", "status": "archived"}
        rec = hebi_evidence_to_record(row, "proj_x")
        self.assertEqual(rec["kind"], "evidence")
        self.assertEqual(rec["quote"], "原文摘录")
        self.assertEqual(rec["credibility"], 4)
        self.assertEqual(rec["source_type_norm"], "internal")
        self.assertIsNone(rec["rights"])
        self.assertTrue(any("rights" in w for w in rec["warnings"]))
        self.assertEqual(rec["provenance"]["platform"], "hebi")

    def test_hebi_fact_and_asset_helpers(self):
        fact = hebi_fact_to_record({"id": "fact_1", "name": "沈酌", "attrs_json": {"text": "主角"}}, "proj_x")
        self.assertEqual(fact["kind"], "fact")
        self.assertEqual(fact["claim"], "主角")
        asset = record_to_hebi_asset(hebi_evidence_to_record(
            {"id": "ev_1", "title": "访谈", "excerpt": "摘录", "credibility": "B"}, "proj_x"))
        self.assertEqual(asset["kind"], "text")
        self.assertTrue(asset["note"].startswith("exchange:"))
        body = json.loads(asset["content"])
        self.assertEqual(body["schema"], SCHEMA)
        self.assertEqual(body["hebi_hint"]["credibility"], "B")
        # 还原：hebi 素材 preview 回读为原记录
        import base64
        row = {"id": "asset_1", "name": asset["name"], "note": asset["note"],
               "preview": "data:application/json;base64," + base64.b64encode(asset["content"].encode()).decode()}
        back = hebi_asset_to_record(row, "proj_x")
        self.assertEqual(back["exchange_id"], body["record"]["exchange_id"])
        self.assertEqual(back["provenance"]["reimported_via"], "hebi-asset")

    def test_hebi_asset_red_and_fact_rejected(self):
        rec = hebi_evidence_to_record({"id": "ev_1", "title": "T", "excerpt": "Q"}, "proj_x")
        rec["privacy"] = "red"
        with self.assertRaises(ValueError):
            record_to_hebi_asset(rec)
        with self.assertRaises(ValueError):
            record_to_hebi_asset({"kind": "fact", "title": "F"})


class ExchangeRoundTripTest(unittest.TestCase):
    """L2：导出→导入往返与幂等。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = HubStore(Path(self.tmp.name) / "inkweave.db")
        self.pid = self.store.create_project("交换测试", {"reader": "test"})
        self.store.add_source(self.pid, _card())
        self.store.add_source(self.pid, _card("内部通讯", source_type="internal", rights="cite-only",
                                              privacy="amber", quote="内部口径。", summary="内部摘要"))
        self.store.add_source(self.pid, _card("保密纪要", source_type="internal", rights="cite-only",
                                              privacy="red", quote="保密内容。", summary="保密摘要"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_export_filters_red_and_cloud_amber(self):
        env_local = export_inkweave(self.store, self.pid, identity="local")
        titles = {r["title"] for r in env_local["records"]}
        self.assertIn("建州府志", titles)
        self.assertIn("内部通讯", titles)
        self.assertNotIn("保密纪要", titles)  # red 任何身份都不出域
        self.assertTrue(env_local["warnings"])
        env_cloud = export_inkweave(self.store, self.pid, identity="cloud")
        titles_c = {r["title"] for r in env_cloud["records"]}
        self.assertEqual(titles_c, {"建州府志"})  # cloud 连 amber 也不可见

    def test_roundtrip_idempotent(self):
        env = export_inkweave(self.store, self.pid, identity="local")
        pid2 = self.store.create_project("接收方", {})
        res = import_into_inkweave(self.store, pid2, env, identity="local")
        self.assertEqual(len(res["added"]), 2)
        self.assertFalse(res["rejected"])
        # 再导一次：全部重复，不新增
        res2 = import_into_inkweave(self.store, pid2, env, identity="local")
        self.assertEqual(res2["added"], [])
        self.assertEqual(len(res2["duplicates"]), 2)

    def test_evidence_derivation_and_idempotent(self):
        # 先派一条证据（走 add_evidence 同逻辑：直接构造 evidence 记录）
        env = export_inkweave(self.store, self.pid, identity="local")
        ev_rec = next(r for r in env["records"] if r["title"] == "建州府志")
        ev_rec = dict(ev_rec, kind="evidence")
        ev_rec["exchange_id"] = exchange_id("evidence", ev_rec)
        env_ev = make_envelope([ev_rec], platform="inkweave", project_id=self.pid)
        pid2 = self.store.create_project("证据接收", {})
        res = import_into_inkweave(self.store, pid2, env_ev, identity="local")
        self.assertEqual(len(res["derived_evidence"]), 1)
        self.assertTrue(res.get("evidence_ref"))
        # 幂等：同 exchange_id 不再派
        res2 = import_into_inkweave(self.store, pid2, env_ev, identity="local")
        self.assertEqual(res2["derived_evidence"], [])
        self.assertTrue(any("幂等" in (s.get("reason") or "") for s in res2["evidence_skipped"]))

    def test_forbidden_rights_no_evidence(self):
        env = export_inkweave(self.store, self.pid, identity="local")
        rec = dict(next(r for r in env["records"] if r["title"] == "建州府志"), kind="evidence")
        rec["rights"] = "forbidden"
        rec["exchange_id"] = exchange_id("evidence", rec)
        pid2 = self.store.create_project("禁用权利", {})
        res = import_into_inkweave(self.store, pid2, make_envelope([rec], platform="hebi", project_id="x"))
        self.assertEqual(res["derived_evidence"], [])
        self.assertTrue(any("权利不允许" in (s.get("reason") or "") for s in res["evidence_skipped"]))

    def test_missing_rights_defaults_forbidden(self):
        rec = hebi_evidence_to_record({"id": "ev_9", "title": "无权利来源", "excerpt": "引文",
                                       "source_type": "web", "credibility": "B"}, "proj_h")
        pid2 = self.store.create_project("hebi 来源", {})
        res = import_into_inkweave(self.store, pid2, make_envelope([rec], platform="hebi", project_id="proj_h"))
        self.assertEqual(len(res["added"]), 1)
        card = self.store.get_source(pid2, res["added"][0])
        self.assertEqual(card["rights"], "forbidden")
        self.assertTrue(any("forbidden" in w for w in res["exchange_warnings"]))


class ExchangeRedLineTest(unittest.TestCase):
    """L4：red 入域拒收、fact 拒收、坏包拒收。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = HubStore(Path(self.tmp.name) / "inkweave.db")
        self.pid = self.store.create_project("红线测试", {})

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_red_record_rejected(self):
        rec = hebi_evidence_to_record({"id": "ev_1", "title": "保密", "excerpt": "Q"}, "p")
        rec["privacy"] = "red"
        res = import_into_inkweave(self.store, self.pid, make_envelope([rec], platform="hebi", project_id="p"),
                                   identity="local")
        self.assertEqual(res["added"], [])
        self.assertEqual(len(res["rejected"]), 1)
        self.assertIn("red", res["rejected"][0]["reason"])

    def test_fact_rejected(self):
        fact = hebi_fact_to_record({"id": "fact_1", "name": "事实"}, "p")
        res = import_into_inkweave(self.store, self.pid, make_envelope([fact], platform="hebi", project_id="p"))
        self.assertEqual(len(res["rejected"]), 1)
        self.assertIn("fact", res["rejected"][0]["reason"])

    def test_bad_envelope_rejected(self):
        with self.assertRaises(ValueError):
            import_into_inkweave(self.store, self.pid, {"schema": "wrong/v9", "records": []})
        with self.assertRaises(ValueError):
            import_into_inkweave(self.store, self.pid, {"schema": SCHEMA, "records": "not-a-list"})


class ExchangeMCPToolTest(unittest.TestCase):
    """L2：MCP 工具面（28 工具、导出/导入分支、scope 映射）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = HubStore(Path(self.tmp.name) / "inkweave.db")
        self.pid = self.store.create_project("工具测试", {})
        self.store.add_source(self.pid, _card())
        self.hub = HubMCP(self.store, identity="cloud")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_tool_count_and_names(self):
        names = [t["name"] for t in TOOLS]
        self.assertEqual(len(names), 28)
        self.assertIn("inkweave_export_exchange", names)
        self.assertIn("inkweave_import_exchange", names)
        server = MCPServer(self.store)
        init = server.handle("initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(init["serverInfo"]["version"], "2.4.0")
        self.assertIn("28 个工具", init["instructions"])

    def test_export_import_via_mcp(self):
        text, err = self.hub.call_tool("inkweave_export_exchange", {"project_id": self.pid})
        self.assertFalse(err, text)
        env = json.loads(text)["envelope"]
        self.assertEqual(env["schema"], SCHEMA)
        self.assertEqual(len(env["records"]), 1)
        pid2 = self.store.create_project("MCP 接收", {})
        text, err = self.hub.call_tool("inkweave_import_exchange",
                                       {"project_id": pid2, "envelope": env})
        self.assertFalse(err, text)
        res = json.loads(text)
        self.assertEqual(len(res["added"]), 1)

    def test_export_to_file(self):
        dest = Path(self.tmp.name) / "out"
        text, err = self.hub.call_tool("inkweave_export_exchange",
                                       {"project_id": self.pid, "destination": str(dest)})
        self.assertFalse(err, text)
        path = Path(json.loads(text)["path"])
        self.assertTrue(path.exists())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["schema"], SCHEMA)

    def test_import_requires_envelope_or_file(self):
        text, err = self.hub.call_tool("inkweave_import_exchange", {"project_id": self.pid})
        self.assertTrue(err)

    def test_http_scope_mapping(self):
        from inkweave.mcp_http import TOOL_SCOPES
        self.assertEqual(TOOL_SCOPES["inkweave_export_exchange"], "export")
        self.assertEqual(TOOL_SCOPES["inkweave_import_exchange"], "library.write")
        self.assertEqual(set(TOOL_SCOPES), {t["name"] for t in TOOLS})


if __name__ == "__main__":
    unittest.main()
