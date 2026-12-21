"""共享黑板存储：SQLite（WAL）+ 结构化产物库 + 消息总线 + 评审/决策/成本台账。

MVP 用单文件 SQLite 降低部署门槛；接口保持窄，方便日后替换为
Postgres + NATS/Redis Streams（方法签名不变）。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path

from .protocol import artifact_ref, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(
  id TEXT PRIMARY KEY, title TEXT, brief_json TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS artifacts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL,
  ref TEXT NOT NULL UNIQUE, content TEXT, sha256 TEXT,
  author TEXT, model TEXT, task_id TEXT, parent_ref TEXT, summary TEXT,
  provenance_json TEXT, privacy TEXT, created_at TEXT,
  UNIQUE(project_id, kind, name, version)
);
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, project_id TEXT, phase TEXT, title TEXT,
  assignee TEXT, status TEXT, result_ref TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS messages(
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  msg_id TEXT NOT NULL UNIQUE, project_id TEXT NOT NULL, ts TEXT, thread_id TEXT, task_id TEXT,
  sender TEXT, recipients_json TEXT, kind TEXT, summary TEXT,
  payload_json TEXT, artifact_refs_json TEXT, evidence_json TEXT,
  confidence REAL, cost_json TEXT, privacy TEXT, requires_human INTEGER, reply_to TEXT
);
CREATE TABLE IF NOT EXISTS reviews(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, round INTEGER,
  target_ref TEXT, reviewer TEXT, scores_json TEXT, composite REAL,
  verdict TEXT, issues_json TEXT, comment TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS decisions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, gate TEXT, question TEXT,
  options_json TEXT, chosen TEXT, rationale TEXT, by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS costs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT, participant TEXT,
  action TEXT, tokens_in INTEGER, tokens_out INTEGER, usd REAL, estimated INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS sources(
  id TEXT NOT NULL, project_id TEXT NOT NULL, source_type TEXT, title TEXT, creator TEXT,
  year TEXT, publisher TEXT, edition TEXT, locator TEXT, url TEXT, quote TEXT, summary TEXT,
  source_level TEXT, credibility INTEGER, rights TEXT, ai_ingest TEXT, privacy TEXT,
  tags_json TEXT, status TEXT, origin TEXT, citation TEXT, rights_verdict TEXT,
  task_id TEXT, created_at TEXT, updated_at TEXT,
  work_id TEXT, license_json TEXT, PRIMARY KEY(project_id, id)
);
CREATE TABLE IF NOT EXISTS declass(
  id TEXT NOT NULL, project_id TEXT NOT NULL, source_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending_human',
  brief_json TEXT, findings_json TEXT, brief_findings_json TEXT,
  requested_by TEXT, approved_by TEXT, rationale TEXT,
  created_at TEXT, approved_at TEXT, revoked_at TEXT, revoked_by TEXT, revoke_reason TEXT,
  audit_json TEXT, policy_version TEXT,
  PRIMARY KEY(project_id, id)
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, project_id TEXT, identity TEXT, participant TEXT,
  action TEXT, args_hash TEXT, ok INTEGER, ignored_params_json TEXT, refs_json TEXT, detail TEXT, latency_ms REAL
);
CREATE TABLE IF NOT EXISTS inspirations(
  id TEXT NOT NULL, project_id TEXT NOT NULL, kind TEXT, title TEXT, statement TEXT, example TEXT,
  derived_from_json TEXT, use_for_json TEXT, caution TEXT, originality_distance REAL,
  origin TEXT, task_id TEXT, created_at TEXT, PRIMARY KEY(project_id, id)
);
"""

