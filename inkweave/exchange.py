"""统一交换 schema（novel-asset-exchange/v1）：InkWeave ↔ hebi 资料资产互通。

设计原则：
- 交换包是纯 JSON，只含 green/amber 资产；red 一律拒绝出域（导出过滤、导入拒收）。
- 三类记录：source_card（采集卡/来源素材）、evidence（证据卡）、fact（事实台账，仅 hebi 导出，
  InkWeave 不导入——事实确认只能由人类在 hebi 前端裁决）。
- 不可映射字段显式降级并记 warnings，不静默丢字段；原生字段快照存 extra，支持无损回读。
- 幂等：采集卡按 (title, locator)（复用 add_source）；证据按 exchange_id（内容指纹）；
  hebi 侧按 note 中的 exchange 标记查重（见 mcp-server/exchange.js）。
"""
from __future__ import annotations

import hashlib
import json

from .importer import evidence_from_cards, import_sources
from .library import RIGHTS, SOURCE_TYPES, can_use_as_evidence, rights_verdict
from .protocol import make_message, now_iso, validate_message

SCHEMA = "novel-asset-exchange/v1"
RECORD_KINDS = ("source_card", "evidence", "fact")
PRIVACY_LEVELS = ("green", "amber", "red")

# hebi fw_evidence.source_type ↔ InkWeave SOURCE_TYPES（有损处记警告）
_HEBI_TO_INK_TYPE = {
    "book": "professional_book", "web": "web", "script": "film_tv",
    "doc": "internal", "interview": "internal", "note": "internal",
}
_INK_TO_HEBI_TYPE = {
    "professional_book": "book", "local_gazetteer": "book",
    "novel": "doc", "newspaper": "doc", "magazine": "doc",
    "film_tv": "script", "forum": "web", "web": "web", "internal": "note",
}
# hebi 可信度字母 ↔ InkWeave C0–C5（hebi 前端实际恒写 B）
_LETTER_TO_INT = {"A": 5, "B": 4, "C": 3, "D": 2}
_INT_TO_LETTER = {5: "A", 4: "B", 3: "C", 2: "D", 1: "D", 0: "D"}
# hebi relation（支持/反驳/部分支持/背景）：交换包原样保留；InkWeave 无对应列，存 extra。


