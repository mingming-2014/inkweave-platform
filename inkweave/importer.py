"""人工导入资料来源（MVP-A）：CSV / JSON / Markdown(frontmatter) → 采集卡 → 证据卡 → 可查追溯链。

设计约束（对应设计文档 §6.1 / §12.1）：
- 导入只是「把人工整理好的题录/短引/摘要登记成采集卡」，不联网、不抓取、不调用模型；
- 未声明 privacy 的行按 amber 处理（不默认公开，也不默认 red）；red 行仍然只在本地流转；
- 引文超过单条内控阈值（300 字）只**提示**并进人工复核，不构成合法引用判断，也不自动拒收；
- 同 (title, locator) 幂等去重；无效行逐行报错，不半写。
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from .library import (
    RIGHTS, SOURCE_TYPES, can_use_as_evidence, format_gbt7714, quote_hash, rights_verdict,
)
from .protocol import make_message, validate_message

IMPORT_ORIGIN = "human-import"
PRIVACY_LEVELS = ("green", "amber", "red")
SOURCE_LEVELS = ("primary", "secondary", "tertiary")
QUOTE_WARN_CHARS = 300  # 与 QUOTE_POLICY.single_char_limit 一致；仅提示

_CSV_ALIASES = {
    "类型": "source_type", "来源类型": "source_type", "标题": "title", "题名": "title", "作者": "creator",
    "年份": "year", "出版者": "publisher", "出版社": "publisher", "版次": "edition", "定位": "locator",
    "出处": "locator", "链接": "url", "网址": "url", "引文": "quote", "摘要": "summary",
    "可信度": "credibility", "权利": "rights", "隐私": "privacy", "标签": "tags", "作品": "work_id",
}
_RIGHTS_ZH = {
    "公版": "public-domain", "开放许可": "open-license", "已授权": "licensed", "仅引用": "cite-only",
    "仅灵感": "inspiration-only", "禁用": "forbidden",
}
_PRIVACY_ZH = {"公开": "green", "内部": "amber", "保密": "red"}


# --------------------------------------------------------------------------- 解析
def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 `---` 包裹的简单 key: value frontmatter（支持列表 `[a, b]` 与多行 `- item`）。"""
    text = text.lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            end = i
            break
    if end is None:
        return {}, text
    meta: dict = {}
    key = None
    for raw in lines[1:end]:
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw.lstrip().startswith("- ") and key:
            meta.setdefault(key, [])
            if isinstance(meta[key], list):
                meta[key].append(raw.lstrip()[2:].strip().strip("\"'"))
            continue
        if ":" in raw:
            k, v = raw.split(":", 1)
            key = k.strip()
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                meta[key] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
            else:
                meta[key] = v.strip("\"'") if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v
    return meta, "\n".join(lines[end + 1:]).strip()


def parse_markdown_source(text: str) -> dict:
    meta, body = _parse_frontmatter(text)
    row = dict(meta)
    if body and not row.get("summary"):
        row["summary"] = " ".join(body.split())
    if not row.get("quote") and body and "quote" not in meta:
        m = re.search(r"(?:^|\n)>\s?(.+)", body)
        if m:
            row["quote"] = m.group(1).strip()
    return row


def _parse_csv_text(text: str) -> list[dict]:
    rows: list[dict] = []
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    for raw in reader:
        row = {}
        for k, v in raw.items():
            if k is None:
                continue
            key = (k or "").strip()
            key = _CSV_ALIASES.get(key, key)
            row[key] = (v or "").strip()
        if any(str(v).strip() for v in row.values()):
            rows.append(row)
    return rows


def _parse_json_text(text: str):
    data = json.loads(text)
    if isinstance(data, dict):
        if isinstance(data.get("sources"), list):
            return data["sources"]
        return [data]
    if isinstance(data, list):
        return data
    raise ValueError("JSON 导入文件必须是对象、对象数组或 {\"sources\": [...]}")


