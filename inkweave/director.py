"""导演（编排器）：把「多模型配合写一篇文章」拆成 13 个阶段（S0–S12）的状态机。

阶段：
  S0  intake → S1 collect(三路并行) → S2 ideate → S3 organize → S4 classify → S5 normalize
  → S6 outline → S7 draft(按隐私路由并行) → S8 review(评审团) ⇄ S9 revise(定点修订)
  → S10 copyedit(统稿 + 参考文献 + 合规检查) → S11 delivery(交付) → S12 retrospective(沉淀)
人工门禁：G1 Brief、G2 资料板 + 灵感 + 大纲、G3 终稿（默认自动通过；--interactive 时在终端选择）。

编排原则（详见设计文档）：
- 黑板共享：正文只存产物库，消息只带引用、结论、成本；
- 单写者：每节同一时刻只有一个执笔；评审者只读 + 批注，不直接改稿；
- 隐私路由：red 来源只进本地资料库与本地模型上下文包，red 章节只交给本地模型执笔与评审；
- 权利门禁：forbidden / inspiration-only 的来源卡不可派证据、不可被正文引用；
- 评估-优化循环：评审团按同一 rubric 打分，有 blocking/major 或均分 < 阈值 → 定点修订，最多 N 轮。
"""
from __future__ import annotations

import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .adapters import (
    DEFAULT_TOPIC, DISPLAY, GLOSSARY, REVIEW_LENS, STYLE_GUIDE,
)
from .library import (
    AI_LABEL_TEXT, BANNED_WORDS, INSPIRATION_KINDS, SOURCE_TYPES, TAG_FACETS,
    ai_label_for, bind_evidence, bind_inspirations, bind_sources, build_catalog, build_references_md,
    build_source_map, declass_proposal, rights_verdict, source_key,
)
from .protocol import (
    RUBRIC, approx_tokens, make_message, new_id, now_iso, weighted_score,
)
from .importer import build_trace, evidence_from_cards, import_sources
from .store import HubStore

ROLE_SHORT = {"workbuddy": "WorkBuddy", "deepseek-harness": "DeepSeek Harness", "anythingllm": "AnythingLLM"}
ALL_PARTIES = ["director", "workbuddy", "deepseek-harness", "anythingllm", "human"]
OUTLINE_RETRY_LIMIT = 1  # G2 选择「调整大纲后重跑」时最多重跑 S6 的次数


class RunTerminated(Exception):
    """人工门禁选择「终止」时抛出：状态机进入终态，不再推进后续阶段。"""

    def __init__(self, gate: str, stage: str):
        super().__init__(f"人工门禁 {gate} 选择终止（停在 {stage}）")
        self.gate = gate
        self.stage = stage


def cloud_view(cards: list[dict], declass: list[dict] | None = None) -> list[dict]:
    """给云端参与方的资料视图（默认最小信息）：

    - 公开卡（green/amber）：给摘要与短引（amber 的脱敏由卡片字段控制）；
    - red 卡：默认只给一个不带编号、不带类型的占位符（不泄露键、标题、摘要、引文、存在序号）；
    - 若该 red 卡存在**已批准**的隐私降级记录（人工审批），只给白名单字段 brief，不给标题/摘要/引文。
    """
    approved = {r.get("source_id"): r for r in (declass or []) if r.get("status") == "approved"}
    out = []
    red_i = 0
    for c in cards:
        if c.get("privacy") == "red":
            rec = approved.get(c.get("id"))
            if rec:
                out.append({"privacy": "red", "declassified": True, "declass_id": rec.get("id"),
                            "brief": rec.get("brief") or {}})
            else:
                red_i += 1
                out.append({"privacy": "red", "redacted": True, "label": f"保密来源 #{red_i}"})
        else:
            out.append({"id": c["id"], "source_type": c.get("source_type"), "key": source_key(c),
                        "privacy": c.get("privacy", "green"), "summary": c.get("summary"), "quote": c.get("quote"),
                        "title": c.get("title"), "rights": c.get("rights"), "credibility": c.get("credibility"),
                        "tags": c.get("tags") or {}})
    return out


def cloud_source_map(smap: dict, sources: list[dict]) -> dict:
    """给云端/看板视图的素材地图：剔除 red 来源的标题与 id（只保留数量统计）。"""
    red_ids = {s["id"] for s in sources if s.get("privacy") == "red"}
    out = dict(smap)
    out["timeline"] = [t for t in smap.get("timeline") or [] if t.get("id") not in red_ids]
    out["red_count"] = len(red_ids)
    return out


def evidence_for_section(index: int, evidence: list[dict], privacy: str = "green") -> list[dict]:
    """同一隐私域内挑证据：red 节只用 red 证据，公开节只用 green 证据。真实运行时这里应换成检索/相关性选择。"""
    pool = [e for e in evidence if (e.get("privacy", "green") == "red") == (privacy == "red")]
    if not pool:
        return []
    if len(pool) <= 3:
        return list(pool)
    n = len(pool)
    out: list[dict] = []
    for e in (pool[(index * 2) % n], pool[(index * 2 + 1) % n], pool[(index * 2 + 4) % n]):
        if e not in out:
            out.append(e)
    return out