def exchange_id(kind: str, payload: dict) -> str:
    """内容指纹（去重键）：对规范化字段做 sha256 前 16 位。"""
    base = {
        "kind": kind,
        "title": str(payload.get("title") or ""),
        "quote": str(payload.get("quote") or ""),
        "locator": str(payload.get("locator") or ""),
        "claim": str(payload.get("claim") or payload.get("summary") or ""),
    }
    blob = json.dumps(base, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def credibility_to_int(value) -> tuple[int, list[str]]:
    """hebi 字母可信度 → InkWeave C0–C5。未知值按 3（C）并警告。"""
    warns: list[str] = []
    if value is None or str(value).strip() == "":
        return 3, warns
    if isinstance(value, int) and not isinstance(value, bool):
        return max(0, min(5, value)), warns
    letter = str(value or "").strip().upper()
    if letter in _LETTER_TO_INT:
        return _LETTER_TO_INT[letter], warns
    warns.append(f"可信度「{value}」无法映射，按 C3 处理")
    return 3, warns


def credibility_to_letter(value) -> str:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return str(value or "B").strip().upper()[:1] or "B"
    return _INT_TO_LETTER.get(max(0, min(5, n)), "D")


def source_type_to_ink(value) -> tuple[str, list[str]]:
    v = str(value or "").strip()
    if v in SOURCE_TYPES:
        return v, []
    if v in _HEBI_TO_INK_TYPE:
        mapped = _HEBI_TO_INK_TYPE[v]
        warns = [] if v == "book" or v == "web" else [f"来源类型「{v}」近似映射为 {mapped}（hebi→InkWeave 有损）"]
        return mapped, warns
    return "internal", [f"未知来源类型「{value}」，按 internal 处理"]


def source_type_to_hebi(value) -> tuple[str, list[str]]:
    v = str(value or "").strip()
    if v in _INK_TO_HEBI_TYPE:
        mapped = _INK_TO_HEBI_TYPE[v]
        warns = [] if v in ("professional_book", "web") else [f"来源类型「{v}」近似映射为 {mapped}（InkWeave→hebi 有损）"]
        return mapped, warns
    return "doc", [f"未知来源类型「{value}」，按 doc 处理"]


def _privacy(value, default: str = "green") -> str:
    v = str(value or "").strip().lower()
    return v if v in PRIVACY_LEVELS else default


def _record(kind: str, native: dict, *, platform: str, project_id: str,
            title: str, quote: str = "", locator: str = "", claim: str = "",
            source_type_native: str = "", credibility_native=None,
            rights=None, relation=None, privacy: str = "green", extra: dict | None = None,
            warnings: list | None = None) -> dict:
    norm_type, w1 = source_type_to_ink(source_type_native) if source_type_native else ("internal", [])
    cred, w2 = credibility_to_int(credibility_native)
    warns = list(warnings or []) + w1 + w2
    payload = {
        "kind": kind, "title": title, "quote": quote, "locator": locator,
        "claim": claim or title, "source_type": source_type_native or norm_type,
        "source_type_norm": norm_type, "credibility": cred,
        "credibility_native": credibility_native if credibility_native is not None else cred,
        "rights": rights, "relation": relation, "privacy": privacy,
        "creator": native.get("creator") or "", "year": native.get("year") or "",
        "publisher": native.get("publisher") or "", "url": native.get("url") or "",
        "citation": native.get("citation") or "", "tags": native.get("tags") or {},
        "summary": native.get("summary") or claim or title,
        "extra": dict(extra or {}),
        "provenance": {"platform": platform, "project_id": project_id,
                       "native_id": native.get("id") or "", "exported_at": now_iso()},
        "warnings": warns,
    }
    payload["exchange_id"] = exchange_id(kind, payload)
    return payload


def make_envelope(records: list, *, platform: str, project_id: str, identity: str = "",
                  warnings: list | None = None) -> dict:
    return {"schema": SCHEMA, "exported_at": now_iso(),
            "exporter": {"platform": platform, "project_id": project_id, "identity": identity},
            "records": records, "warnings": list(warnings or [])}


# --------------------------------------------------------------------------- 导出
def export_inkweave(store, project_id: str, *, identity: str = "cloud",
                    include_facts: bool = False) -> dict:
    """InkWeave → 交换包。红线：red 资产一律不出域（任何身份都过滤）；cloud 身份连 amber 也不可见。"""
    ceiling_red = identity == "local"
    records: list[dict] = []
    warnings: list[str] = []
    skipped_red = 0
    skipped_ceiling = 0
    for c in store.list_sources(project_id, include_forbidden=True):
        if c.get("privacy") == "red":
            skipped_red += 1
            continue
        if not ceiling_red and c.get("privacy") == "amber":
            skipped_ceiling += 1
            continue
        rec = _record("source_card", c, platform="inkweave", project_id=project_id,
                      title=c.get("title") or "", quote=c.get("quote") or "",
                      locator=c.get("locator") or "", claim=c.get("summary") or "",
                      source_type_native=c.get("source_type") or "",
                      credibility_native=c.get("credibility"),
                      rights=c.get("rights"), privacy=c.get("privacy") or "green",
                      extra={k: c.get(k) for k in ("edition", "source_level", "ai_ingest",
                                                   "origin", "work_id", "status", "license_json") if c.get(k)})
        records.append(rec)
    # 证据产物（research/evidence 最新版）
    for a in store.list_artifacts(project_id, "research", latest_only=True):
        if a["name"] != "evidence":
            continue
        if a.get("privacy") == "red":
            skipped_red += 1
            break
        content = (store.get_artifact(a["ref"]) or {}).get("content")
        try:
            evs = json.loads(content) if isinstance(content, str) else content
        except Exception:
            evs = []
        if not isinstance(evs, list):
            evs = []
        for ev in evs:
            if not isinstance(ev, dict):
                continue
            if ev.get("privacy") == "red":
                skipped_red += 1
                continue
            if not ceiling_red and ev.get("privacy") == "amber":
                skipped_ceiling += 1
                continue
            src = store.get_source(project_id, ev.get("source_id") or "") or {}
            rec = _record("evidence", ev, platform="inkweave", project_id=project_id,
                          title=ev.get("title") or "", quote=ev.get("quote") or "",
                          locator=ev.get("locator") or "", claim=ev.get("claim") or "",
                          source_type_native=ev.get("source_type") or src.get("source_type") or "",
                          credibility_native=src.get("credibility"),
                          rights=ev.get("rights") or src.get("rights"),
                          privacy=ev.get("privacy") or "green",
                          extra={"form": ev.get("form"), "source_key": ev.get("source_key"),
                                 "quote_hash": ev.get("quote_hash"), "paraphrase": ev.get("paraphrase"),
                                 "artifact_ref": a["ref"],
                                 "source": {k: src.get(k) for k in ("creator", "year", "publisher", "url",
                                                                    "citation", "tags", "summary") if src.get(k)}})
            records.append(rec)
        break
    if skipped_red or skipped_ceiling:
        parts = []
        if skipped_red:
            parts.append(f"red 保密资产 {skipped_red} 条一律不出域")
        if skipped_ceiling:
            parts.append(f"身份 {identity} 不可见的 amber 受限资产 {skipped_ceiling} 条一并过滤")
        warnings.append("；".join(parts))
    if include_facts:
        warnings.append("InkWeave 无事实台账，fact 记录仅 hebi 可导出")
    return make_envelope(records, platform="inkweave", project_id=project_id,
                         identity=identity, warnings=warnings)


# --------------------------------------------------------------------------- 导入 InkWeave
def _record_to_row(rec: dict) -> dict:
    """交换记录 → import_sources 行（中文别名由 normalize_import_row 兼容，这里用英文键）。"""
    extra = rec.get("extra") or {}
    src = extra.get("source") or {}
    row = {
        "source_type": rec.get("source_type_norm") or rec.get("source_type") or "internal",
        "title": rec.get("title") or "",
        "creator": rec.get("creator") or src.get("creator") or "",
        "year": rec.get("year") or src.get("year") or "",
        "publisher": rec.get("publisher") or src.get("publisher") or "",
        "locator": rec.get("locator") or "",
        "url": rec.get("url") or src.get("url") or "",
        "quote": rec.get("quote") or "",
        "summary": rec.get("summary") or rec.get("claim") or "",
        "credibility": rec.get("credibility"),
        "rights": rec.get("rights") or "forbidden",
        "privacy": _privacy(rec.get("privacy")),
        "tags": rec.get("tags") or src.get("tags") or {},
        "citation": rec.get("citation") or src.get("citation") or "",
        "origin": f"exchange:{(rec.get('provenance') or {}).get('platform') or 'unknown'}",
    }
    for k in ("edition", "source_level", "ai_ingest", "work_id", "license_json"):
        if extra.get(k) is not None:
            row[k] = extra[k]
    return row


def import_into_inkweave(store, project_id: str, envelope: dict, *, actor: str = "mcp-exchange",
                         identity: str = "cloud", derive_evidence: bool = True) -> dict:
    """交换包 → InkWeave。source_card/evidence 入采集卡（幂等）；可引证据再派证据卡。

    红线：red 记录拒收（任何身份）；fact 拒收（事实台账不进 InkWeave）；
    cloud 身份导入 amber 允许（amber 非 red，_deny_red_write 同语义）。
    """
    if not isinstance(envelope, dict) or envelope.get("schema") != SCHEMA:
        raise ValueError(f"不是有效的交换包：schema 应为 {SCHEMA}")
    records = envelope.get("records") or []
    if not isinstance(records, list):
        raise ValueError("交换包 records 必须是数组")
    rows: list[dict] = []
    rejected: list[dict] = []
    warnings: list[str] = list(envelope.get("warnings") or [])
    ev_candidates: list[dict] = []
    for i, rec in enumerate(records, start=1):
        if not isinstance(rec, dict):
            rejected.append({"row": i, "reason": "记录不是对象"})
            continue
        kind = rec.get("kind")
        title = rec.get("title") or f"第 {i} 条"
        if kind == "fact":
            rejected.append({"row": i, "title": title,
                             "reason": "fact 是 hebi 事实台账：事实确认仅人类裁决，不导入 InkWeave"})
            continue
        if kind not in ("source_card", "evidence"):
            rejected.append({"row": i, "title": title, "reason": f"未知记录类型：{kind}"})
            continue
        priv = _privacy(rec.get("privacy"))
        if priv == "red":
            rejected.append({"row": i, "title": title, "reason": "red 保密资产拒绝跨平台导入（不出域红线）"})
            continue
        if not rec.get("rights"):
            warnings.append(f"「{title}」未声明权利，按 forbidden 入库（人工确认前不得派证据）")
        row = _record_to_row(rec)
        rows.append(row)
        if kind == "evidence" and derive_evidence:
            ev_candidates.append({"row": row, "exchange_id": rec.get("exchange_id") or ""})
    result = import_sources(store, project_id, rows, actor=actor,
                            origin=f"exchange:{(envelope.get('exporter') or {}).get('platform') or 'unknown'}")
    # 证据派生：仅对新增且可引用的 evidence 记录；已存在同 exchange_id 证据则跳过（幂等）
    derived: list[str] = []
    ev_skipped: list[dict] = []
    if ev_candidates:
        existing: list = []
        parent_ref = None
        for a in store.list_artifacts(project_id, "research", latest_only=True):
            if a["name"] == "evidence":
                parent_ref = a["ref"]
                content = (store.get_artifact(a["ref"]) or {}).get("content")
                try:
                    existing = json.loads(content) if isinstance(content, str) else (content or [])
                except Exception:
                    existing = []
                break
        if not isinstance(existing, list):
            existing = []
        have_ids = {e.get("exchange_id") for e in existing if isinstance(e, dict) and e.get("exchange_id")}
        by_key = {(c.get("title") or "", c.get("locator") or ""): c
                  for c in store.list_sources(project_id, include_forbidden=True)}
        new_cards: list[dict] = []
        for cand in ev_candidates:
            row = cand["row"]
            if cand["exchange_id"] and cand["exchange_id"] in have_ids:
                ev_skipped.append({"title": row.get("title"), "reason": "同 exchange_id 证据已存在（幂等）"})
                continue
            card = by_key.get((row.get("title") or "", row.get("locator") or ""))
            if not card:
                ev_skipped.append({"title": row.get("title"), "reason": "采集卡未入库（无效行）"})
                continue
            if not can_use_as_evidence(card):
                ev_skipped.append({"title": row.get("title"),
                                   "reason": "权利不允许作为证据引用（forbidden / inspiration-only）"})
                continue
            work = dict(card)
            work["exchange_id"] = cand["exchange_id"]
            new_cards.append(work)
        if new_cards:
            ev_new, skipped = evidence_from_cards(new_cards, [e.get("id") for e in existing])
            xid_by_source = {c.get("id"): c.get("exchange_id") or "" for c in new_cards}
            for ev in ev_new:
                ev["exchange_id"] = xid_by_source.get(ev.get("source_id"), "")
            ev_skipped.extend(skipped)
            if ev_new:
                merged = existing + ev_new
                has_red = any(e.get("privacy") == "red" for e in merged)
                pub = store.publish_artifact(
                    project_id, "research", "evidence", merged, actor,
                    parent_ref=parent_ref, privacy="red" if has_red else "green",
                    summary=f"证据表：{len(merged)} 条（交换导入 {len(ev_new)} 条）",
                    provenance={"via": "exchange", "identity": identity, "ts": now_iso(),
                                "schema": SCHEMA})
                msg = make_message(
                    project_id, actor, "artifact.published",
                    f"交换导入证据 {len(ev_new)} 条（{'、'.join(e['id'] for e in ev_new)}）",
                    to=["director"], thread_id="th_library", artifact_refs=[pub["ref"]],
                    payload={"evidence_ids": [e["id"] for e in ev_new], "via": "exchange", "schema": SCHEMA},
                    privacy="red" if has_red else "green")
                problems = validate_message(msg)
                if problems:
                    raise ValueError("交换导入消息不合法：" + "; ".join(problems))
                seq = store.post_message(msg).get("seq")
                derived = [e["id"] for e in ev_new]
                result["evidence_ref"] = pub["ref"]
                result["evidence_seq"] = seq
    result.update({"derived_evidence": derived, "evidence_skipped": ev_skipped,
                   "rejected": rejected, "exchange_warnings": warnings,
                   "schema": SCHEMA,
                   "message": f"交换导入完成：采集卡新增 {len(result['added'])}、重复 {len(result['duplicates'])}、"
                              f"无效 {len(result['invalid'])}；证据派生 {len(derived)}；拒收 {len(rejected)}"})
    return result


# --------------------------------------------------------------------------- hebi 侧辅助（供 mcp-server/exchange.js 对齐语义）
def record_to_hebi_asset(rec: dict) -> dict:
    """交换记录 → hebi fw_assets 文本素材的字段建议（JS 侧同构实现；此处供测试与文档对齐）。

    hebi 无 rights/privacy 列：权利与隐私以文本标记嵌入 note/caption，包内 JSON 保留全量字段。
    """
    if rec.get("kind") not in ("source_card", "evidence"):
        raise ValueError("hebi 仅接收 source_card / evidence（fact 不跨平台写入）")
    if _privacy(rec.get("privacy")) == "red":
        raise ValueError("red 保密资产拒绝导入 hebi（云端共享，不出域红线）")
    rights = rec.get("rights") or "forbidden"
    relation = rec.get("relation") or ("背景" if rights == "inspiration-only" else "支持")
    if rights == "forbidden":
        relation = "背景"
    body = {
        "schema": SCHEMA, "record": rec,
        "hebi_hint": {"source_type": source_type_to_hebi(rec.get("source_type") or rec.get("source_type_norm"))[0],
                      "relation": relation, "credibility": credibility_to_letter(rec.get("credibility")),
                      "rights": rights},
    }
    content = json.dumps(body, ensure_ascii=False, indent=2)
    title = rec.get("title") or "未命名来源"
    caption = f"[交换导入] {title}｜权利:{rights}｜隐私:{_privacy(rec.get('privacy'))}"
    return {"kind": "text", "name": f"exchange-{rec.get('exchange_id') or exchange_id(rec['kind'], rec)}",
            "content": content, "note": f"exchange:{rec.get('exchange_id') or ''}",
            "caption": caption, "mime": "application/json", "ext": "json"}


def hebi_evidence_to_record(row: dict, project_id: str) -> dict:
    """hebi fw_evidence 行 → 交换 evidence 记录（JS 侧同构；字段双名兼容 excerpt/quote）。"""
    quote = row.get("excerpt") or row.get("quote") or ""
    return _record("evidence", row, platform="hebi", project_id=project_id,
                   title=row.get("title") or "", quote=quote,
                   locator=row.get("locator") or "", claim=row.get("summary") or row.get("title") or "",
                   source_type_native=row.get("source_type") or "",
                   credibility_native=row.get("credibility"),
                   rights=None, relation=row.get("relation"),
                   privacy="green",
                   extra={"content_hash": row.get("content_hash"), "source_date": row.get("source_date"),
                          "status": row.get("status")},
                   warnings=["hebi 无权利字段：rights=null，导入 InkWeave 按 forbidden 待人工确认",
                             "hebi 无隐私字段：按 green 处理（云端共享资产默认公开）"])


def hebi_fact_to_record(row: dict, project_id: str) -> dict:
    """hebi fw_facts 行 → 交换 fact 记录（仅导出参考，InkWeave 拒收）。"""
    attrs = row.get("attrs_json") or row.get("attrs") or {}
    claim = attrs.get("text") if isinstance(attrs, dict) else str(attrs)
    return _record("fact", row, platform="hebi", project_id=project_id,
                   title=row.get("name") or "", claim=claim or row.get("name") or "",
                   locator=row.get("story_time") or "",
                   source_type_native="note", credibility_native=None,
                   privacy="green",
                   extra={"type": row.get("type"), "status": row.get("status"),
                          "epistemic_scope": row.get("epistemic_scope"), "rule": row.get("rule"),
                          "rationale": row.get("rationale"), "version": row.get("version")},
                   warnings=["fact 为 hebi 事实台账：仅供人工参考，任何平台不得自动写入事实"])


def hebi_asset_to_record(row: dict, project_id: str) -> dict | None:
    """hebi fw_assets 文本素材 → 交换记录。note 含 exchange 标记且 preview 可还原 JSON 时还原原记录。"""
    note = str(row.get("note") or "")
    if not note.startswith("exchange:"):
        return None
    preview = str(row.get("preview") or "")
    if preview.startswith("data:"):
        import base64
        try:
            raw = base64.b64decode(preview.split(",", 1)[1]).decode("utf-8")
            body = json.loads(raw)
            rec = body.get("record")
            if isinstance(rec, dict) and rec.get("kind") in RECORD_KINDS:
                rec = dict(rec)
                rec["provenance"] = dict(rec.get("provenance") or {})
                rec["provenance"]["reimported_via"] = "hebi-asset"
                return rec
        except Exception:
            pass
    return _record("source_card", row, platform="hebi", project_id=project_id,
                   title=row.get("name") or "", claim=row.get("caption") or "",
                   source_type_native="note", credibility_native=None,
                   rights=None, privacy="green",
                   extra={"checksum": row.get("checksum"), "kind": row.get("kind")},
                   warnings=["素材内容无法还原为结构化记录，按 note 摘要导出"])