SOURCE_FIELDS = ("source_type", "title", "creator", "year", "publisher", "edition", "locator", "url",
                 "quote", "summary", "source_level", "credibility", "rights", "ai_ingest", "privacy",
                 "tags", "status", "origin", "citation", "rights_verdict", "task_id",
                 "work_id", "license_json")


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _loads(text, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:
        return default


class HubStore:
    def __init__(self, db_path: str | os.PathLike):
        db_path = Path(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        """轻量迁移：给旧库补列（SQLite 的 CREATE TABLE IF NOT EXISTS 不会加列）。"""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(sources)").fetchall()}
        for col in ("work_id", "license_json"):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE sources ADD COLUMN {col} TEXT")
        dcols = {r["name"] for r in self._conn.execute("PRAGMA table_info(declass)").fetchall()}
        for col in ("revoked_by", "revoke_reason"):
            if dcols and col not in dcols:
                self._conn.execute(f"ALTER TABLE declass ADD COLUMN {col} TEXT")

    def close(self):
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ 项目
    def create_project(self, title: str, brief: dict) -> str:
        from .protocol import new_id

        pid = new_id("proj")
        with self._lock:
            self._conn.execute(
                "INSERT INTO projects(id, title, brief_json, created_at) VALUES(?,?,?,?)",
                (pid, title, _dumps(brief), now_iso()),
            )
            self._conn.commit()
        return pid

    def get_project(self, project_id: str | None = None) -> dict | None:
        with self._lock:
            if project_id:
                row = self._conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            else:
                row = self._conn.execute("SELECT * FROM projects ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()
        if not row:
            return None
        d = dict(row)
        d["brief"] = _loads(d.pop("brief_json"), {})
        return d

    def list_projects(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT id, title, created_at FROM projects ORDER BY rowid DESC").fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ 产物
    def publish_artifact(
        self,
        project_id: str,
        kind: str,
        name: str,
        content,
        author: str,
        *,
        model: str = "",
        task_id: str | None = None,
        parent_ref: str | None = None,
        summary: str = "",
        provenance: dict | None = None,
        privacy: str = "green",
    ) -> dict:
        """发布新版本产物，版本号自动递增。content 为 str 或可 JSON 序列化对象。"""
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False, indent=2)
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM artifacts WHERE project_id=? AND kind=? AND name=?",
                (project_id, kind, name),
            ).fetchone()
            version = int(row["v"]) + 1
            ref = artifact_ref(project_id, kind, name, version)
            self._conn.execute(
                """INSERT INTO artifacts(project_id, kind, name, version, ref, content, sha256,
                   author, model, task_id, parent_ref, summary, provenance_json, privacy, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    project_id, kind, name, version, ref, content, sha,
                    author, model, task_id, parent_ref, summary,
                    _dumps(provenance or {}), privacy, now_iso(),
                ),
            )
            self._conn.commit()
        return {
            "ref": ref, "kind": kind, "name": name, "version": version,
            "content": content, "sha256": sha, "author": author, "privacy": privacy,
        }

    def get_artifact(self, ref: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM artifacts WHERE ref=?", (ref,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["provenance"] = _loads(d.pop("provenance_json"), {})
        return d

    def list_artifacts(self, project_id: str, kind: str | None = None, latest_only: bool = False) -> list[dict]:
        sql = "SELECT ref, kind, name, version, author, model, privacy, summary, sha256, created_at, LENGTH(content) AS chars FROM artifacts WHERE project_id=?"
        args: list = [project_id]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        sql += " ORDER BY id"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        items = [dict(r) for r in rows]
        if latest_only:
            latest: dict[tuple, dict] = {}
            for it in items:
                latest[(it["kind"], it["name"])] = it
            items = list(latest.values())
        return items

    # ------------------------------------------------------------------ 任务
    def create_task(self, task_id: str, project_id: str | None, phase: str, title: str, assignee: str) -> None:
        now = now_iso()
        with self._lock:
            self._conn.execute(
                "INSERT INTO tasks(id, project_id, phase, title, assignee, status, result_ref, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (task_id, project_id, phase, title, assignee, "assigned", None, now, now),
            )
            self._conn.commit()

    def update_task(self, task_id: str, status: str, result_ref: str | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE tasks SET status=?, result_ref=COALESCE(?, result_ref), updated_at=? WHERE id=?",
                (status, result_ref, now_iso(), task_id),
            )
            self._conn.commit()

    def list_tasks(self, project_id: str, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM tasks WHERE project_id=?"
        args: list = [project_id]
        if status:
            sql += " AND status=?"
            args.append(status)
        sql += " ORDER BY rowid"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ 消息总线（append-only）
    def post_message(self, env: dict) -> dict:
        """写入一条消息，返回带 seq 的信封。坏消息直接拒绝，保证日志干净。"""
        from .protocol import validate_message

        problems = validate_message(env)
        if problems:
            raise ValueError("非法消息信封: " + "; ".join(problems))
        with self._lock:
            cur = self._conn.execute(
                """INSERT INTO messages(msg_id, project_id, ts, thread_id, task_id, sender, recipients_json,
                   kind, summary, payload_json, artifact_refs_json, evidence_json, confidence, cost_json,
                   privacy, requires_human, reply_to)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    env["msg_id"], env["project_id"], env["ts"], env.get("thread_id"), env.get("task_id"),
                    env["from"], _dumps(env.get("to") or []), env["kind"], env["summary"],
                    _dumps(env.get("payload") or {}), _dumps(env.get("artifact_refs") or []),
                    _dumps(env.get("evidence") or []), env.get("confidence"),
                    _dumps(env.get("cost")) if env.get("cost") else None,
                    env.get("privacy", "green"), 1 if env.get("requires_human") else 0, env.get("reply_to"),
                ),
            )
            seq = cur.lastrowid
            self._conn.commit()
        out = dict(env)
        out["seq"] = seq
        return out

    def messages(self, project_id: str, since_seq: int = 0, limit: int = 5000, to: str | None = None) -> list[dict]:
        sql = "SELECT * FROM messages WHERE project_id=? AND seq>? ORDER BY seq"
        args: list = [project_id, since_seq]
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            if to and to not in (_loads(d["recipients_json"], []) or []) and "all" not in (_loads(d["recipients_json"], []) or []):
                continue
            out.append(self._row_to_message(d))
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _row_to_message(d: dict) -> dict:
        return {
            "seq": d["seq"], "msg_id": d["msg_id"], "ts": d["ts"], "project_id": d["project_id"],
            "thread_id": d["thread_id"], "task_id": d["task_id"], "from": d["sender"],
            "to": _loads(d["recipients_json"], []), "kind": d["kind"], "summary": d["summary"],
            "payload": _loads(d["payload_json"], {}), "artifact_refs": _loads(d["artifact_refs_json"], []),
            "evidence": _loads(d["evidence_json"], []), "confidence": d["confidence"],
            "cost": _loads(d["cost_json"]), "privacy": d["privacy"],
            "requires_human": bool(d["requires_human"]), "reply_to": d["reply_to"],
        }

    def dump_messages_jsonl(self, project_id: str, path: str | os.PathLike) -> int:
        msgs = self.messages(project_id)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for m in msgs:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
        return len(msgs)

    # ------------------------------------------------------------------ 评审 / 决策 / 成本
    def add_review(self, project_id: str, round_no: int, target_ref: str, reviewer: str, scores: dict,
                   composite: float, verdict: str, issues: list, comment: str = "") -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO reviews(project_id, round, target_ref, reviewer, scores_json, composite, verdict, issues_json, comment, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (project_id, round_no, target_ref, reviewer, _dumps(scores), composite, verdict, _dumps(issues), comment, now_iso()),
            )
            self._conn.commit()

    def list_reviews(self, project_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM reviews WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["scores"] = _loads(d.pop("scores_json"), {})
            d["issues"] = _loads(d.pop("issues_json"), [])
            out.append(d)
        return out

    def add_decision(self, project_id: str, gate: str, question: str, options: list, chosen: str,
                     rationale: str = "", by: str = "human") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO decisions(project_id, gate, question, options_json, chosen, rationale, by, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (project_id, gate, question, _dumps(options), chosen, rationale, by, now_iso()),
            )
            self._conn.commit()

    def list_decisions(self, project_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM decisions WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d["options"] = _loads(d.pop("options_json"), [])
            out.append(d)
        return out

    # ------------------------------------------------------------------ 资料库：采集卡 / 灵感卡
    def _next_id(self, table: str, project_id: str, prefix: str) -> str:
        rows = self._conn.execute(f"SELECT id FROM {table} WHERE project_id=?", (project_id,)).fetchall()
        nums = [int("".join(ch for ch in str(r["id"]) if ch.isdigit()) or 0) for r in rows]
        return f"{prefix}{(max(nums) + 1) if nums else 1}"

    def add_source(self, project_id: str, card: dict, task_id: str | None = None, status: str = "collected") -> dict:
        """登记采集卡（S#）。同 (title, locator) 视为同一来源，幂等返回已有卡。"""
        now = now_iso()
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM sources WHERE project_id=? AND title=? AND COALESCE(locator, '')=?",
                (project_id, card.get("title", ""), card.get("locator") or ""),
            ).fetchone()
            if row:
                return self.get_source(project_id, row["id"])
            sid = card.get("id") or self._next_id("sources", project_id, "S")
            if self.get_source(project_id, sid):
                sid = self._next_id("sources", project_id, "S")
            tags = card.get("tags") or {}
            verdict = card.get("rights_verdict")
            lic = card.get("license_json") or card.get("license")
            lic_json = (_dumps(lic) if isinstance(lic, dict)
                        else (lic if isinstance(lic, str) and lic.strip().startswith("{") else None))
            self._conn.execute(
                """INSERT INTO sources(id, project_id, source_type, title, creator, year, publisher, edition, locator,
                   url, quote, summary, source_level, credibility, rights, ai_ingest, privacy, tags_json, status,
                   origin, citation, rights_verdict, task_id, created_at, updated_at, work_id, license_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, project_id, card.get("source_type"), card.get("title", ""), card.get("creator", ""),
                 str(card.get("year") or ""), card.get("publisher", ""), card.get("edition", ""),
                 card.get("locator", ""), card.get("url", ""), card.get("quote", ""), card.get("summary", ""),
                 card.get("source_level", "secondary"), int(card.get("credibility") or 0), card.get("rights", "forbidden"),
                 card.get("ai_ingest", "no"), card.get("privacy", "green"),
                 _dumps(tags if isinstance(tags, (dict, list)) else {}), card.get("status") or status,
                 card.get("origin", ""), card.get("citation"), _dumps(verdict) if isinstance(verdict, dict) else verdict,
                 task_id or card.get("task_id"), now, now, card.get("work_id"), lic_json),
            )
            self._conn.commit()
        return self.get_source(project_id, sid)

    @staticmethod
    def _source_row(row) -> dict:
        d = dict(row)
        d["tags"] = _loads(d.pop("tags_json"), {}) or {}
        rv = d.get("rights_verdict")
        d["rights_verdict"] = _loads(rv, rv) if isinstance(rv, str) and rv.startswith("{") else rv
        lj = d.get("license_json")
        d["license_json"] = _loads(lj, {}) if isinstance(lj, str) and lj.strip().startswith("{") else (lj or {})
        return d

    def get_source(self, project_id: str, source_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sources WHERE project_id=? AND id=?", (project_id, source_id)).fetchone()
        return self._source_row(row) if row else None

    def update_source(self, project_id: str, source_id: str, **fields) -> dict | None:
        allowed = {k: v for k, v in fields.items() if k in SOURCE_FIELDS}
        if not allowed:
            return self.get_source(project_id, source_id)
        sets, args = [], []
        for k, v in allowed.items():
            if k == "tags":
                sets.append("tags_json=?"); args.append(_dumps(v if isinstance(v, (dict, list)) else {}))
            elif k == "rights_verdict":
                sets.append("rights_verdict=?"); args.append(_dumps(v) if isinstance(v, dict) else v)
            elif k == "license_json":
                sets.append("license_json=?"); args.append(_dumps(v) if isinstance(v, dict) else v)
            else:
                sets.append(f"{k}=?"); args.append(v)
        sets.append("updated_at=?"); args.append(now_iso())
        args += [project_id, source_id]
        with self._lock:
            self._conn.execute(f"UPDATE sources SET {', '.join(sets)} WHERE project_id=? AND id=?", args)
            self._conn.commit()
        return self.get_source(project_id, source_id)

    def list_sources(self, project_id: str, *, source_type: str | None = None, rights: str | None = None,
                     min_credibility: int | None = None, q: str | None = None, include_forbidden: bool = False,
                     status: str | None = None, limit: int | None = None) -> list[dict]:
        sql = "SELECT * FROM sources WHERE project_id=?"
        args: list = [project_id]
        if source_type:
            sql += " AND source_type=?"; args.append(source_type)
        if rights:
            sql += " AND rights=?"; args.append(rights)
        if min_credibility is not None:
            sql += " AND credibility>=?"; args.append(int(min_credibility))
        if status:
            sql += " AND status=?"; args.append(status)
        if not include_forbidden:
            sql += " AND rights!='forbidden'"
        if q:
            like = f"%{q}%"
            sql += " AND (title LIKE ? OR summary LIKE ? OR quote LIKE ? OR creator LIKE ? OR tags_json LIKE ?)"
            args += [like] * 5
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        out = [self._source_row(r) for r in rows]
        out.sort(key=lambda x: int("".join(ch for ch in x["id"] if ch.isdigit()) or 0))
        return out[:limit] if limit else out

    def _get_inspiration(self, project_id: str, iid: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM inspirations WHERE project_id=? AND id=?", (project_id, iid)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["derived_from"] = _loads(d.pop("derived_from_json"), []) or []
        d["use_for"] = _loads(d.pop("use_for_json"), []) or []
        return d

    def add_inspiration(self, project_id: str, card: dict, task_id: str | None = None) -> dict:
        now = now_iso()
        with self._lock:
            row = self._conn.execute("SELECT id FROM inspirations WHERE project_id=? AND title=?",
                                     (project_id, card.get("title", ""))).fetchone()
            if row:
                return self._get_inspiration(project_id, row["id"])
            iid = card.get("id") or self._next_id("inspirations", project_id, "I")
            if self._get_inspiration(project_id, iid):
                iid = self._next_id("inspirations", project_id, "I")
            self._conn.execute(
                """INSERT INTO inspirations(id, project_id, kind, title, statement, example, derived_from_json,
                   use_for_json, caution, originality_distance, origin, task_id, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, project_id, card.get("kind"), card.get("title", ""), card.get("statement", ""),
                 card.get("example", ""), _dumps(card.get("derived_from") or []), _dumps(card.get("use_for") or []),
                 card.get("caution", ""), float(card.get("originality_distance") or 0.0),
                 card.get("origin", ""), task_id or card.get("task_id"), now),
            )
            self._conn.commit()
        return self._get_inspiration(project_id, iid)

    def list_inspirations(self, project_id: str, kind: str | None = None, use_for: str | None = None) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT id FROM inspirations WHERE project_id=? ORDER BY rowid", (project_id,)).fetchall()
        out = [self._get_inspiration(project_id, r["id"]) for r in rows]
        out = [x for x in out if x]
        if kind:
            out = [x for x in out if x.get("kind") == kind]
        if use_for:
            out = [x for x in out if use_for in (x.get("use_for") or [])]
        out.sort(key=lambda x: int("".join(ch for ch in x["id"] if ch.isdigit()) or 0))
        return out

    def add_cost(self, project_id: str, participant: str, action: str, tokens_in: int, tokens_out: int,
                 usd: float | None, estimated: bool) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO costs(project_id, participant, action, tokens_in, tokens_out, usd, estimated, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (project_id, participant, action, int(tokens_in or 0), int(tokens_out or 0), usd, 1 if estimated else 0, now_iso()),
            )
            self._conn.commit()

    def cost_summary(self, project_id: str) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT participant, COUNT(*) AS calls, SUM(tokens_in) AS tin, SUM(tokens_out) AS tout, SUM(COALESCE(usd,0)) AS usd FROM costs WHERE project_id=? GROUP BY participant",
                (project_id,),
            ).fetchall()
            total = self._conn.execute(
                "SELECT COUNT(*) AS calls, COALESCE(SUM(tokens_in),0) AS tin, COALESCE(SUM(tokens_out),0) AS tout, COALESCE(SUM(usd),0) AS usd FROM costs WHERE project_id=?",
                (project_id,),
            ).fetchone()
        return {
            "by_participant": [dict(r) for r in rows],
            "total": {
                "calls": total["calls"], "tokens_in": total["tin"], "tokens_out": total["tout"],
                "tokens_total": (total["tin"] or 0) + (total["tout"] or 0), "usd": total["usd"],
            },
        }

    # ------------------------------------------------------------------ 隐私降级记录（DC-S#）
    def save_declass(self, project_id: str, proposals: list[dict]) -> int:
        """保存降级提案（幂等：同 id 已存在则保留原记录，不覆盖人工审批状态）。返回新插入条数。"""
        inserted = 0
        with self._lock:
            for p in proposals or []:
                cur = self._conn.execute(
                    """INSERT OR IGNORE INTO declass(id, project_id, source_id, status, brief_json, findings_json,
                       brief_findings_json, requested_by, approved_by, rationale, created_at, approved_at, revoked_at,
                       audit_json, policy_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (p["id"], project_id, p.get("source_id"), p.get("status") or "pending_human",
                     _dumps(p.get("brief") or {}), _dumps(p.get("findings") or []),
                     _dumps(p.get("brief_findings") or []), p.get("requested_by") or "director",
                     p.get("approved_by"), p.get("rationale"), p.get("created_at") or now_iso(),
                     p.get("approved_at"), p.get("revoked_at"), _dumps(p.get("audit") or []),
                     "v2.1-red-line"))
                inserted += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            self._conn.commit()
        return inserted

    @staticmethod
    def _declass_row(row) -> dict:
        d = dict(row)
        d["brief"] = _loads(d.pop("brief_json", None), {}) or {}
        d["findings"] = _loads(d.pop("findings_json", None), []) or []
        d["brief_findings"] = _loads(d.pop("brief_findings_json", None), []) or []
        d["audit"] = _loads(d.pop("audit_json", None), []) or []
        d["requires_human"] = True
        d["auto_eligible"] = (not d["findings"]) and (not d["brief_findings"])
        d["policy_version"] = d.pop("policy_version", None)
        return d

    def list_declass(self, project_id: str, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM declass WHERE project_id=?"
        args: list = [project_id]
        if status:
            sql += " AND status=?"; args.append(status)
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY rowid", args).fetchall()
        return [self._declass_row(r) for r in rows]

    def get_declass(self, project_id: str, dc_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM declass WHERE project_id=? AND id=?", (project_id, dc_id)).fetchone()
        return self._declass_row(row) if row else None

    def _persist_declass(self, project_id: str, rec: dict) -> None:
        with self._lock:
            self._conn.execute(
                """UPDATE declass SET status=?, approved_by=?, rationale=?, approved_at=?, revoked_at=?,
                   revoked_by=?, revoke_reason=?, audit_json=? WHERE project_id=? AND id=?""",
                (rec.get("status"), rec.get("approved_by"), rec.get("rationale"), rec.get("approved_at"),
                 rec.get("revoked_at"), rec.get("revoked_by"), rec.get("revoke_reason"),
                 _dumps(rec.get("audit") or []), project_id, rec["id"]))
            self._conn.commit()

    def approve_declass(self, project_id: str, dc_id: str, approver: str, rationale: str) -> dict:
        """人工批准降级：只允许 approve_declass（library）校验通过的人类审批人。返回持久化后的记录。"""
        from .library import approve_declass as _approve

        rec = self.get_declass(project_id, dc_id)
        if not rec:
            raise KeyError(f"找不到降级提案：{dc_id}")
        if rec.get("status") == "approved":
            return rec
        if rec.get("status") == "revoked":
            raise ValueError("已撤销的提案不能直接恢复；如需重新放行请重新生成提案并审批")
        updated = _approve(rec, approver, rationale)
        self._persist_declass(project_id, updated)
        return self.get_declass(project_id, dc_id) or updated

    def revoke_declass(self, project_id: str, dc_id: str, by: str, reason: str) -> dict:
        from .library import revoke_declass as _revoke

        if not str(by or "").strip() or not str(reason or "").strip():
            raise ValueError("撤销降级必须填写操作人与原因（写审计记录）")
        rec = self.get_declass(project_id, dc_id)
        if not rec:
            raise KeyError(f"找不到降级提案：{dc_id}")
        updated = _revoke(rec, by, reason)
        self._persist_declass(project_id, updated)
        return self.get_declass(project_id, dc_id) or updated

    # ------------------------------------------------------------------ 审计日志
    def add_audit(self, project_id: str | None, *, identity: str, action: str, ok: bool = True,
                  participant: str = "", args_hash: str = "", ignored_params: list | None = None,
                  refs: list | None = None, detail: str = "", latency_ms: float | None = None) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO audit_log(ts, project_id, identity, participant, action, args_hash, ok,
                   ignored_params_json, refs_json, detail, latency_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (now_iso(), project_id, identity, participant, action, args_hash, 1 if ok else 0,
                 _dumps(ignored_params or []), _dumps(refs or []), detail[:500], latency_ms))
            self._conn.commit()

    def list_audit(self, project_id: str | None = None, limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM audit_log"
        args: list = []
        if project_id:
            sql += " WHERE project_id=?"
            args.append(project_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ok"] = bool(d.get("ok"))
            d["ignored_params"] = _loads(d.pop("ignored_params_json", None), []) or []
            d["refs"] = _loads(d.pop("refs_json", None), []) or []
            out.append(d)
        return out
