"""InkWeave 本地 Web 工作台（v1.0，保留为 legacy：python3 -m inkweave legacy-app）

零第三方依赖：标准库 ThreadingHTTPServer + 单页前端（inkweave/web/index.html）。
职责：
  - 项目：新建写作项目（主题 + 模式 + 可选导入资料）→ 后台运行 13 阶段流水线 → 导出产物
  - 资料：采集卡 / 证据卡 / 灵感卡的查看、手工新增、CSV/JSON/Markdown 导入
  - 治理：合规检查、引文台账、隐私降级（仅人工批准/撤销）、审计日志
  - 交付：在线查看与编辑终稿（保存为新版本，不改写历史）、下载 final.md / article.html / run_report.html
  - 设置：模型模式（mock / auto / real）与三方参与方配置（保存在 <out>/inkweave.config.json）

安全边界（如实说明）：默认只监听 127.0.0.1；没有登录与多用户隔离，定位为本机单人写作工作台。
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import tempfile
import threading
import traceback
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .adapters import DEFAULT_TOPIC, build_participants
from .director import Director, RunTerminated, cloud_view
from .importer import import_sources, normalize_import_row, parse_import_file
from .protocol import new_id, now_iso
from .render import export_outputs
from .store import HubStore

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
CLOUD_DIR = ROOT / "cloud"
REPO_ROOT = ROOT.parent

# 云服务 publicConfig（仅公开值：endpoint / publishableKey / oauthRelayBaseUrl；不含任何密钥）
PUBLIC_CONFIG_FILE = REPO_ROOT / "inkweave.public.json"
ALLOWED_FILES = {"run_report.html", "article.html", "final.md", "manifest.json", "bus.jsonl"}
MODES = ("mock", "auto", "real")
LABEL_CHANNELS = ("default", "internal", "public_account")
PROVIDERS = ("deepseek", "anythingllm", "workbuddy")
PROJECT_KEYS_DROP = ("sources", "evidence", "_trace_rows", "catalog", "classification", "source_map",
                     "inspirations", "outline_ref", "evidence_ref", "retrospective_ref", "manifest_ref")
STAGE_TITLES = {
    "S0 intake": "需求澄清 Brief", "S1 collect": "三路并行采集", "S2 ideate": "灵感策划",
    "S3 organize": "整理成资料板", "S4 classify": "分类打标与复核", "S5 normalize": "规范与权利裁定",
    "S6 outline": "大纲与 G2 裁决", "S7 draft": "分节执笔（red 走本地）", "S8 review": "三审独立评审",
    "S9 revise": "定点修订与复评", "S10 copyedit": "统稿与合规检查", "S11 delivery": "G3 与交付",
    "S12 retrospective": "复盘与沉淀",
}


class AppError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ============================================================================
# 配置：<out>/inkweave.config.json（API Key 只留在本机，接口返回时脱敏）
# ============================================================================

def _default_config() -> dict:
    return {
        "mode": "mock",
        "label_channel": "default",
        "providers": {
            "deepseek": {"api_key": os.getenv("DEEPSEEK_API_KEY", ""),
                         "base_url": os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                         "model": os.getenv("DSH_MODEL", "deepseek-chat")},
            "anythingllm": {"base_url": os.getenv("ANYTHINGLLM_BASE_URL", "http://localhost:3001"),
                            "api_key": os.getenv("ANYTHINGLLM_API_KEY", ""),
                            "workspace": os.getenv("ANYTHINGLLM_WORKSPACE", "inkweave")},
            "workbuddy": {"webhook": os.getenv("WORKBUDDY_WEBHOOK_URL", "")},
        },
    }


def load_dotenv(path: Path | None = None) -> None:
    """读取仓库根目录 .env（若存在）：KEY=VALUE，不覆盖已存在的环境变量。"""
    p = path or (REPO_ROOT / ".env")
    if not p.exists():
        return
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


class ConfigStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.data = self._load()

    def _load(self) -> dict:
        cfg = _default_config()
        if self.path.exists():
            try:
                disk = json.loads(self.path.read_text(encoding="utf-8"))
                if disk.get("mode") in MODES:
                    cfg["mode"] = disk["mode"]
                if disk.get("label_channel") in LABEL_CHANNELS:
                    cfg["label_channel"] = disk["label_channel"]
                for name in PROVIDERS:
                    for k, v in (disk.get("providers") or {}).get(name, {}).items():
                        if isinstance(v, str):
                            cfg["providers"][name][k] = v
            except Exception:
                pass
        return cfg

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                os.chmod(self.path, 0o600)
            except Exception:
                pass

    def apply_env(self) -> None:
        """把配置写入环境变量，供 build_participants() 与适配器读取。"""
        p = self.data["providers"]
        env = {
            "DEEPSEEK_API_KEY": p["deepseek"].get("api_key", ""),
            "DEEPSEEK_BASE_URL": p["deepseek"].get("base_url", "") or "https://api.deepseek.com",
            "DSH_MODEL": p["deepseek"].get("model", "") or "deepseek-chat",
            "ANYTHINGLLM_BASE_URL": p["anythingllm"].get("base_url", "") or "http://localhost:3001",
            "ANYTHINGLLM_API_KEY": p["anythingllm"].get("api_key", ""),
            "ANYTHINGLLM_WORKSPACE": p["anythingllm"].get("workspace", "") or "inkweave",
            "WORKBUDDY_WEBHOOK_URL": p["workbuddy"].get("webhook", ""),
        }
        for k, v in env.items():
            if v:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)

    def masked(self) -> dict:
        p = self.data["providers"]

        def mask(secret: str) -> dict:
            return {"set": bool(secret), "hint": (f"尾号 {secret[-4:]}" if len(secret) >= 8 else ("已填写" if secret else ""))}

        return {
            "mode": self.data["mode"], "label_channel": self.data["label_channel"],
            "providers": {
                "deepseek": {"base_url": p["deepseek"].get("base_url", ""), "model": p["deepseek"].get("model", ""),
                             "api_key": mask(p["deepseek"].get("api_key", ""))},
                "anythingllm": {"base_url": p["anythingllm"].get("base_url", ""),
                                "workspace": p["anythingllm"].get("workspace", ""),
                                "api_key": mask(p["anythingllm"].get("api_key", ""))},
                "workbuddy": {"webhook": p["workbuddy"].get("webhook", ""),
                              "configured": bool(p["workbuddy"].get("webhook", ""))},
            },
        }

    def update(self, body: dict) -> dict:
        with self._lock:
            if "mode" in body:
                if body["mode"] not in MODES:
                    raise AppError(400, f"未知模式：{body['mode']}（可选 {' / '.join(MODES)}）")
                self.data["mode"] = body["mode"]
            if "label_channel" in body:
                if body["label_channel"] not in LABEL_CHANNELS:
                    raise AppError(400, f"未知渠道：{body['label_channel']}")
                self.data["label_channel"] = body["label_channel"]
            prov = body.get("providers") or {}
            for name in PROVIDERS:
                if name not in prov or not isinstance(prov[name], dict):
                    continue
                cur = self.data["providers"][name]
                for k, v in prov[name].items():
                    if k not in cur or not isinstance(v, str):
                        continue
                    if k == "api_key" and v.strip() in ("", "••••••••"):
                        continue  # 留空 = 保持原有 Key
                    cur[k] = v.strip()
            self.save()
            self.apply_env()
            return self.masked()


# ============================================================================
# 应用状态：项目 / 运行管理
# ============================================================================

class AppState:
    def __init__(self, out_root: str | Path = "output", config_path: str | Path | None = None):
        self.out_root = Path(out_root).resolve()
        self.out_root.mkdir(parents=True, exist_ok=True)
        if config_path is None:
            load_dotenv()  # 仓库根目录 .env 作为初始凭据（设置页保存的配置优先）
        self.store = HubStore(self.out_root / "inkweave.db")
        self.config = ConfigStore(Path(config_path) if config_path else self.out_root / "inkweave.config.json")
        self.config.apply_env()
        self.runs: dict[str, dict] = {}
        self.current_run_id: str | None = None
        self.cloud_config: dict | None = None
        self._lock = threading.RLock()
        cfp = PUBLIC_CONFIG_FILE if (config_path is None and PUBLIC_CONFIG_FILE.exists()) else None
        if cfp:
            try:
                pc = json.loads(cfp.read_text(encoding="utf-8"))
                if pc.get("endpoint") and pc.get("publishableKey"):
                    self.cloud_config = {"endpoint": pc["endpoint"], "publishableKey": pc["publishableKey"],
                                         "oauthRelayBaseUrl": pc.get("oauthRelayBaseUrl") or ""}
            except Exception:
                self.cloud_config = None

    # ------------------------------------------------------------------ 云端写作的演示底稿（mock 模式：无模型凭据时也能把流程跑通）
    _mock_baked: dict | None = None

    def mock_baked(self, topic: str) -> dict:
        """用本地 mock 导演在临时库跑一遍，产出可预览的 mock 稿件（不写入用户数据库）。"""
        import shutil
        with self._lock:
            if self._mock_baked is None:
                tmp = Path(tempfile.mkdtemp(prefix="iw_baked_"))
                try:
                    store = HubStore(tmp / "baked.db")
                    director = Director(store, build_participants("mock"), out_root=tmp, verbose=False)
                    m = director.run(topic=topic or DEFAULT_TOPIC)
                    baked = {"sections": [{"id": s["id"], "title": s["title"], "privacy": s.get("privacy"), "writer": s.get("writer")}
                                          for s in m.get("sections") or []],
                             "final_md": store.get_artifact(m["final_ref"])["content"],
                             "title": m.get("title"), "topic": m.get("topic"),
                             "compliance": m.get("compliance"), "brief": m.get("brief"),
                             "ai_label": m.get("ai_label_config"), "rounds": [(r.get("round"), r.get("overall")) for r in m.get("rounds") or []]}
                    store.close()
                    self._mock_baked = baked
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
            return self._mock_baked

    # ------------------------------------------------------------------ 项目视图
    def _manifest_path(self, pid: str) -> Path:
        return self.out_root / pid / "manifest.json"

    def load_manifest(self, pid: str) -> dict | None:
        p = self._manifest_path(pid)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def project_summary(self, proj: dict) -> dict:
        pid = proj["id"]
        m = self.load_manifest(pid)
        out = {"id": pid, "title": proj["title"], "created_at": proj.get("created_at"),
               "has_manifest": bool(m), "sources": len(self.store.list_sources(pid, include_forbidden=True)),
               "declass_pending": len(self.store.list_declass(pid, status="pending_human"))}
        if m:
            rounds = m.get("rounds") or []
            comp = m.get("compliance") or {}
            hard = [c for c in comp.get("checks") or [] if not c.get("advisory")]
            out.update({
                "topic": m.get("topic"), "final_words": m.get("final_words", 0),
                "score_first": rounds[0].get("overall") if rounds else None,
                "score_last": rounds[-1].get("overall") if rounds else None,
                "rounds": len(rounds), "compliance_passed": bool(comp.get("passed")),
                "hard_ok": sum(1 for c in hard if c.get("passed")), "hard_total": len(hard),
                "review_required": len(comp.get("review_required") or []),
                "engines": m.get("engines_used") or [], "generated_at": m.get("generated_at"),
                "tokens": ((m.get("cost") or {}).get("total") or {}).get("tokens_total", 0),
                "messages": (m.get("stats") or {}).get("messages"),
                "artifacts": (m.get("stats") or {}).get("artifacts"),
            })
        return out

    def _trim_manifest(self, m: dict) -> dict:
        out = {k: v for k, v in m.items() if k not in PROJECT_KEYS_DROP}
        # 分类只保留指标，避免把整份 assignments 传给前端
        out["classification"] = {"metrics": (m.get("classification") or {}).get("metrics") or {}}
        return out

    def project_detail(self, pid: str) -> dict:
        proj = self.store.get_project(pid)
        if not proj:
            raise AppError(404, f"找不到项目：{pid}")
        m = self.load_manifest(pid)
        sources = self.store.list_sources(pid, include_forbidden=True)
        latest_final = self.store.list_artifacts(pid, kind="final", latest_only=True)
        final_art = None
        if latest_final:
            final_art = self.store.get_artifact(latest_final[-1]["ref"])
        elif m and m.get("final_ref"):
            final_art = self.store.get_artifact(m["final_ref"])
        trace_rows: list[dict] = []
        if m and (m.get("trace") or {}).get("ref"):
            try:
                trace_rows = (json.loads(self.store.get_artifact(m["trace"]["ref"]).get("content") or "{}") or {}).get("rows") or []
            except Exception:
                trace_rows = []
        msgs = [{"seq": x["seq"], "ts": x["ts"], "from": x["from"], "to": x["to"], "kind": x["kind"],
                 "summary": x["summary"], "privacy": x["privacy"], "artifact_refs": x.get("artifact_refs") or [],
                 "task_id": x.get("task_id")} for x in self.store.messages(pid)]
        declass = self.store.list_declass(pid)
        approved = [d for d in declass if d.get("status") == "approved"]
        run = self.runs.get(self.current_run_id or "")
        active = self.run_view(run) if run and run["project_id"] == pid else None
        files = sorted(f.name for f in (self.out_root / pid).glob("*") if f.name in ALLOWED_FILES) if (self.out_root / pid).exists() else []
        return {
            "project": {"id": pid, "title": proj["title"], "created_at": proj.get("created_at")},
            "manifest": self._trim_manifest(m) if m else None,
            "sources": sources,
            "evidence": (m or {}).get("evidence") or [],
            "inspirations": self.store.list_inspirations(pid),
            "reviews": self.store.list_reviews(pid),
            "decisions": self.store.list_decisions(pid),
            "declass": declass,
            "declass_preview": cloud_view(sources, approved),
            "audit": self.store.list_audit(pid, limit=100),
            "tasks": self.store.list_tasks(pid),
            "messages": msgs,
            "artifacts": self.store.list_artifacts(pid, latest_only=True),
            "trace_rows": trace_rows,
            "final": ({"ref": final_art["ref"], "version": final_art["version"], "author": final_art["author"],
                       "updated_at": final_art.get("created_at"), "content": final_art["content"],
                       "words": len(re.sub(r"\s", "", final_art["content"])),
                       "edited": (m or {}).get("final_edited")} if final_art else None),
            "files": files,
            "run": active,
            "cost": self.store.cost_summary(pid),
        }

    # ------------------------------------------------------------------ 运行
    def run_view(self, run: dict, after: int = 0) -> dict:
        logs = run["logs"]
        return {"run_id": run["id"], "project_id": run["project_id"], "topic": run["topic"], "mode": run["mode"],
                "status": run["status"], "stage": run.get("stage"), "progress": run.get("progress", 0),
                "logs": logs[after:], "log_total": len(logs), "error": run.get("error"),
                "exit_code": run.get("exit_code"), "result": run.get("result"), "started_at": run["started_at"],
                "finished_at": run.get("finished_at")}

    def start_run(self, topic: str, mode: str | None = None, import_rows: list[dict] | None = None,
                  label_channel: str | None = None, project_id: str | None = None) -> dict:
        topic = (topic or "").strip()
        if len(topic) < 2:
            raise AppError(400, "请填写写作主题（至少 2 个字）")
        cfg = self.config.data
        mode = mode or cfg["mode"]
        if mode not in MODES:
            raise AppError(400, f"未知模式：{mode}")
        with self._lock:
            cur = self.runs.get(self.current_run_id or "")
            if cur and cur["status"] == "running":
                raise AppError(409, f"已有任务在运行（{cur['project_id']}），请等待完成后再启动新的运行")
            if project_id:
                proj = self.store.get_project(project_id)
                if not proj:
                    raise AppError(404, f"找不到项目：{project_id}")
            else:
                project_id = self.store.create_project(topic, {})
            run = {"id": new_id("run"), "project_id": project_id, "topic": topic, "mode": mode, "status": "running",
                   "stage": 0, "progress": 2, "logs": [], "started_at": now_iso(), "error": None, "exit_code": None}
            self.runs[run["id"]] = run
            self.current_run_id = run["id"]
        t = threading.Thread(target=self._run_worker, args=(run, list(import_rows or []), label_channel), daemon=True)
        t.start()
        return run

    def _run_worker(self, run: dict, import_rows: list[dict], label_channel: str | None) -> None:
        def sink(text: str) -> None:
            run["logs"].append({"ts": now_iso(), "text": text})
            m = re.match(r"^\[(\d+)/13", text)
            if m:
                run["stage"] = int(m.group(1))
                run["progress"] = min(96, 4 + int(int(m.group(1)) * 92 / 13))
            if len(run["logs"]) > 800:
                del run["logs"][:200]

        try:
            self.config.apply_env()
            participants = build_participants(run["mode"])
            director = Director(self.store, participants, out_root=self.out_root, verbose=False, log_sink=sink,
                                label_channel=label_channel or self.config.data.get("label_channel") or "default")
            manifest = director.run(topic=run["topic"], project_id=run["project_id"], import_rows=import_rows or None)
            paths = export_outputs(self.store, manifest, self.out_root)
            run["status"] = "done"
            run["exit_code"] = 0
            run["progress"] = 100
            run["stage"] = 13
            rounds = manifest.get("rounds") or []
            comp = manifest.get("compliance") or {}
            hard = [c for c in comp.get("checks") or [] if not c.get("advisory")]
            run["result"] = {
                "project_id": manifest["project_id"], "title": manifest["title"],
                "final_words": manifest.get("final_words", 0),
                "score_first": rounds[0].get("overall") if rounds else None,
                "score_last": rounds[-1].get("overall") if rounds else None,
                "compliance_passed": bool(comp.get("passed")),
                "hard_ok": sum(1 for c in hard if c.get("passed")), "hard_total": len(hard),
                "review_required": len(comp.get("review_required") or []),
                "engines": manifest.get("engines_used") or [],
                "paths": paths,
            }
            sink("流水线完成，产物已导出到：" + str(Path(paths["dir"])))
        except RunTerminated as exc:
            run["status"] = "terminated"
            run["exit_code"] = 3
            run["error"] = f"人工门禁 {exc.gate} 选择终止，流程停在 {exc.stage}"
        except NotImplementedError as exc:
            run["status"] = "not_implemented"
            run["exit_code"] = 4
            run["error"] = f"选中了尚未实现的分支：{exc}"
        except Exception as exc:  # noqa: BLE001
            run["status"] = "error"
            run["exit_code"] = 1
            run["error"] = f"{type(exc).__name__}: {exc}"
            run["trace"] = traceback.format_exc()[-1500:]
        finally:
            run["finished_at"] = now_iso()
            if run["status"] != "done":
                run["logs"].append({"ts": now_iso(), "text": f"[{run['status']}] {run.get('error')}"})

    # ------------------------------------------------------------------ 资料导入
    @staticmethod
    def parse_text_to_rows(filename: str, content: str) -> list[dict]:
        if not content or not content.strip():
            raise AppError(400, "导入内容为空")
        suffix = Path(filename or "import.md").suffix.lower() or ".md"
        if suffix not in (".csv", ".json", ".md", ".markdown"):
            raise AppError(400, f"不支持的文件类型：{suffix}（支持 .csv / .json / .md）")
        with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8") as tf:
            tf.write(content)
            tmp = tf.name
        try:
            return parse_import_file(tmp)
        except Exception as exc:  # noqa: BLE001
            raise AppError(400, f"解析导入内容失败：{exc}") from exc
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def import_text(self, pid: str, filename: str, content: str, dry_run: bool = False) -> dict:
        if not self.store.get_project(pid):
            raise AppError(404, f"找不到项目：{pid}")
        rows = self.parse_text_to_rows(filename, content)
        if dry_run:
            ok, bad = [], []
            for i, row in enumerate(rows, start=1):
                card, errors, warns = normalize_import_row(row, i)
                if errors:
                    bad.append({"row": i, "title": (row or {}).get("title") or "无题", "errors": errors})
                else:
                    ok.append({"row": i, "title": card["title"], "source_type": card["source_type"],
                               "rights": card["rights"], "privacy": card["privacy"], "warnings": warns})
            return {"dry_run": True, "rows": len(rows), "ok": ok, "invalid": bad}
        res = import_sources(self.store, pid, rows)
        return {"dry_run": False, "rows": len(rows), **res}

    def add_source(self, pid: str, card: dict) -> dict:
        if not self.store.get_project(pid):
            raise AppError(404, f"找不到项目：{pid}")
        norm, errors, warns = normalize_import_row(dict(card or {}), 1)
        if errors:
            raise AppError(400, "；".join(errors))
        res = import_sources(self.store, pid, [dict(card or {})])
        added = self.store.get_source(pid, res["added"][0]) if res["added"] else None
        return {"added": added, "summary": res, "warnings": res.get("warnings") or warns, "normalized": norm}

    # ------------------------------------------------------------------ 编辑终稿 / 降级
    def save_final(self, pid: str, content: str, note: str = "", by: str = "human:editor") -> dict:
        if not self.store.get_project(pid):
            raise AppError(404, f"找不到项目：{pid}")
        if not content or not content.strip():
            raise AppError(400, "终稿内容不能为空")
        m = self.load_manifest(pid)
        if not m:
            raise AppError(400, "该项目尚未完成流水线运行，没有可编辑的终稿")
        latest = self.store.list_artifacts(pid, kind="final", latest_only=True)
        prev = self.store.get_artifact(latest[-1]["ref"]) if latest else self.store.get_artifact(m.get("final_ref") or "")
        pub = self.store.publish_artifact(
            pid, "final", "article", content, by or "human:editor",
            parent_ref=prev["ref"] if prev else None,
            provenance={"base_version": prev["version"] if prev else None, "source": "web-editor", "note": note,
                        "base_sha256": prev.get("sha256") if prev else None},
            summary=f"人工在 Web 工作台编辑终稿并保存为新版本（{len(re.sub(r'\\s', '', content))} 字）"
                    + (f"：{note}" if note else ""),
            privacy=(m.get("final_ref") and (self.store.get_artifact(m["final_ref"]) or {}).get("privacy")) or "green")
        m["final_ref"] = pub["ref"]
        m["final_words"] = len(re.sub(r"\s", "", content))
        m["final_preview"] = content[:400]
        m["final_edited"] = {"at": now_iso(), "by": by or "human:editor", "version": pub["version"], "note": note}
        export_outputs(self.store, m, self.out_root)
        return {"ref": pub["ref"], "version": pub["version"], "words": m["final_words"]}

    def declass_action(self, pid: str, dc_id: str, action: str, body: dict) -> dict:
        by = str((body or {}).get("by") or "").strip()
        reason = str((body or {}).get("reason") or "").strip()
        try:
            if action == "approve":
                rec = self.store.approve_declass(pid, dc_id, by, reason)
            elif action == "revoke":
                rec = self.store.revoke_declass(pid, dc_id, by, reason)
            else:
                raise AppError(404, f"未知操作：{action}")
        except KeyError as exc:
            raise AppError(404, str(exc).strip("'\"")) from exc
        except ValueError as exc:
            raise AppError(400, str(exc)) from exc
        return rec


# ============================================================================
# HTTP 层
# ============================================================================

def make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"InkWeaveApp/{__version__}"
        protocol_version = "HTTP/1.1"

        # ---------------------------------------------------------------- 工具
        def log_message(self, fmt, *args):  # 安静一点
            return

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, obj, status: int = 200) -> None:
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            if n > 8 * 1024 * 1024:
                raise AppError(413, "请求体过大（上限 8MB）")
            raw = self.rfile.read(n)
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                raise AppError(400, f"请求体不是合法 JSON：{exc}") from exc
            if not isinstance(data, dict):
                raise AppError(400, "请求体必须是 JSON 对象")
            return data

        def _index(self) -> None:
            p = WEB_DIR / "index.html"
            if not p.exists():
                raise AppError(500, "前端资源缺失：inkweave/web/index.html")
            html = p.read_text(encoding="utf-8")
            # 页面脚本不会自行拉取 /public-config.js，须在 SDK 加载前注入云公开配置，
            # 否则 IWCloud.available() 恒为 false（「云服务未连接」）。
            html = html.replace(
                '<script src="/assets/wb-cloud-sdk.global.js"></script>',
                '<script src="/public-config.js"></script>\n<script src="/assets/wb-cloud-sdk.global.js"></script>',
                1,
            )
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

        def _asset(self, rel: str) -> None:
            """静态资源：inkweave/cloud/* 与 inkweave/web/*（只允许这两层目录内文件）。"""
            rel = unquote(rel)
            for base in (CLOUD_DIR, WEB_DIR):
                target = (base / rel).resolve()
                try:
                    target.relative_to(base.resolve())
                except ValueError:
                    continue
                if target.is_file():
                    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                    if target.suffix in (".js", ".mjs"):
                        ctype = "application/javascript; charset=utf-8"
                    elif target.suffix == ".css":
                        ctype = "text/css; charset=utf-8"
                    return self._send(200, target.read_bytes(), ctype)
            raise AppError(404, "资源不存在")

        def _file(self, pid: str, name: str, download: bool) -> None:
            if name not in ALLOWED_FILES:
                raise AppError(404, "不允许访问该文件")
            p = state.out_root / pid / name
            if not p.exists() or not p.is_file():
                raise AppError(404, f"文件不存在：{name}（先运行一次流水线导出产物）")
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            if name.endswith(".md"):
                ctype = "text/markdown; charset=utf-8"
            if name.endswith(".jsonl"):
                ctype = "text/plain; charset=utf-8"
            extra = {"Content-Disposition": f'attachment; filename="{pid}-{name}"'} if download else {}
            self._send(200, p.read_bytes(), ctype, extra)

        # ---------------------------------------------------------------- GET
        def do_GET(self):  # noqa: N802
            parsed = urlparse(self.path)
            path, qs = parsed.path, parse_qs(parsed.query)
            try:
                if path in ("/", "/index.html"):
                    return self._index()
                if path == "/public-config.js":
                    body = "window.publicConfig = " + (json.dumps(state.cloud_config, ensure_ascii=False) if state.cloud_config else "null") + ";\n"
                    return self._send(200, body.encode("utf-8"), "application/javascript; charset=utf-8")
                if path.startswith("/assets/"):
                    return self._asset(path[len("/assets/"):])
                if path == "/api/writing/mock" and len(qs.get("topic") or []) <= 1:
                    return self._json(state.mock_baked((qs.get("topic") or [""])[0] or DEFAULT_TOPIC))
                if path == "/api/bootstrap":
                    projects = [state.project_summary(p) for p in state.store.list_projects()]
                    run = state.runs.get(state.current_run_id or "")
                    return self._json({
                        "version": __version__, "out_root": str(state.out_root),
                        "config": state.config.masked(), "projects": projects,
                        "default_topic": DEFAULT_TOPIC, "modes": MODES, "label_channels": LABEL_CHANNELS,
                        "current_run": state.run_view(run, after=10 ** 9) if run else None,
                        "example_sources": (REPO_ROOT / "examples" / "sources_demo.csv").exists(),
                        "cloud": state.cloud_config is not None,
                    })
                parts = [unquote(x) for x in path.split("/") if x]
                if len(parts) >= 2 and parts[0] == "api" and parts[1] == "runs" and len(parts) == 3:
                    run = state.runs.get(parts[2])
                    if not run:
                        raise AppError(404, f"找不到运行记录：{parts[2]}")
                    after = int((qs.get("after") or ["0"])[0] or 0)
                    return self._json(state.run_view(run, max(0, after)))
                if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
                    pid = parts[2]
                    if len(parts) == 3:
                        return self._json(state.project_detail(pid))
                    if len(parts) == 4 and parts[3] == "artifact":
                        ref = (qs.get("ref") or [""])[0]
                        art = state.store.get_artifact(ref)
                        if not art or art.get("project_id") != pid:
                            raise AppError(404, "找不到产物")
                        return self._json({k: art[k] for k in ("ref", "kind", "name", "version", "author", "privacy", "summary", "content")})
                if len(parts) == 3 and parts[0] == "files":
                    return self._file(parts[1], parts[2], (qs.get("download") or ["0"])[0] == "1")
                raise AppError(404, f"未知路径：{path}")
            except AppError as exc:
                return self._json({"error": exc.message}, exc.status)
            except Exception as exc:  # noqa: BLE001
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

        # ---------------------------------------------------------------- POST / PUT
        def do_POST(self):  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._body()
                parts = [unquote(x) for x in path.split("/") if x]
                if path == "/api/projects":
                    topic = str(body.get("topic") or "").strip()
                    import_rows: list[dict] = []
                    for item in body.get("imports") or []:
                        if not isinstance(item, dict):
                            continue
                        import_rows.extend(state.parse_text_to_rows(str(item.get("name") or "import.md"),
                                                                    str(item.get("content") or "")))
                    if body.get("use_demo_sources"):
                        demo = REPO_ROOT / "examples" / "sources_demo.csv"
                        if demo.exists():
                            import_rows.extend(parse_import_file(demo))
                    run = state.start_run(topic, mode=body.get("mode"), import_rows=import_rows,
                                          label_channel=body.get("label_channel"))
                    return self._json({"run_id": run["id"], "project_id": run["project_id"], "mode": run["mode"],
                                       "import_rows": len(import_rows)}, 202)
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "run":
                    proj = state.store.get_project(parts[2])
                    if not proj:
                        raise AppError(404, f"找不到项目：{parts[2]}")
                    run = state.start_run(proj["title"], mode=body.get("mode"), label_channel=body.get("label_channel"),
                                          project_id=proj["id"])
                    return self._json({"run_id": run["id"], "project_id": run["project_id"], "mode": run["mode"]}, 202)
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "import":
                    res = state.import_text(parts[2], str(body.get("filename") or "import.md"),
                                            str(body.get("content") or ""), bool(body.get("dry_run")))
                    return self._json(res)
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "sources":
                    return self._json(state.add_source(parts[2], body.get("card") or body), 201)
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "final":
                    res = state.save_final(parts[2], str(body.get("content") or ""), str(body.get("note") or ""),
                                           str(body.get("by") or "human:editor"))
                    return self._json(res)
                if (len(parts) == 6 and parts[0] == "api" and parts[1] == "projects" and parts[3] == "declass"
                        and parts[5] in ("approve", "revoke")):
                    return self._json(state.declass_action(parts[2], parts[4], parts[5], body))
                raise AppError(404, f"未知路径：{path}")
            except AppError as exc:
                return self._json({"error": exc.message}, exc.status)
            except Exception as exc:  # noqa: BLE001
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

        def do_PUT(self):  # noqa: N802
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/api/config":
                    return self._json({"config": state.config.update(self._body())})
                raise AppError(404, f"未知路径：{parsed.path}")
            except AppError as exc:
                return self._json({"error": exc.message}, exc.status)
            except Exception as exc:  # noqa: BLE001
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    return Handler


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, state: AppState):
        self.state = state
        super().__init__(addr, make_handler(state))


DEFAULT_PORT = int(os.environ.get("PORT") or 0) or 8765
DEFAULT_HOST = os.environ.get("INKWEAVE_HOST") or "0.0.0.0"


def make_server(out_root: str | Path = "output", host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                config_path: str | Path | None = None) -> AppServer:
    state = AppState(out_root, config_path=config_path)
    return AppServer((host, int(port)), state)


def serve_app(out_root: str | Path = "output", host: str = DEFAULT_HOST, port: int | None = None,
              open_browser: bool = True) -> int:
    port = DEFAULT_PORT if port is None else int(port)
    httpd = make_server(out_root, host, port)
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown_host}:{httpd.server_address[1]}/"
    print(f"InkWeave 合笔 v{__version__} 已启动：{url}")
    print(f"  数据目录：{httpd.state.out_root}")
    print("  按 Ctrl+C 停止服务")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()
        try:
            httpd.state.store.close()
        except Exception:
            pass
    return 0