class Director:
    REVIEWERS = ("deepseek-harness", "anythingllm", "workbuddy")

    def __init__(self, store: HubStore, participants: dict, out_root: str | Path = "output",
                 interactive: bool = False, max_revise_rounds: int = 2, threshold: float = 80.0,
                 verbose: bool = True, decision_hook=None, label_channel: str = "default",
                 log_sink=None):
        self.store = store
        self.participants = participants
        self.out_root = Path(out_root)
        self.interactive = interactive
        self.max_revise_rounds = max_revise_rounds
        self.threshold = threshold
        self.verbose = verbose
        self.decision_hook = decision_hook  # 可选：callable(gate, options, default) -> chosen；供状态机测试注入裁决
        self.label_channel = label_channel
        self.log_sink = log_sink  # 可选：callable(text)，Web 应用用它收集实时日志
        self.title = ""
        self._engines: set[str] = set()

    # ------------------------------------------------------------------ 小工具
    def _log(self, text: str) -> None:
        if self.log_sink is not None:
            try:
                self.log_sink(text)
            except Exception:
                pass
        if self.verbose:
            print(f"[InkWeave] {text}", flush=True)

    def _note_engine(self, res: dict) -> None:
        self._engines.add(str(res.get("engine") or "unknown"))

    def _gate(self, project_id: str, gate: str, question: str, options: list[str], default: str,
              rationale: str = "") -> str:
        chosen = default
        if self.decision_hook is not None:
            picked = self.decision_hook(gate, list(options), default)
            chosen = picked if picked in options else default
        elif self.interactive:
            print(f"\n[人工门禁 {gate}] {question}")
            for i, opt in enumerate(options, 1):
                print(f"  {i}. {opt}")
            ans = input("请选择（直接回车 = 默认项）：").strip()
            if ans.isdigit() and 1 <= int(ans) <= len(options):
                chosen = options[int(ans) - 1]
        self.store.add_decision(project_id, gate, question, options, chosen, rationale, "human")
        self._log(f"人工门禁 {gate}：{chosen}")
        self.store.post_message(make_message(
            project_id, "human", "decision", f"人工门禁 {gate}：{chosen}", to=["director", "workbuddy"],
            thread_id="th_gates", payload={"gate": gate, "question": question, "options": options,
                                          "chosen": chosen, "rationale": rationale}, requires_human=True))
        if chosen == "终止":
            raise RunTerminated(gate, f"gate:{gate}")
        return chosen

    def _fanout(self, project_id: str, specs: list[dict]) -> list[dict]:
        """派活 → 并行调用 → 发布产物 → 回写黑板消息 → 记成本。返回与 specs 等长的结果列表。

        可选 spec 键：artifact（发布产物）、_post（发布前的结果后处理钩子）、payload_drop（不写入消息的 data 键）。
        """
        for sp in specs:
            task_id = new_id("t")
            sp["_task_id"] = task_id
            self.store.create_task(task_id, project_id, sp["phase"], sp["title"], sp["pid"])
            self.store.post_message(make_message(
                project_id, "director", "task.assigned", sp["title"], to=[sp["pid"]],
                thread_id=sp.get("thread"), task_id=task_id,
                payload={"action": sp["action"], "phase": sp["phase"], "assignee": sp["pid"],
                         "pack": sp.get("pack_note", "")},
                privacy=sp.get("privacy", "green")))

        def _do(sp: dict) -> dict:
            req = {"action": sp["action"], "task_id": sp["_task_id"],
                   "project": {"id": project_id, "title": self.title}, "context": sp["context"]}
            res = self.participants[sp["pid"]].invoke(req)
            hook = sp.get("_post")
            if hook:
                res = hook(res)
            return res

        if len(specs) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(specs))) as pool:
                results = list(pool.map(_do, specs))
        else:
            results = [_do(sp) for sp in specs]

        out: list[dict] = []
        for sp, res in zip(specs, results):
            task_id = sp["_task_id"]
            self._note_engine(res)
            ref = None
            art = sp.get("artifact")
            if art and res.get("content"):
                pub = self.store.publish_artifact(
                    project_id, art["kind"], art["name"], res["content"], sp.get("artifact_author") or sp["pid"],
                    model=self.participants[sp["pid"]].model_label if not sp.get("artifact_author") else "director-assembled",
                    task_id=task_id,
                    summary=res.get("summary", ""),
                    provenance={"engine": res.get("engine"), "action": sp["action"], "task_id": task_id,
                                "artifact_author": sp.get("artifact_author")},
                    privacy=sp.get("privacy", "green"))
                ref = pub["ref"]
                res["_ref"] = ref
            self.store.update_task(task_id, "done", ref)
            cost = {"tokens_in": int(res.get("tokens_in") or 0), "tokens_out": int(res.get("tokens_out") or 0),
                    "usd": res.get("usd"), "estimated": bool(res.get("estimated", True)), "engine": res.get("engine")}
            if res.get("fallback_reason"):
                cost["fallback_reason"] = res["fallback_reason"]
            self.store.add_cost(project_id, sp["pid"], sp["action"], cost["tokens_in"], cost["tokens_out"],
                                cost["usd"], cost["estimated"])
            payload = dict(sp.get("payload") or {})
            if isinstance(res.get("data"), dict):
                drop = set(sp.get("payload_drop") or ())
                for k, v in res["data"].items():
                    if k not in drop:
                        payload[k] = v
            payload["engine"] = res.get("engine")
            payload["phase"] = sp["phase"]
            msg = self.store.post_message(make_message(
                project_id, sp["pid"], sp.get("result_kind", "proposal"),
                res.get("summary") or f"{sp['action']} 完成",
                to=sp.get("result_to", ["director"]), thread_id=sp.get("thread"), task_id=task_id,
                payload=payload, artifact_refs=[ref] if ref else [], evidence=res.get("evidence") or [],
                confidence=res.get("confidence"), cost=cost, privacy=sp.get("privacy", "green")))
            out.append({"spec": sp, "task_id": task_id, "res": res, "ref": ref, "seq": msg["seq"]})
        return out

    # ------------------------------------------------------------------ 主流程
    def run(self, topic: str | None = None, project_id: str | None = None,
            import_rows: list[dict] | None = None) -> dict:
        topic = topic or DEFAULT_TOPIC
        t0 = time.time()
        log = self._log
        mode_txt = " / ".join(f"{ROLE_SHORT[k]}={self.participants[k].mode}" for k in ROLE_SHORT)
        log(f"项目启动：「{topic}」｜参与方模式：{mode_txt}")

        # =============================================================== S0 intake
        wb = self.participants["workbuddy"]
        t_brief = new_id("t")
        brief_res = wb.invoke({"action": "brief", "task_id": t_brief, "project": {}, "context": {"topic": topic}})
        self._note_engine(brief_res)
        brief = brief_res.get("data") or {}
        self.title = brief.get("title") or topic
        project_id = project_id or self.store.create_project(self.title, brief)
        self.store.add_cost(project_id, "workbuddy", "brief", brief_res.get("tokens_in", 0),
                            brief_res.get("tokens_out", 0), brief_res.get("usd"), brief_res.get("estimated", True))
        brief_cost = {"tokens_in": brief_res.get("tokens_in", 0), "tokens_out": brief_res.get("tokens_out", 0),
                      "estimated": True, "engine": brief_res.get("engine")}
        brief_art = self.store.publish_artifact(project_id, "brief", "brief", brief_res["content"], "workbuddy",
                                                model=wb.model_label, task_id=t_brief,
                                                summary="写作 Brief v1：读者 / 目的 / 语气 / 篇幅 / 隐私分级",
                                                provenance={"engine": brief_res.get("engine"), "topic": topic})
        self.store.post_message(make_message(
            project_id, "workbuddy", "artifact.published", brief_res.get("summary") or "Brief 已生成",
            to=["director", "human"], thread_id="th_brief", task_id=t_brief,
            payload={"brief": brief, "engine": brief_res.get("engine")},
            artifact_refs=[brief_art["ref"]], confidence=brief_res.get("confidence"), cost=brief_cost))
        log(f"[1/13 S0 intake] Brief v1：{brief.get('audience', '')}，目标约 {brief.get('length_target', '')} 字；敏感章节 {brief.get('sensitive_sections') or '无'}")
        g1 = self._gate(project_id, "G1", "确认 Brief 并开始采集资料？", ["通过", "在 WorkBuddy 中修改 Brief 后重跑", "终止"],
                        "通过", "演示模式自动通过；真实使用时由 WorkBuddy 以决策卡形式请主编确认")
        if g1 != "通过":
            raise NotImplementedError(f"门禁 G1 选择「{g1}」：原型未实现该回退分支（仅验证 通过 / 终止），真实实现见设计文档 §5.6 状态转移表")

        # =============================================================== S1 collect（三路并行）
        log("[2/13 S1 collect] 三路并行采集：WorkBuddy（网络/报纸/杂志/论坛）· DeepSeek Harness（小说/影视/专业书）· AnythingLLM（地方志/内部资料，本地）")
        source_plan = {
            "workbuddy": {"types": ["web", "newspaper", "magazine", "forum"],
                          "connectors": ["官方公开页 / RSS / 检索（遵守 robots 与限速）", "机构订阅库人工导出（题录 + 短引 + 定位）"],
                          "discipline": "只存摘录（≤300 字）与定位；来源不明按 forbidden；论坛用户名脱敏"},
            "deepseek-harness": {"types": ["novel", "film_tv", "professional_book"],
                                 "connectors": ["公版全文（拆书笔记）", "拉片笔记", "在版书摘录卡（短引 + 定位）"],
                                 "discipline": "在版作品只做摘录卡，不存全文、不上传整本；影视只记拉片笔记"},
            "anythingllm": {"types": ["local_gazetteer", "internal"],
                            "connectors": ["本地工作区（AnythingLLM workspace，red）", "内部文件 / 扫描件"],
                            "discipline": "不出本机；脱敏；引用需授权；默认 privacy=red"},
        }
        collect_meta = {
            "workbuddy": ("采集：公开来源（网络/报纸/杂志/论坛），登记采集卡与证据线索",
                          "上下文包：Brief + 公开来源计划（遵守 robots 与限速）"),
            "deepseek-harness": ("采集：结构参考（小说/影视/专业书），只登记拆书/拉片笔记与短引",
                                 "上下文包：Brief + 结构参考来源计划（在版作品只做摘录卡）"),
            "anythingllm": ("采集：本地资料（地方志/内部资料），在工作区内检索并登记（red，不出本机）",
                            "上下文包：Brief + 本地来源计划（本地执行）"),
        }
        collect_specs = [{
            "pid": pid, "action": "collect", "phase": "collect", "thread": "th_library",
            "title": collect_meta[pid][0], "pack_note": collect_meta[pid][1],
            "context": {"topic": topic, "brief": brief, "source_plan": source_plan[pid]},
            "payload_drop": ("sources",),
            "privacy": "red" if pid == "anythingllm" else "green",
        } for pid in ("workbuddy", "deepseek-harness", "anythingllm")]
        collect_out = self._fanout(project_id, collect_specs)

        raw_evidence: list[dict] = []
        for r in collect_out:
            pid = r["spec"]["pid"]
            cards = (r["res"].get("data") or {}).get("sources") or []
            before_ids = {c["id"] for c in self.store.list_sources(project_id, include_forbidden=True)}
            new_cards = []
            for card in cards:
                c = dict(card)
                c.setdefault("origin", pid)
                saved = self.store.add_source(project_id, c, task_id=r["task_id"])
                if saved["id"] not in before_ids:
                    new_cards.append(saved)
                    before_ids.add(saved["id"])
            types = "、".join(dict.fromkeys(SOURCE_TYPES.get(c.get("source_type"), c.get("source_type")) for c in new_cards)) or "无"
            fbd = [c["id"] for c in new_cards if c.get("rights") == "forbidden"]
            priv = "red" if pid == "anythingllm" else "green"
            self.store.post_message(make_message(
                project_id, pid, "source.registered",
                f"采集卡入库：{len(new_cards)} 张（{types}）；证据线索 {len(r['res'].get('evidence') or [])} 条"
                + (f"；禁用来源 {','.join(fbd)} 已标" if fbd else ""),
                to=["director", "human"] if pid == "anythingllm" else ["director"],
                thread_id="th_library", task_id=r["task_id"],
                payload={"source_ids": [c["id"] for c in new_cards],
                         "types": sorted({c.get("source_type") for c in new_cards}), "forbidden": fbd,
                         "privacy": priv},
                privacy=priv))
            raw_evidence.extend(r["res"].get("evidence") or [])

        # -------------------------------------------------- 人工导入（MVP-A）：CSV/JSON/Markdown → 采集卡 + 消息留痕
        import_summary = None
        imported_cards: list[dict] = []
        if import_rows:
            imp = import_sources(self.store, project_id, import_rows)
            imported_cards = [c for c in (self.store.get_source(project_id, sid) for sid in imp["added"]) if c]
            import_summary = {k: imp[k] for k in ("added", "duplicates", "invalid", "warnings", "red", "message_seq")}
            log(f"人工导入：入库 {len(imp['added'])} 张采集卡"
                + (f"（{', '.join(imp['added'])}）" if imp["added"] else "")
                + f"；重复 {len(imp['duplicates'])} 张；无效 {len(imp['invalid'])} 行"
                + (f"；其中 red {imp['red']} 张（不出本机）" if imp["red"] else ""))
            for bad in imp["invalid"]:
                log(f"  导入无效行 #{bad['row']}《{bad['title']}》：{'；'.join(bad['errors'])}")

        sources = self.store.list_sources(project_id, include_forbidden=True)
        all_evidence, dropped_evidence = bind_sources(bind_evidence(raw_evidence), sources)
        if imported_cards:
            imp_ev, imp_skip = evidence_from_cards(imported_cards, [e.get("id") for e in all_evidence])
            all_evidence = all_evidence + imp_ev
            dropped_evidence = dropped_evidence + imp_skip
            log(f"人工导入派证据：{len(imp_ev)} 条证据卡（{', '.join(e['id'] for e in imp_ev) or '无'}）；"
                f"不可作证据 {len(imp_skip)} 张")
        n_green_ev = sum(1 for e in all_evidence if e.get("privacy") != "red")
        ev_art = self.store.publish_artifact(
            project_id, "research", "evidence", all_evidence, "director",
            privacy="red" if n_green_ev < len(all_evidence) else "green",
            summary=f"证据表：{len(all_evidence)} 条（{n_green_ev} 条公开 + {len(all_evidence) - n_green_ev} 条保密）；"
                    f"已绑定来源卡与 GB/T 7714 引用；剔除不可引用线索 {len(dropped_evidence)} 条")
        self.store.post_message(make_message(
            project_id, "director", "artifact.published",
            f"证据表入库：{len(all_evidence)} 条证据（已绑定来源卡）；剔除 {len(dropped_evidence)} 条",
            to=["workbuddy", "deepseek-harness", "anythingllm"], thread_id="th_library",
            artifact_refs=[ev_art["ref"]],
            payload={"evidence_count": len(all_evidence), "dropped": dropped_evidence}))
        log(f"采集入库：{len(sources)} 张采集卡；证据 {len(all_evidence)} 条（公开 {n_green_ev} / 保密 {len(all_evidence) - n_green_ev}）；剔除 {len(dropped_evidence)} 条不可引用线索")

        # =============================================================== S2 ideate
        log("[3/13 S2 ideate] DeepSeek Harness 灵感策划：基于公开采集卡提出结构/母题/场景/语体/反套路等写法选项")
        ideate_spec = {
            "pid": "deepseek-harness", "action": "ideate", "phase": "ideate", "thread": "th_library",
            "title": "灵感策划：提出灵感卡（结构/母题/场景/语体/反套路/设问/人物），每张绑定来源与使用边界",
            "pack_note": "上下文包：Brief + 公开采集卡摘要（red 卡只给类型与数量）+ 文风规范",
            "context": {"topic": topic, "brief": brief, "sources": cloud_view(sources), "style": STYLE_GUIDE},
            "payload_drop": ("inspirations",),
        }
        ideate_out = self._fanout(project_id, [ideate_spec])[0]
        raw_cards = bind_inspirations((ideate_out["res"].get("data") or {}).get("inspirations") or [], sources)
        added_insp = []
        for card in raw_cards:
            saved = self.store.add_inspiration(project_id, {**card, "origin": "deepseek-harness"},
                                               task_id=ideate_out["task_id"])
            added_insp.append(saved)
        inspirations = self.store.list_inspirations(project_id)
        kind_counts = Counter(i["kind"] for i in inspirations)
        kinds_txt = "、".join(f"{INSPIRATION_KINDS.get(k, k)} {n}" for k, n in kind_counts.items())
        self.store.post_message(make_message(
            project_id, "deepseek-harness", "insight.proposed",
            f"灵感卡入库：{len(added_insp)} 张（{kinds_txt}），均绑定来源卡与 caution",
            to=["director", "human"], thread_id="th_library", task_id=ideate_out["task_id"],
            payload={"inspiration_ids": [i["id"] for i in added_insp], "kinds": dict(kind_counts)}))
        log(f"灵感卡：{len(inspirations)} 张（{kinds_txt}）")

        # =============================================================== S3 organize（确定性）
        log("[4/13 S3 organize] 导演确定性整理：去重 / 时间线 / 覆盖矩阵 / 缺口 → 素材地图")
        source_map = build_source_map(sources)
        map_art = self.store.publish_artifact(
            project_id, "library", "source_map", source_map, "director",
            privacy="red" if any(c.get("privacy") == "red" for c in sources) else "green",
            summary=f"素材地图：{source_map['total']} 张卡，外部类型覆盖 {source_map['type_coverage']}，"
                    f"可信度均值 {source_map['credibility_avg']}，缺口 {len(source_map['gaps'])} 项")
        self.store.post_message(make_message(
            project_id, "director", "artifact.published",
            f"素材地图：来源覆盖 {source_map['type_coverage']}，可信度均值 {source_map['credibility_avg']}，缺口 {len(source_map['gaps'])} 项",
            to=["workbuddy", "deepseek-harness", "anythingllm"], thread_id="th_library",
            artifact_refs=[map_art["ref"]],
            payload={"coverage": source_map["type_coverage"], "gaps": source_map["gaps"],
                     "duplicate_clusters": source_map["duplicate_clusters"]}))
        log(f"素材地图：{source_map['total']} 张卡 · 外部类型覆盖 {source_map['type_coverage']} · 一手/二手 {source_map['primary_or_secondary']} 张 · "
            f"重簇 {len(source_map['duplicate_clusters'])} · 缺口：{'；'.join(source_map['gaps']) or '无'}")

        # =============================================================== S4 classify
        log("[5/13 S4 classify] 分类：公开卡由 DeepSeek Harness 打标并给置信度，保密卡由本地模型打标；低置信项转本地盲复核")
        red_cards = [c for c in sources if c.get("privacy") == "red"]
        cloud_cards = [c for c in sources if c.get("privacy") != "red"]
        cls_specs = [
            {"pid": "deepseek-harness", "action": "classify", "phase": "classify", "thread": "th_library",
             "title": f"分类：为 {len(cloud_cards)} 张公开采集卡打受控标签与置信度",
             "pack_note": "上下文包：仅公开采集卡摘要（red 卡不入云端上下文）+ 六维受控维度",
             "context": {"sources": cloud_view(cloud_cards), "facets": list(TAG_FACETS)}},
            {"pid": "anythingllm", "action": "classify", "phase": "classify", "thread": "th_library",
             "title": f"分类：为 {len(red_cards)} 张保密采集卡打标（本地执行，正文不出本机）",
             "pack_note": "上下文包：保密采集卡（本地工作区）",
             "context": {"sources": red_cards, "facets": list(TAG_FACETS), "local": True}, "privacy": "red"},
        ]
        cls_out = self._fanout(project_id, cls_specs)
        assignments: list[dict] = []
        for r in cls_out:
            for a in ((r["res"].get("data") or {}).get("assignments") or []):
                a["classified_by"] = r["spec"]["pid"]
                assignments.append(a)
        by_sid = {s["id"]: s for s in sources}
        final_assign: list[dict] = []
        for a in assignments:
            sid = a["source_id"]
            card = by_sid.get(sid)
            if not card:
                continue
            tags = dict(a.get("tags") or {})
            if card.get("rights") == "forbidden":
                self.store.update_source(project_id, sid, tags=tags, status="rejected")
                final_assign.append({"source_id": sid, "tags": tags, "confidence": a.get("confidence"),
                                     "classified_by": a["classified_by"], "state": "rejected"})
                continue
            self.store.update_source(project_id, sid, tags=tags, status="classified")
            final_assign.append({"source_id": sid, "tags": tags, "confidence": a.get("confidence"),
                                 "classified_by": a["classified_by"], "state": "accepted"})

        low_ids = [a["source_id"] for a in assignments
                   if a.get("classified_by") == "deepseek-harness" and 0.5 <= float(a.get("confidence") or 0) < 0.75]
        low = [{"source_id": by_sid[sid]["id"], "title": by_sid[sid]["title"],
                "source_type": by_sid[sid].get("source_type"), "summary": by_sid[sid].get("summary"),
                "tags": a.get("tags") or {}, "confidence": a.get("confidence")}
               for sid in low_ids for a in assignments if a["source_id"] == sid]
        recheck_rows: list[dict] = []
        human_queue: list[dict] = []
        if low:
            rc = self._fanout(project_id, [{
                "pid": "anythingllm", "action": "recheck", "phase": "classify", "thread": "th_library",
                "title": f"盲复核：{len(low)} 张低置信公开卡的标签与置信度（本地模型）",
                "pack_note": "上下文包：低置信卡摘要 + 初判标签（不含初判模型名）",
                "context": {"low": low}}])[0]
            for rr in ((rc["res"].get("data") or {}).get("rechecks") or []):
                sid = rr["source_id"]
                recheck_rows.append(rr)
                src = by_sid.get(sid, {})
                init = next((a for a in assignments if a["source_id"] == sid), {})
                row = next((x for x in final_assign if x["source_id"] == sid), None)
                if rr.get("agree"):
                    self.store.update_source(project_id, sid, tags=rr.get("tags") or {}, status="classified")
                    if row:
                        row.update({"tags": rr.get("tags"), "confidence": rr.get("confidence"),
                                    "state": "rechecked_ok", "rechecked_by": "anythingllm", "note": rr.get("note", "")})
                else:
                    self.store.update_source(project_id, sid, status="needs_human")
                    human_queue.append({"source_id": sid, "title": src.get("title", ""),
                                        "initial": init.get("tags") or {}, "initial_confidence": init.get("confidence"),
                                        "local": rr.get("tags") or {}, "local_confidence": rr.get("confidence"),
                                        "note": rr.get("note", "")})
                    if row:
                        row.update({"state": "needs_human", "rechecked_by": "anythingllm", "note": rr.get("note", "")})
        all_after_cls = self.store.list_sources(project_id, include_forbidden=True)
        active = [s for s in all_after_cls if s.get("rights") != "forbidden"]
        tagged = [s for s in active if (s.get("tags") or {}).get("primary")]
        high = [s for s in active if float((s.get("tags") or {}).get("confidence") or 0) >= 0.75]
        metrics = {
            "total": len(all_after_cls), "active": len(active),
            "primary_tag_coverage": round(len(tagged) / len(active), 3) if active else 0.0,
            "high_confidence": len(high),
            "high_confidence_share": round(len(high) / len(active), 3) if active else 0.0,
            "low_confidence_rechecked": len(recheck_rows),
            "recheck_agreed": sum(1 for r in recheck_rows if r.get("agree")),
            "human_queue": len(human_queue),
        }
        classification = {"assignments": final_assign, "rechecks": recheck_rows,
                          "human_queue": human_queue, "metrics": metrics}
        cls_art = self.store.publish_artifact(
            project_id, "library", "classification", classification, "director",
            privacy="red" if red_cards else "green",
            summary=f"分类结果：主标签覆盖 {metrics['primary_tag_coverage'] * 100:.0f}%，"
                    f"置信度≥0.75 占 {metrics['high_confidence_share'] * 100:.0f}%，人工抽检队列 {len(human_queue)} 张")
        self.store.post_message(make_message(
            project_id, "director", "artifact.published",
            f"分类完成：主标签覆盖 {metrics['primary_tag_coverage'] * 100:.0f}%，高置信占 {metrics['high_confidence_share'] * 100:.0f}%，"
            f"盲复核 {len(recheck_rows)} 张、分歧 {len(human_queue)} 张转人工抽检",
            to=["workbuddy", "deepseek-harness", "anythingllm"], thread_id="th_library",
            artifact_refs=[cls_art["ref"]],
            payload={"metrics": metrics, "human_queue": [q["source_id"] for q in human_queue]}))
        log(f"分类：{metrics['total']} 张卡（有效 {metrics['active']}）· 主标签覆盖 {metrics['primary_tag_coverage'] * 100:.0f}% · "
            f"置信度≥0.75 占 {metrics['high_confidence_share'] * 100:.0f}% · 本地盲复核 {len(recheck_rows)} 张 · 人工抽检 {len(human_queue)} 张")

        # =============================================================== S5 normalize
        log("[6/13 S5 normalize] 规范：AnythingLLM（本地）生成 GB/T 7714 引用串、权利裁定，登记冲突与缺项")
        norm_spec = {
            "pid": "anythingllm", "action": "normalize", "phase": "normalize", "thread": "th_library",
            "title": "规范：为全部采集卡生成 GB/T 7714 引用串与权利裁定，登记冲突与缺项（本地执行）",
            "pack_note": "上下文包：全部采集卡（本地）+ 规范集（引用格式 / 权利表 / 可信度规则）",
            "context": {"sources": self.store.list_sources(project_id, include_forbidden=True)}, "privacy": "red",
        }
        norm_out = self._fanout(project_id, [norm_spec])[0]
        nd = norm_out["res"].get("data") or {}
        n_issue = 0
        for u in nd.get("updates") or []:
            src = self.store.get_source(project_id, u["source_id"])
            if not src:
                continue
            verdict = u.get("rights_verdict") or rights_verdict(src.get("rights"))
            if src.get("rights") == "forbidden":
                status = "rejected"
            elif src.get("status") == "needs_human":
                status = "needs_human"
            else:
                status = "normalized"
            self.store.update_source(project_id, u["source_id"], citation=u.get("citation"),
                                     rights_verdict=verdict, status=status)
            if u.get("issues"):
                n_issue += 1
        sources = self.store.list_sources(project_id, include_forbidden=True)
        conflicts = nd.get("conflicts") or []
        catalog = build_catalog(sources, all_evidence, conflicts, metrics)
        catalog_art = self.store.publish_artifact(
            project_id, "library", "catalog", catalog, "director",
            privacy="red" if any(c.get("privacy") == "red" for c in sources) else "green",
            summary=f"规范包：{len(catalog['references'])} 条 GB/T 7714 引用串、权利裁定、冲突 {len(conflicts)} 项、"
                    f"禁用 {len(catalog['forbidden'])} 张、仅灵感 {len(catalog['inspiration_only'])} 张")
        self.store.post_message(make_message(
            project_id, "anythingllm", "norm.flagged",
            f"规范完成：{len(catalog['references'])} 张卡引用与权利裁定，{n_issue} 张有缺项/风险提示，冲突 {len(conflicts)} 项待核",
            to=["director", "human"], thread_id="th_library", task_id=norm_out["task_id"],
            artifact_refs=[catalog_art["ref"]],
            payload={"conflicts": [c["id"] for c in conflicts], "forbidden": catalog["forbidden"],
                     "inspiration_only": catalog["inspiration_only"], "rights": catalog["rights_summary"],
                     "issues": n_issue}, privacy="green"))
        log(f"规范：引用与权利裁定完成，{n_issue} 张卡有提示；冲突 {len(conflicts)} 项（{', '.join(c['id'] for c in conflicts) or '无'}）；"
            f"禁用 {len(catalog['forbidden'])} 张、仅灵感 {len(catalog['inspiration_only'])} 张")

        # -------------------------------------------------- 隐私降级评估（red → 云端，必须人工审批；原型只做提案与风险扫描）
        red_all = [c for c in sources if c.get("privacy") == "red"]
        declass_props = [declass_proposal(c) for c in red_all]
        self.store.save_declass(project_id, declass_props)  # 落 declass 表（幂等；不覆盖已有人工审批状态）
        # 审批必须由人工作出；演示不自动批准任何 red 卡，只读取此前已由人批准的记录
        declass_approved = self.store.list_declass(project_id, status="approved")
        declass_art = self.store.publish_artifact(
            project_id, "library", "declass", {"proposals": declass_props, "approved": declass_approved},
            "director", privacy="red",
            summary=f"隐私降级评估：{len(declass_props)} 张 red 卡，0 张自动放行，{len(declass_props)} 张待人工审批")
        self.store.post_message(make_message(
            project_id, "director", "artifact.published",
            f"隐私降级评估：{len(declass_props)} 张 red 卡均需人工审批后才能以最小字段出域；本次无已批准降级",
            to=["human"], thread_id="th_library", artifact_refs=[declass_art["ref"]],
            payload={"pending_count": len(declass_props),
                     "auto_eligible_count": sum(1 for p in declass_props if p["auto_eligible"]),
                     "note": "明细（含 red 卡号与扫描结果）在 declass 产物内，仅本地可读"},
            privacy="green"))
        log(f"隐私降级评估：{len(declass_props)} 张 red 卡 → 待人工审批 {len(declass_props)} 张"
            + (f"（其中扫描未命中 {sum(1 for p in declass_props if p['auto_eligible'])} 张，仍需人工审批）"
               if any(p["auto_eligible"] for p in declass_props) else "（均命中敏感实体，不可出域）"))

        # =============================================================== S6 outline（+ G2，唯一正式语义：资料板+灵感+大纲一次裁决→S7）
        outline_retries = 0
        g2_feedback: str | None = None
        while True:
            log("[7/13 S6 outline] DeepSeek Harness 起草 5 节大纲（依据 Brief + 资料板 + 证据 + 灵感卡）"
                + (f"｜G2 重跑第 {outline_retries} 次：{g2_feedback}" if g2_feedback else ""))
            cloud_evidence = [e for e in all_evidence if e.get("privacy") != "red"]
            insp_brief = [{"id": i["id"], "kind": i["kind"], "title": i["title"], "use_for": i["use_for"]}
                          for i in inspirations]
            watchouts = list(BANNED_WORDS)
            outline_spec = {
                "pid": "deepseek-harness", "action": "outline", "phase": "outline", "thread": "th_outline",
                "title": "起草 5 节大纲（每节：目标、要点、目标字数、隐私级别、采用灵感卡与证据）",
                "pack_note": f"上下文包：Brief + 公开证据 {len(cloud_evidence)} 条 + 灵感卡 {len(insp_brief)} 张 + 文风规范（red 证据不下发）",
                "context": {"brief": brief, "evidence": cloud_evidence, "style": STYLE_GUIDE,
                            "inspirations": insp_brief, "gaps": source_map.get("gaps") or [],
                            "source_coverage": source_map.get("type_coverage"),
                            "g2_feedback": g2_feedback},
                "artifact": {"kind": "outline", "name": "outline"}}
            outline_out = self._fanout(project_id, [outline_spec])[0]
            sections: list[dict] = list((outline_out["res"].get("data") or {}).get("sections") or [])
            if not sections:
                raise RuntimeError("大纲为空：请检查 DeepSeek Harness 的 outline 输出")
            sensitive = set(brief.get("sensitive_sections") or [])
            for idx, sec in enumerate(sections):
                sec.setdefault("privacy", "green")
                if sec["id"] in sensitive:
                    sec["privacy"] = "red"
                refs_i = [i["id"] for i in inspirations if sec["id"] in (i.get("use_for") or [])]
                if not refs_i:
                    refs_i = [i["id"] for i in inspirations if "outline" in (i.get("use_for") or [])][:1]
                sec["inspiration_refs"] = refs_i[:2]
                sec["evidence_refs"] = [e["id"] for e in evidence_for_section(idx, all_evidence, sec["privacy"])]
            sec_art = self.store.publish_artifact(
                project_id, "outline", "sections", sections, "director",
                summary=f"结构化大纲：{len(sections)} 节，执笔分配 " +
                        "，".join(f"{s['id']}→{'AnythingLLM(本地)' if s['privacy'] == 'red' else 'DeepSeek Harness'}" for s in sections))
            self.store.post_message(make_message(
                project_id, "director", "artifact.published",
                f"大纲入库：{len(sections)} 节；执笔分配 " +
                "，".join(f"{s['id']}→{'本地模型' if s['privacy'] == 'red' else 'DeepSeek Harness'}" for s in sections),
                to=["workbuddy", "human"], thread_id="th_outline", artifact_refs=[sec_art["ref"]]))
            log(f"大纲：{len(sections)} 节，共约 {sum(int(s.get('target_words') or 0) for s in sections)} 字；保密章节：" +
                (", ".join(s["id"] for s in sections if s["privacy"] == "red") or "无"))
            log(f"资料板：来源 {source_map['total']} 张（覆盖 {source_map['type_coverage']}）· 灵感卡 {len(inspirations)} 张 · "
                f"冲突 {len(conflicts)} 项 · 人工抽检队列 {len(human_queue)} 张")
            g2_choice = self._gate(
                project_id, "G2", "确认资料板（来源覆盖 / 权利 / 冲突）、灵感卡与大纲，开始并行起草？",
                ["通过", "调整大纲后重跑", "补采某类资料后重跑", "终止"], "通过",
                f"覆盖 {source_map['type_coverage']}；禁用来源 {len(source_map['forbidden'])} 张已剔除；"
                f"冲突 {len(conflicts)} 项待核；red 章节仅本地执笔")
            if g2_choice == "调整大纲后重跑":
                if outline_retries < OUTLINE_RETRY_LIMIT:
                    outline_retries += 1
                    g2_feedback = "人工要求调整大纲后重跑：请重新组织章节顺序与要点，保留原节数与字数约束"
                    log(f"G2 要求调整大纲：重跑 S6（第 {outline_retries} 次）")
                    continue
                raise NotImplementedError("门禁 G2 多次要求调整大纲：原型只允许重跑 S6 一次，超出请人工处理后重跑")
            if g2_choice == "补采某类资料后重跑":
                raise NotImplementedError("门禁 G2 选择「补采某类资料后重跑」：原型未实现 S1–S6 回退分支，真实实现见设计文档 §5.6 状态转移表")
            break

        # =============================================================== S7 draft
        writers: dict[str, str] = {}
        drafts: dict[str, str] = {}
        draft_refs: dict[str, str] = {}
        draft_specs: list[dict] = []
        for i, sec in enumerate(sections):
            sid = sec["id"]
            writer = "anythingllm" if sec.get("privacy") == "red" else "deepseek-harness"
            writers[sid] = writer
            evs = evidence_for_section(i, all_evidence, sec.get("privacy", "green"))
            neighbors = {"prev": sections[i - 1]["title"] if i > 0 else None,
                         "next": sections[i + 1]["title"] if i + 1 < len(sections) else None}
            draft_specs.append({
                "pid": writer, "action": "draft", "phase": "draft", "thread": f"th_draft_{sid}",
                "title": f"撰写 {sid}「{sec['title']}」初稿（{'保密 → 仅本地模型' if sec['privacy'] == 'red' else '主笔 → DeepSeek Harness'}）",
                "pack_note": f"上下文包：Brief + 文风规范 + 术语表 + 本节要点 + {len(evs)} 条证据 + 灵感卡 "
                             f"{'/'.join(sec.get('inspiration_refs') or []) or '—'} + 相邻节标题（不含全文历史）",
                "context": {"brief": brief, "section": sec, "evidence": evs, "style": STYLE_GUIDE,
                            "glossary": GLOSSARY, "neighbors": neighbors, "via": writer,
                            "inspirations": [x for x in inspiration_brief_all(inspirations) if x["id"] in (sec.get("inspiration_refs") or [])],
                            "watchouts": watchouts},
                "artifact": {"kind": "draft", "name": sid}, "privacy": sec.get("privacy", "green")})
        log(f"[8/13 S7 draft] 并行起草 {len(sections)} 节：" +
            "，".join(f"{s['id']}→{'AnythingLLM(本地)' if s['privacy'] == 'red' else 'DeepSeek Harness'}" for s in sections))
        for r in self._fanout(project_id, draft_specs):
            sid = r["spec"]["context"]["section"]["id"]
            drafts[sid] = r["res"]["content"]
            draft_refs[sid] = r["ref"]

        # =============================================================== S8 review ⇄ S9 revise
        rounds: list[dict] = []
        unresolved: list[str] = []
        first_round_issues: list[dict] = []
        reviewers_log: set[str] = set()
        round_no = 1
        while True:
            log(f"[9/13 S8 review] 第 {round_no} 轮评审团：3 个参与方 × 独立视角，同一把 rubric（保密章节仅本地评审）")
            # 隐私路由：red 章节只允许本地评审者（AnythingLLM）看到；云端评审者拿到的上下文包中不包含 red 章节正文
            cloud_sections = [s for s in sections if s.get("privacy") != "red"]
            review_specs: list[dict] = []
            for rid in self.REVIEWERS:
                if rid == "anythingllm":
                    r_sections, r_drafts = sections, dict(drafts)
                    scope = "全部章节（本地审阅，含保密章节）"
                else:
                    if not cloud_sections:
                        continue
                    r_sections = cloud_sections
                    r_drafts = {s["id"]: drafts[s["id"]] for s in cloud_sections}
                    scope = "公开章节（保密章节正文不下发云端）"
                review_specs.append({
                    "pid": rid, "action": "review", "phase": f"review_r{round_no}", "thread": f"th_review_r{round_no}",
                    "title": f"第 {round_no} 轮评审（视角：{REVIEW_LENS[rid]}｜范围：{scope}）",
                    "pack_note": f"上下文包：{scope} + Brief + rubric + 文风规范 + 反套路清单（作者匿名）",
                    "context": {"round": round_no, "sections": r_sections, "drafts": r_drafts, "brief": brief,
                                "style": STYLE_GUIDE, "glossary": GLOSSARY, "lens": REVIEW_LENS[rid],
                                "watchouts": watchouts},
                    "result_kind": "critique",
                })
            rev_out = self._fanout(project_id, review_specs)
            all_issues: list[dict] = []
            sec_vals: dict[str, list[float]] = {s["id"]: [] for s in sections}
            reviewer_rows: list[dict] = []
            for r in rev_out:
                rid = r["spec"]["pid"]
                reviewers_log.add(rid)
                data = r["res"].get("data") or {}
                scores = data.get("scores") or {}
                issues = data.get("issues") or []
                per_sec = []
                for sid in sec_vals:
                    if isinstance(scores.get(sid), dict):
                        sc = weighted_score(scores[sid])
                        sec_vals[sid].append(sc)
                        per_sec.append(sc)
                comp = sum(per_sec) / len(per_sec) if per_sec else 0.0
                has_major = any(i.get("severity") in ("major", "blocking") for i in issues)
                verdict = "通过" if (comp >= self.threshold and not has_major) else "建议修订"
                self.store.add_review(project_id, round_no, f"drafts_round_{round_no}", rid, scores,
                                      round(comp, 2), verdict, issues, data.get("overall_comment", ""))
                all_issues.extend(issues)
                reviewer_rows.append({"reviewer": rid, "composite": round(comp, 2), "verdict": verdict,
                                      "issues": len(issues)})
            if round_no == 1:
                first_round_issues = list(all_issues)
            section_comp = {sid: round(sum(v) / len(v), 2) for sid, v in sec_vals.items() if v}
            overall = round(sum(section_comp.values()) / len(section_comp), 2) if section_comp else 0.0
            majors = {sid: 0 for sid in section_comp}
            for i in all_issues:
                if i.get("severity") in ("major", "blocking") and i.get("section_id") in majors:
                    majors[i["section_id"]] += 1
            panel = {"round": round_no, "section_composite": section_comp, "overall": overall,
                     "reviewers": reviewer_rows, "issues": all_issues}
            panel_art = self.store.publish_artifact(
                project_id, "review", f"panel_round{round_no}", panel, "director",
                summary=f"第 {round_no} 轮评审面板：综合 {overall} 分，问题 {len(all_issues)} 条")
            failing = [sid for sid in section_comp if section_comp[sid] < self.threshold or majors.get(sid, 0) > 0]
            rounds.append({"round": round_no, "overall": overall, "section_scores": section_comp,
                           "majors": majors, "failing": failing, "issues": len(all_issues),
                           "panel_ref": panel_art["ref"], "reviewers": reviewer_rows})
            log(f"第 {round_no} 轮结果：综合 {overall} 分（阈值 {self.threshold}）；需修订章节：{', '.join(failing) or '无'}")
            if not failing:
                break
            if round_no > self.max_revise_rounds:
                unresolved = failing
                log(f"已达最大修订轮次 {self.max_revise_rounds}，未达标章节标记 unresolved：{', '.join(failing)}")
                break
            major_n = sum(majors.values())
            log(f"[10/13 S9 revise] 修订轮：{', '.join(failing)}（{major_n} 条主要意见，执笔不变、只改被批评的章节）")
            revise_specs = []
            for sid in failing:
                idx, sec = next((j, s) for j, s in enumerate(sections) if s["id"] == sid)
                writer = writers[sid]
                sec_issues = [i for i in all_issues if i.get("section_id") == sid]
                evs = evidence_for_section(idx, all_evidence, sec.get("privacy", "green"))
                revise_specs.append({
                    "pid": writer, "action": "revise", "phase": f"revise_r{round_no}", "thread": f"th_draft_{sid}",
                    "title": f"修订 {sid}「{sec['title']}」（{len(sec_issues)} 条意见：{majors.get(sid, 0)} 条主要）",
                    "pack_note": "上下文包：本节当前稿 + 本节评审意见 + 证据 + 灵感卡 + 文风规范/术语表",
                    "context": {"brief": brief, "section": sec, "round": round_no + 1,
                                "previous_content": drafts[sid], "issues": sec_issues, "evidence": evs,
                                "style": STYLE_GUIDE, "glossary": GLOSSARY, "via": writer,
                                "inspirations": [x for x in inspiration_brief_all(inspirations) if x["id"] in (sec.get("inspiration_refs") or [])],
                                "watchouts": watchouts},
                    "artifact": {"kind": "draft", "name": sid}, "result_kind": "patch",
                    "privacy": sec.get("privacy", "green")})
            for r in self._fanout(project_id, revise_specs):
                sid = r["spec"]["context"]["section"]["id"]
                drafts[sid] = r["res"]["content"]
                draft_refs[sid] = r["ref"]
            round_no += 1

        # =============================================================== S10 copyedit + 参考文献 + compliance
        log("[11/13 S10 copyedit] DeepSeek Harness 统稿 · 导演装配参考文献与 AI 标识 · AnythingLLM 本地合规检查")

        label_cfg = ai_label_for(self.label_channel)
        red_secs = [s for s in sections if s.get("privacy") == "red"]
        cloud_secs = [s for s in sections if s.get("privacy") != "red"]
        cloud_drafts = {s["id"]: drafts[s["id"]] for s in cloud_secs}
        markers = {s["id"]: f"<!-- inkweave:confidential:{s['id']} -->" for s in red_secs}
        assemble_order = [{
            "id": s["id"],
            "kind": "confidential" if s.get("privacy") == "red" else "public",
            "title": ("保密章节（正文由本地模型执笔，不下发云端）" if s.get("privacy") == "red" else s["title"]),
            "marker": markers.get(s["id"]),
        } for s in sections]

        def _finalize_ce(res: dict) -> dict:
            """导演在本地装配终稿：只有公开章节经过云端统稿；保密章节按占位标记用本地正文替换，再附参考文献与 AI 标识。"""
            body = res.get("content") or ""
            missing = []
            for s in red_secs:
                marker = markers[s["id"]]
                if marker in body:
                    body = body.replace(marker, drafts[s["id"]].strip())
                else:
                    missing.append(s["id"])
            for sid in missing:  # 云端统稿丢了占位标记时的兜底：把保密章节插在“写在最后”之前
                block = drafts[sid].strip()
                idx = body.find("## 写在最后")
                body = (body[:idx] + "\n\n" + block + "\n\n" + body[idx:]) if idx != -1 else (body.rstrip() + "\n\n" + block)
            refs_md, entries = build_references_md(body, all_evidence)
            final = body.rstrip() + "\n\n" + refs_md + "\n\n---\n\n" + label_cfg["text"] + "\n"
            out = dict(res)
            out["content"] = final
            out["summary"] = (res.get("summary") or "统稿完成") + (
                f"；本地拼装保密章节 {', '.join(s['id'] for s in red_secs) or '无'}"
                + (f"（占位缺失兜底：{', '.join(missing)}）" if missing else "")
                + f"；附参考文献 {len(entries)} 条与 AI 生成标识（渠道模板：{label_cfg['channel_label']}）")
            out["data"] = {**(res.get("data") or {}), "references": entries,
                           "assembled_locally": [s["id"] for s in red_secs], "marker_missing": missing}
            return out

        ce_spec = {"pid": "deepseek-harness", "action": "copyedit", "phase": "copyedit", "thread": "th_copyedit",
                   "title": f"统稿：公开章节（{', '.join(s['id'] for s in cloud_secs) or '无'}）补导语与结尾、统一术语与过渡；"
                            f"保密章节（{', '.join(s['id'] for s in red_secs) or '无'}）仅留占位标记",
                   "result_kind": "artifact.published",
                   "pack_note": "上下文包：公开章节终稿 + Brief + 文风规范 + 术语表 + 灵感卡写法提示（保密章节正文不下发，只给占位标记与位置）",
                   "context": {"brief": brief, "sections": cloud_secs, "drafts": cloud_drafts, "order": assemble_order,
                               "style": STYLE_GUIDE, "glossary": GLOSSARY,
                               "inspirations": inspiration_brief_all(inspirations), "watchouts": watchouts},
                   "payload_drop": ("references",),
                   "artifact_author": "director",
                   "_post": _finalize_ce,
                   "privacy": "red" if red_secs else "green",
                   "artifact": {"kind": "final", "name": "article"}}
        ce = self._fanout(project_id, [ce_spec])[0]
        final_md: str = ce["res"]["content"]
        final_ref: str = ce["ref"]
        comp_spec = {"pid": "anythingllm", "action": "compliance", "phase": "copyedit", "thread": "th_copyedit",
                     "title": "发布前合规检查：术语 / 引用编号 / 权利 / 参考文献 / 反抄袭 / 禁用词 / AI 标识（本地）",
                     "result_kind": "vote",
                     "pack_note": "上下文包：终稿 + 证据表 + 采集卡权利状态 + 术语表 + 禁用词（本地执行，不上云）",
                     "context": {"glossary": GLOSSARY, "article": final_md, "evidence": all_evidence,
                                 "sources": self.store.list_sources(project_id, include_forbidden=True),
                                 "banned_words": watchouts},
                     "artifact": {"kind": "review", "name": "compliance"}}
        comp = self._fanout(project_id, [comp_spec])[0]
        comp_data = comp["res"].get("data") or {}
        comp_passed = bool(comp_data.get("passed"))
        # 引用追溯：正文 [E#] → 证据卡 → 采集卡（题录/定位/权利/引文哈希/隐私级）
        trace = build_trace(final_md, sections, all_evidence, sources)
        trace_art = self.store.publish_artifact(
            project_id, "delivery", "trace", trace, "director",
            privacy="red" if any(r.get("privacy") == "red" for r in trace["rows"]) else "green",
            summary=f"引用追溯：正文 {trace['cited_count']} 条引用 → 证据 → 采集卡；"
                    f"未解析 {len(trace['unresolved'])}；未被引用证据 {len(trace['uncited_evidence'])}；"
                    f"涉及来源 {len(trace['source_ids'])} 张")
        log(f"引用追溯：{trace['rows_count']} 条可解析引用（{trace['cited_count']} 个 E#），"
            f"未解析 {len(trace['unresolved'])}，未引用证据 {len(trace['uncited_evidence'])}")
        if not comp_passed:
            log("合规检查未通过：" + "；".join(c["rule"] for c in comp_data.get("checks") or [] if not c.get("passed")))
        self._gate(project_id, "G3", f"终稿与合规检查已就绪（合规{'通过' if comp_passed else '未通过'}），确认交付？",
                   ["通过并交付", "退回统稿修改", "终止"],
                   "通过并交付" if comp_passed else "退回统稿修改",
                   "演示模式自动通过；真实使用时 WorkBuddy 展示终稿、评分卡、合规结果、未决问题与 AI 标识文案")

        # =============================================================== S11 delivery
        log("[12/13 S11 deliver] WorkBuddy 装配交付包")
        dlv_spec = {"pid": "workbuddy", "action": "deliver", "phase": "delivery", "thread": "th_delivery",
                    "title": "交付：终稿 + 参考文献 + 阅读版页面 + 协作复盘报告 + 资料板/证据/成本清单",
                    "result_kind": "artifact.published",
                    "pack_note": "上下文包：Brief + 终稿摘要 + 资料板 + 合规结果 + 评审面板 + 成本台账",
                    "context": {"brief": brief, "article_excerpt": final_md[:400], "compliance": comp_data,
                                "source_map": cloud_source_map(source_map, sources), "n_sources": len(sources), "n_inspirations": len(inspirations),
                                "n_references": len((ce["res"].get("data") or {}).get("references") or [])},
                    "artifact": {"kind": "delivery", "name": "checklist"}}
        dlv = self._fanout(project_id, [dlv_spec])[0]

        # =============================================================== S12 retrospective（不阻塞交付）
        log("[13/13 S12 retrospective] 沉淀：来源清单 / 灵感卡 / 避坑清单 / 术语与风格增量 / 工作流包 → 组织资产")
        major_suggestions: list[str] = []
        for i in first_round_issues:
            if i.get("severity") in ("major", "blocking") and i.get("suggestion") not in major_suggestions:
                major_suggestions.append(i.get("suggestion"))
        retro = {"assets": [
            {"kind": "来源清单", "items": [f"{SOURCE_TYPES.get(k, k)} {v} 张" for k, v in source_map["by_type"].items()]
             + [f"覆盖 {source_map['type_coverage']}；缺口：{'、'.join(source_map['gaps']) or '无'}"]},
            {"kind": "灵感卡", "items": [f"{i['id']}［{INSPIRATION_KINDS.get(i['kind'], i['kind'])}］{i['title']}"
                                       for i in inspirations[:4]]
             + [f"共 {len(inspirations)} 张，全部带 derived_from 与 caution，可作同类选题起点"]},
            {"kind": "避坑清单", "items": major_suggestions[:3]},
            {"kind": "术语与风格增量", "items": [f"{g['term']} → {g['zh']}" for g in GLOSSARY]
             + [f"禁用词/套话 {len(watchouts)} 个（来自反套路灵感卡）"]},
            {"kind": "冲突与待核", "items": [f"{c['id']}（{c['resolution']}）：{c['title_a']} vs {c['title_b']}" for c in conflicts]
             + [f"人工抽检队列：{', '.join(q['source_id'] for q in human_queue) or '无'}"]},
            {"kind": "工作流包", "items": ["workflow.yaml 摘要：13 阶段（S0–S12）/ 3 道人工门禁（G1–G3）/ rubric 6 维 / "
                                        f"阈值 {self.threshold} / 最多修订 {self.max_revise_rounds} 轮 / 来源计划 8 类"]},
        ]}
        retro_art = self.store.publish_artifact(project_id, "retrospective", "assets", retro, "director",
                                                summary=f"沉淀 {len(retro['assets'])} 类可复用资产（来源清单/灵感卡/避坑/术语/冲突/工作流包）")

        # =============================================================== manifest + 落盘
        cost = self.store.cost_summary(project_id)
        final_words = len(re.sub(r"\s", "", final_md))
        manifest = {
            "project_id": project_id,
            "title": self.title,
            "topic": topic,
            "generated_at": now_iso(),
            "elapsed_sec": round(time.time() - t0, 2),
            "participants": {
                k: {"display": DISPLAY[k], "mode": p.mode, "model": p.model_label, "card": p.card}
                for k, p in self.participants.items()
            },
            "engines_used": sorted(self._engines),
            "stages": ["S0 intake", "S1 collect", "S2 ideate", "S3 organize", "S4 classify", "S5 normalize",
                       "S6 outline", "S7 draft", "S8 review", "S9 revise", "S10 copyedit", "S11 delivery",
                       "S12 retrospective"],
            "brief": brief,
            "style_guide": STYLE_GUIDE,
            "glossary": GLOSSARY,
            "rubric": RUBRIC,
            "threshold": self.threshold,
            "max_revise_rounds": self.max_revise_rounds,
            "outline_ref": sec_art["ref"],
            "evidence_ref": ev_art["ref"],
            "evidence": all_evidence,
            "dropped_evidence": dropped_evidence,
            "evidence_note": "mock 模式下证据来源为 mock:// 占位，仅用于验证协作链路；证据已绑定来源卡并回填 GB/T 7714 引用；"
                             "forbidden / inspiration-only 来源不派证据。真实模式由各参与方返回真实来源。",
            "sources": sources,
            "source_map": source_map,
            "classification": classification,
            "catalog": catalog,
            "conflicts": conflicts,
            "declass": {"proposals": declass_props, "approved": declass_approved, "ref": declass_art["ref"],
                        "stored": len(self.store.list_declass(project_id))},
            "import": import_summary,
            "trace": {"ref": trace_art["ref"], "rows_count": trace["rows_count"], "cited_count": trace["cited_count"],
                      "unresolved": trace["unresolved"], "uncited_evidence": trace["uncited_evidence"],
                      "sections_without_citation": trace["sections_without_citation"],
                      "source_ids": trace["source_ids"]},
            "inspirations": inspirations,
            "library_refs": {"source_map": map_art["ref"], "classification": cls_art["ref"], "catalog": catalog_art["ref"]},
            "sections": [{
                "id": s["id"], "title": s["title"], "writer": writers.get(s["id"]),
                "privacy": s.get("privacy", "green"), "target_words": s.get("target_words"),
                "inspiration_refs": s.get("inspiration_refs") or [],
                "evidence_refs": s.get("evidence_refs") or [],
                "final_ref": draft_refs.get(s["id"]),
                "words": len(re.sub(r"\s", "", drafts.get(s["id"], ""))),
                "score_by_round": [rd["section_scores"].get(s["id"]) for rd in rounds],
            } for s in sections],
            "rounds": rounds,
            "unresolved": unresolved,
            "final_ref": final_ref,
            "final_words": final_words,
            "final_preview": final_md[:200],
            "references": (ce["res"].get("data") or {}).get("references") or [],
            "compliance": comp_data,
            "ai_label": label_cfg["text"],
            "ai_label_config": {k: label_cfg[k] for k in ("channel", "channel_label", "status", "note")},
            "delivery": dlv["res"].get("data"),
            "retrospective": retro,
            "retrospective_ref": retro_art["ref"],
            "decisions": self.store.list_decisions(project_id),
            "cost": cost,
            "cost_note": "token 数为按字符粗估（约 0.75 token/字），仅用于预算量级参考；mock 模式无真实计费。",
            "files": {"final_md": "final.md", "article_html": "article.html",
                      "report_html": "run_report.html", "bus": "bus.jsonl", "manifest": "manifest.json"},
        }
        man_art = self.store.publish_artifact(project_id, "delivery", "manifest", manifest, "director",
                                              summary="交付清单：终稿、参考文献、资料板、灵感卡、证据、评审轨迹、成本与决策记录")
        self.store.post_message(make_message(
            project_id, "director", "handoff",
            f"交付完成：终稿约 {final_words} 字，资料 {len(sources)} 张、灵感 {len(inspirations)} 张，"
            f"评审 {len(rounds)} 轮，合规{'通过' if comp_passed else '未通过'}",
            to=["human", "workbuddy"], thread_id="th_delivery", artifact_refs=[man_art["ref"]],
            payload={"final_ref": final_ref, "files": manifest["files"],
                     "compliance_passed": comp_passed, "unresolved": unresolved}))
        manifest["manifest_ref"] = man_art["ref"]
        self.manifest = manifest
        log(f"完成：project={project_id}｜终稿 {final_words} 字｜输出目录 {self.out_root / project_id}")
        return manifest


def inspiration_brief_all(inspirations: list[dict]) -> list[dict]:
    """给上下文包用的灵感卡轻量视图（不含全文，仅写法提示）。"""
    return [{"id": i["id"], "kind": i["kind"], "title": i["title"], "statement": i["statement"],
             "use_for": i["use_for"], "caution": i["caution"]} for i in inspirations or []]