def parse_import_file(path: str | Path) -> list[dict]:
    """解析导入文件（.csv / .json / .md）或目录（目录内 *.md / *.csv / *.json 按文件名排序）。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"找不到导入文件：{p}")
    if p.is_dir():
        rows: list[dict] = []
        for child in sorted(p.iterdir()):
            if child.suffix.lower() in (".md", ".markdown", ".csv", ".json"):
                rows.extend(parse_import_file(child))
        return rows
    text = p.read_text(encoding="utf-8")
    suffix = p.suffix.lower()
    if suffix in (".md", ".markdown"):
        return [parse_markdown_source(text)]
    if suffix == ".csv":
        return _parse_csv_text(text)
    if suffix == ".json":
        return _parse_json_text(text)
    raise ValueError(f"不支持的导入文件类型：{p.suffix}（支持 .csv / .json / .md 或目录）")


# --------------------------------------------------------------------------- 规范化与校验
def _as_tags(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        out: dict = {}
        for item in value:
            s = str(item)
            if ":" in s or "：" in s:
                k, v = re.split(r"[:：]", s, maxsplit=1)
                out[k.strip()] = v.strip()
        return out
    if isinstance(value, str) and value.strip():
        s = value.strip()
        if s.startswith("{"):
            try:
                return json.loads(s)
            except Exception:
                return {}
        out = {}
        for part in re.split(r"[;；]", s):
            if ":" in part or "：" in part:
                k, v = re.split(r"[:：]", part, maxsplit=1)
                out[k.strip()] = v.strip()
        return out
    return {}


def normalize_import_row(row: dict, index: int | None = None) -> tuple[dict | None, list[str], list[str]]:
    """校验一行导入数据。返回 (card, errors, warnings)；有 errors 时 card 为 None。"""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(row, dict):
        return None, ["不是对象"], warnings
    r = {}
    for k, v in row.items():
        key = _CSV_ALIASES.get(str(k).strip(), str(k).strip())
        r[key] = v.strip() if isinstance(v, str) else v

    source_type = str(r.get("source_type") or "").strip()
    if not source_type:
        errors.append("缺少 source_type（来源类型）")
    elif source_type not in SOURCE_TYPES:
        errors.append(f"未知 source_type：{source_type}（可选：{'/'.join(SOURCE_TYPES)}）")

    title = str(r.get("title") or "").strip()
    if not title:
        errors.append("缺少 title（题名）")

    rights = str(r.get("rights") or "").strip()
    rights = _RIGHTS_ZH.get(rights, rights)
    if not rights:
        errors.append("缺少 rights（权利状态；未知来源请填 forbidden，不要留空）")
    elif rights not in RIGHTS:
        errors.append(f"未知 rights：{rights}（可选：{'/'.join(RIGHTS)}）")

    privacy = str(r.get("privacy") or "").strip()
    privacy = _PRIVACY_ZH.get(privacy, privacy)
    if privacy and privacy not in PRIVACY_LEVELS:
        errors.append(f"未知 privacy：{privacy}（green/amber/red）")
    if not privacy:
        privacy = "amber"  # 人工导入未声明级别 → 按内部材料处理（不默认公开）
        warnings.append("未声明 privacy，按 amber（内部）处理")

    cred_raw = r.get("credibility")
    credibility = 3
    if cred_raw not in (None, ""):
        try:
            credibility = int(float(str(cred_raw)))
            if not 0 <= credibility <= 5:
                errors.append("credibility 必须在 0–5")
        except Exception:
            errors.append(f"credibility 不是整数：{cred_raw}")

    source_level = str(r.get("source_level") or "secondary").strip() or "secondary"
    if source_level not in SOURCE_LEVELS:
        errors.append(f"未知 source_level：{source_level}（primary/secondary/tertiary）")

    ai_ingest = str(r.get("ai_ingest") or "no").strip().lower() or "no"
    if ai_ingest not in ("yes", "no", "partial", "per-license"):
        warnings.append(f"ai_ingest={ai_ingest} 非标准值，按 no 处理")
        ai_ingest = "no"

    quote = str(r.get("quote") or "").strip()
    summary = str(r.get("summary") or "").strip()
    if not quote and not summary:
        errors.append("quote 与 summary 不能同时为空（至少给出短引或摘要，否则无法核对）")
    if quote and len(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", quote)) > QUOTE_WARN_CHARS:
        warnings.append(f"引文超过单条内控阈值 {QUOTE_WARN_CHARS} 字：进人工复核（内部规则，不构成合法引用判断或安全港）")

    license_json = r.get("license_json") or r.get("license")
    if isinstance(license_json, str):
        s = license_json.strip()
        if s.startswith("{"):
            try:
                license_json = json.loads(s)
            except Exception:
                errors.append("license_json 不是合法 JSON")
                license_json = None
        elif not s:
            license_json = None
    if isinstance(license_json, dict) and rights in ("licensed", "open-license"):
        missing = [k for k in ("license_text", "scope") if not license_json.get(k)]
        if missing:
            warnings.append("授权记录缺字段 " + "/".join(missing) + "：该来源将标记 needs_human，不自动按可引用放行")
    if rights in ("licensed", "open-license") and not license_json:
        warnings.append("licensed/open-license 来源缺 license_json 授权记录：标记 needs_human，待人工核对")

    tags = _as_tags(r.get("tags"))
    for facet in ("topic", "form", "function", "genre", "era", "region"):
        if r.get(facet) and not tags.get(facet):
            tags[facet] = r[facet]

    if errors:
        return None, errors, warnings

    card = {
        "source_type": source_type, "title": title, "creator": str(r.get("creator") or "").strip(),
        "year": str(r.get("year") or "").strip(), "publisher": str(r.get("publisher") or "").strip(),
        "edition": str(r.get("edition") or "").strip(), "locator": str(r.get("locator") or "").strip(),
        "url": str(r.get("url") or "").strip(), "quote": quote, "summary": summary,
        "source_level": source_level, "credibility": credibility, "rights": rights,
        "ai_ingest": "no" if privacy == "red" else ai_ingest, "privacy": privacy,
        "tags": tags, "status": str(r.get("status") or "collected").strip() or "collected",
        "origin": IMPORT_ORIGIN, "rights_verdict": rights_verdict(rights),
        "work_id": str(r.get("work_id") or "").strip() or None,
    }
    if license_json:
        card["license_json"] = license_json
    card["citation"] = str(r.get("citation") or "").strip() or format_gbt7714(card)
    return card, errors, warnings


# --------------------------------------------------------------------------- 入库
def import_sources(store, project_id: str, rows: list[dict], *, actor: str = "human",
                   origin: str = IMPORT_ORIGIN, task_id: str | None = None, post: bool = True) -> dict:
    """把导入行登记为采集卡。幂等：同 (title, locator) 返回已存在卡并计入 duplicates。"""
    existing = {(c.get("title") or "", c.get("locator") or ""): c["id"]
                for c in store.list_sources(project_id, include_forbidden=True)}
    added: list[str] = []
    duplicates: list[str] = []
    invalid: list[dict] = []
    warnings: list[dict] = []
    added_red = 0
    forbidden_ids: list[str] = []
    for i, row in enumerate(rows or [], start=1):
        card, errors, warns = normalize_import_row(row, i)
        label = str((row or {}).get("title") or (row or {}).get("标题") or f"第 {i} 行") if isinstance(row, dict) else f"第 {i} 行"
        if errors:
            invalid.append({"row": i, "title": label, "errors": errors})
            continue
        for w in warns:
            warnings.append({"row": i, "title": label, "warning": w})
        key = (card["title"], card.get("locator") or "")
        if key in existing:
            duplicates.append(existing[key])
            continue
        saved = store.add_source(project_id, card, task_id=task_id)
        existing[key] = saved["id"]
        added.append(saved["id"])
        if saved.get("privacy") == "red":
            added_red += 1
        if saved.get("rights") == "forbidden":
            forbidden_ids.append(saved["id"])

    seq = None
    if added and post:
        priv = "red" if added_red else "green"
        msg = make_message(
            project_id, actor or "human", "source.registered",
            f"人工导入：入库 {len(added)} 张采集卡（{'、'.join(added)}）；重复 {len(duplicates)} 张，无效 {len(invalid)} 行"
            + (f"；其中 red {added_red} 张" if added_red else ""),
            to=["director", "human"], thread_id="th_library", task_id=task_id,
            payload={"source_ids": added, "duplicates": duplicates, "invalid_rows": len(invalid),
                     "red": added_red, "forbidden": forbidden_ids, "origin": origin},
            privacy=priv)
        problems = validate_message(msg)
        if problems:
            raise ValueError("导入消息不合法：" + "; ".join(problems))
        seq = store.post_message(msg).get("seq")
    return {"added": added, "duplicates": duplicates, "invalid": invalid, "warnings": warnings,
            "red": added_red, "forbidden": forbidden_ids, "message_seq": seq,
            "valid_rows": len(rows or []) - len(invalid)}


# --------------------------------------------------------------------------- 证据卡与追溯链
def _max_evidence_no(evidence_ids) -> int:
    nums = [int(m.group(1)) for eid in evidence_ids if (m := re.fullmatch(r"E(\d+)", str(eid)))]
    return max(nums) if nums else 0


def evidence_from_cards(cards: list[dict], existing_ids=()) -> tuple[list[dict], list[dict]]:
    """为人工导入的采集卡派证据卡（仅限可引用来源）。

    返回 (evidence, skipped)。evidence 的 id 接在现有 E# 之后（E11、E12…），字段与流程内证据卡一致，
    可直接进入大纲 evidence_refs、正文 [E#] 与参考文献表。
    """
    n = _max_evidence_no(existing_ids)
    out: list[dict] = []
    skipped: list[dict] = []
    for c in cards or []:
        if not can_use_as_evidence(c):
            skipped.append({"source_id": c.get("id"), "title": c.get("title"),
                            "reason": "权利不允许作为证据引用（forbidden / inspiration-only）"})
            continue
        if not (c.get("quote") or c.get("summary")):
            skipped.append({"source_id": c.get("id"), "title": c.get("title"), "reason": "缺引文与摘要"})
            continue
        n += 1
        claim = (c.get("summary") or c.get("title") or "").strip()
        ev = {
            "id": f"E{n}", "source_key": c.get("work_id") or c.get("title") or c.get("id"),
            "source_id": c["id"], "title": c.get("title", ""), "claim": claim,
            "form": "quote" if c.get("quote") else "claim",
            "quote": c.get("quote", ""), "locator": c.get("locator", ""),
            "privacy": c.get("privacy", "green"),
            "citation": c.get("citation") or format_gbt7714(c),
            "origin": c.get("origin") or IMPORT_ORIGIN, "source_type": c.get("source_type"),
            "rights": c.get("rights"),
        }
        if ev["quote"]:
            ev["quote_hash"] = quote_hash(ev["quote"])
        out.append(ev)
    return out, skipped


def _split_sections(md: str) -> list[tuple[str, str]]:
    """按 `## ` 二级标题切分 Markdown，返回 [(heading, body)]（ignore 代码块）。"""
    parts: list[tuple[str, str]] = []
    cur_h, cur_b = "", []
    for line in (md or "").splitlines():
        if line.startswith("## "):
            if cur_h or cur_b:
                parts.append((cur_h, "\n".join(cur_b)))
            cur_h, cur_b = line[3:].strip(), []
        else:
            cur_b.append(line)
    if cur_h or cur_b:
        parts.append((cur_h, "\n".join(cur_b)))
    return parts


def build_trace(final_md: str, sections: list[dict], evidence: list[dict],
                sources: list[dict]) -> dict:
    """构建「正文 [E#] → 证据卡 → 采集卡（题录/定位/权利/引文哈希）」的逐条追溯表。"""
    ev_by_id = {e.get("id"): e for e in evidence or []}
    src_by_id = {s.get("id"): s for s in sources or []}
    sec_ids = [s.get("id") for s in sections or []]
    parts = _split_sections(final_md or "")
    # 终稿的二级标题：第 1 个通常是「先说结论/正文节」；按出现顺序与大纲节 id 对齐（超出部分记为 front_matter）
    rows: list[dict] = []
    seen_order: list[str] = []
    unresolved: list[str] = []
    sec_cites: dict[str, list[str]] = {}
    for idx, (heading, body) in enumerate(parts):
        sid = sec_ids[idx] if idx < len(sec_ids) else "front_matter"
        ids = re.findall(r"\[(E\d+)\]", body or "")
        ids = list(dict.fromkeys(ids))
        if ids:
            sec_cites.setdefault(sid, [])
        for eid in ids:
            if eid not in seen_order:
                seen_order.append(eid)
            if sid not in sec_cites.get(sid, []):
                sec_cites.setdefault(sid, []).append(eid)
            ev = ev_by_id.get(eid)
            if not ev:
                if eid not in unresolved:
                    unresolved.append(eid)
                continue
            src = src_by_id.get(ev.get("source_id"), {})
            rows.append({
                "section_id": sid, "section_heading": heading[:40], "evidence_id": eid,
                "claim": (ev.get("claim") or "")[:120], "quote": (ev.get("quote") or "")[:120],
                "form": ev.get("form"), "source_id": ev.get("source_id"), "source_title": src.get("title") or ev.get("title"),
                "source_type": src.get("source_type") or ev.get("source_type"),
                "origin": src.get("origin") or ev.get("origin"),
                "locator": src.get("locator") or ev.get("locator") or "", "url": src.get("url") or "",
                "rights": src.get("rights"), "privacy": ev.get("privacy", src.get("privacy", "green")),
                "citation": ev.get("citation"), "quote_hash": ev.get("quote_hash"),
                "work_id": src.get("work_id"),
            })
    cited = set(seen_order)
    # 没有二级标题的终稿（极端情况）：全文扫一遍
    if not parts:
        for eid in dict.fromkeys(re.findall(r"\[(E\d+)\]", final_md or "")):
            cited.add(eid)
            if eid not in ev_by_id and eid not in unresolved:
                unresolved.append(eid)
    uncited = [e.get("id") for e in evidence or [] if e.get("id") not in cited]
    no_cite_secs = [sid for sid in sec_ids if not sec_cites.get(sid)]
    source_ids = list(dict.fromkeys(r["source_id"] for r in rows if r.get("source_id")))
    return {
        "chain": "sources（采集卡）→ evidence（证据卡）→ 正文 [E#] → 章节 → 参考文献",
        "cited_count": len(cited), "rows_count": len(rows),
        "rows": rows, "unresolved": unresolved, "uncited_evidence": uncited,
        "sections_without_citation": no_cite_secs, "source_ids": source_ids,
        "note": "本表由终稿文本与证据表/采集卡机械核对生成；mock 模式下来源为占位数据。",
    }
