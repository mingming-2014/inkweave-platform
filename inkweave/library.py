"""资料库（Library）领域逻辑：来源类型、权利裁定、GB/T 7714 引用、分类与复核、冲突、参考文献、合规检查、mock 卡片。

设计对应 docs/多模型协同写作平台设计方案.md 第 6 章：
  S1 采（采集卡 S#）→ S2 思（灵感卡 I#）→ S3 理（source_map）→ S4 类（tags + 置信度）→ S5 范（引用 + 权利）

mock 模式下的卡片内容是占位示例（mock://），只用于验证数据模型与流程，不代表真实来源。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime

# --------------------------------------------------------------------------- 枚举与标签
SOURCE_TYPES = {
    "novel": "小说",
    "film_tv": "影视",
    "forum": "论坛",
    "newspaper": "报纸",
    "magazine": "杂志",
    "local_gazetteer": "地方志",
    "professional_book": "专业书",
    "web": "网络",
    "internal": "内部资料",
}

RIGHTS = {
    "public-domain": "公版",
    "open-license": "开放许可",
    "licensed": "已获授权",
    "cite-only": "仅可短引",
    "inspiration-only": "仅灵感（学方法不引原文）",
    "forbidden": "禁用",
}

SOURCE_LEVEL = {"primary": "一手", "secondary": "二手", "tertiary": "三手"}

INSPIRATION_KINDS = {
    "structure": "结构",
    "motif": "母题",
    "character": "人物",
    "scene": "场景",
    "voice": "语体",
    "device": "手法",
    "question": "设问",
    "anti_cliche": "反套路",
}

TAG_FACETS = ("topic", "form", "genre", "era", "region", "function")

# 权利 → 允许的用法（quote 引用原文 / adapt 改编 / ai_ingest 送云端模型读原文）
_RIGHTS_VERDICTS = {
    "public-domain":    {"quote": "allowed", "adapt": "allowed",     "ai_ingest": "allowed"},
    "open-license":     {"quote": "allowed", "adapt": "per-license", "ai_ingest": "per-license"},
    "licensed":         {"quote": "allowed", "adapt": "per-license", "ai_ingest": "per-license"},
    "cite-only":        {"quote": "allowed", "adapt": "denied",      "ai_ingest": "denied"},
    "inspiration-only": {"quote": "denied",  "adapt": "method-only", "ai_ingest": "denied"},
    "forbidden":        {"quote": "denied",  "adapt": "denied",      "ai_ingest": "denied"},
}

# 题材陈词滥调（反套路清单；正文一律不用，评审在 originality 维度检查）
BANNED_WORDS = ("颠覆", "神器", "遥遥领先", "炸裂", "赋能", "降本增效", "弯道超车", "数字员工", "全员 AI")

# 正文末尾的 AI 生成内容标识（对照《人工智能生成合成内容标识办法》的显式标识要求）
# 注意：具体标识文案按发布主体、内容类型、渠道与属地配置，法务确认前均为占位模板（status=pending_legal_review）。
AI_LABEL_TEXT = (
    "**AI 生成内容标识**：本文由多模型协同写作系统 InkWeave（合笔）辅助生成，经人工编辑与审核。"
    "协作参与方：WorkBuddy（主编台）、DeepSeek Harness（主笔）、AnythingLLM 本地模型（本地知识官与保密章节执笔）。"
    "生成时间与完整协作记录见随附《协作复盘报告》与 manifest.json。"
)

AI_LABEL_CHANNELS = {
    "default": {"label": "默认模板（待法务确认）", "status": "pending_legal_review", "text": AI_LABEL_TEXT},
    "internal": {
        "label": "内网 / 内刊（待法务确认）", "status": "pending_legal_review",
        "text": "**AI 生成内容标识**：本文由多模型协同写作系统 InkWeave（合笔）辅助生成并经人工编辑审核，仅限内部发布；"
                "完整协作记录见随附《协作复盘报告》。",
    },
    "public_account": {
        "label": "公众号 / 公开渠道（待法务确认）", "status": "pending_legal_review",
        "text": "**AI 生成内容标识**：本文在写作过程中使用了 AI 辅助（多模型协同写作系统 InkWeave），经人工编辑与审核。"
                "协作参与方与生成记录见随附《协作复盘报告》与 manifest.json。",
    },
}


def ai_label_for(channel: str = "default") -> dict:
    """按发布渠道取 AI 标识模板。模板本身是配置项，不是法律结论；未配置渠道回落默认模板。"""
    ch = AI_LABEL_CHANNELS.get(channel) or AI_LABEL_CHANNELS["default"]
    return {"channel": channel if channel in AI_LABEL_CHANNELS else "default",
            "channel_label": ch["label"], "status": ch["status"], "text": ch["text"],
            "note": "显式标识文案按发布主体、内容类型、渠道与属地配置；法务确认前不视为合规结论。"}


# --------------------------------------------------------------------------- 引文内部控制阈值（非法律结论）
# 单条 ≤300 字只是内部风险控制阈值，不构成合法引用判断、合理使用认定或安全港；
# 拆成多张卡仍可能累计超量，故同时按 单条 / 作品 / 权利人 / 项目 四个维度记账。
# 所有数值均为「待校准假设」，需按体裁、用途、渠道以真实样本与法务意见校准（见设计文档 §6.6 / §12.2）。
QUOTE_POLICY = {
    "single_char_limit": 300,
    "work_char_limit": 600,
    "holder_char_limit": 900,
    "project_char_limit": 3000,
    "calibration": "uncalibrated_hypothesis",
    "note": "内部控制阈值，不构成合法引用判断或安全港；超阈值须人工/法务复核，必要时取得授权或改写。",
}

# 隐私降级（declassification）：字段白名单 + 实体/PII 扫描 + 人工审批 + 可撤销
DECLASS_WHITELIST = ("source_type", "topic", "form", "function")
DECLASS_SCAN_FIELDS = ("title", "summary", "quote")
_PII_PATTERNS = (
    ("机构/单位名称", r"[\u4e00-\u9fa5A-Za-z0-9]{1,10}(?:机械厂|厂|公司|集团|委员会|管区|局|医院|学校|银行|研究院|事务所)"),
    ("金额/时长/比例", r"\d+(?:\.\d+)?\s*(?:万元|亿元|元|%|个月|天|小时)"),
    ("人名", r"[\u4e00-\u9fa5]某某"),
    ("内部文号/条款/文件名", r"(?:E\d+|《[^》]{2,20}》|第\s*[0-9一二三四五六七八九十]+\s*条|纪要|规程|细则)"),
)
_AGENT_APPROVERS = {"deepseek-harness", "workbuddy", "anythingllm", "director", "mcp", "agent", "model", "system"}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def declass_scan(text: str) -> list[dict]:
    """重识别风险扫描：在拟出域文本中找机构名、金额/时长/比例、人名、内部文号等敏感实体。"""
    findings: list[dict] = []
    for kind, pat in _PII_PATTERNS:
        for m in re.finditer(pat, text or ""):
            sample = m.group(0)
            if not any(f["kind"] == kind and sample in f["sample"] for f in findings):
                findings.append({"kind": kind, "sample": sample[:24]})
    return findings


def declass_proposal(card: dict, now: str | None = None) -> dict:
    """为一张 red 卡生成降级提案：只允许白名单字段最小出域，且必须人工审批（Agent 不能自批）。

    提案永不自动生效：即使扫描未命中，也保持 pending_human 状态（auto_eligible 仅作参考）。
    """
    tags = card.get("tags") or {}
    brief: dict = {"source_type": card.get("source_type")}
    for k in ("topic", "form"):
        if tags.get(k):
            brief[k] = tags[k]
    if isinstance(tags.get("function"), list):
        brief["function"] = "、".join(str(x) for x in tags["function"])
    card_text = " ".join(str(card.get(k) or "") for k in DECLASS_SCAN_FIELDS)
    findings = declass_scan(card_text)
    brief_findings = declass_scan(json.dumps(brief, ensure_ascii=False))
    return {
        "id": f"DC-{card.get('id')}", "source_id": card.get("id"), "status": "pending_human",
        "brief": brief,
        "whitelist": list(DECLASS_WHITELIST),
        "findings": findings, "brief_findings": brief_findings,
        "auto_eligible": (not findings) and (not brief_findings) and card.get("privacy") == "red",
        "requires_human": True, "requested_by": "director", "created_at": now or _now(),
        "policy": "red 派生默认继承最高敏感级直到显式降级；降级=字段白名单+实体扫描+人工审批+审计，可撤销；"
                  "模型摘要或改写隐私标签不能替代审批。",
    }


def approve_declass(proposal: dict, approver: str, rationale: str, now: str | None = None) -> dict:
    """人工审批降级提案。审批人必须是人类身份（不能是任何模型/Agent 标识）。"""
    if not str(approver or "").strip() or approver.strip().lower() in _AGENT_APPROVERS:
        raise ValueError("隐私降级必须由人工作出：审批人不能是模型/Agent/系统标识")
    if not str(rationale or "").strip():
        raise ValueError("隐私降级审批必须填写理由（写审计记录）")
    if proposal.get("brief_findings"):
        raise ValueError("提案字段仍命中敏感实体，不能批准：" + "、".join(f["kind"] for f in proposal["brief_findings"]))
    rec = dict(proposal)
    rec.update({"status": "approved", "approved_by": approver, "rationale": rationale,
                "approved_at": now or _now(), "revocable": True})
    rec["audit"] = list(proposal.get("audit") or []) + [
        {"ts": rec["approved_at"], "by": approver, "action": "approved", "rationale": rationale}]
    return rec


def revoke_declass(record: dict, by: str, reason: str, now: str | None = None) -> dict:
    """撤销已批准的降级（例如发现可重识别或用途变化）。"""
    rec = dict(record)
    rec.update({"status": "revoked", "revoked_by": by, "revoked_at": now or _now(), "revoke_reason": reason})
    rec["audit"] = list(record.get("audit") or []) + [
        {"ts": rec["revoked_at"], "by": by, "action": "revoked", "rationale": reason}]
    return rec


def _quote_chars(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", text or ""))


def quote_ledger(cards: list[dict], policy: dict | None = None) -> dict:
    """引文台账：按 单条 / 作品 / 权利人 / 项目 累计引文字数，并对照内部控制阈值标出超限项。"""
    pol = {**QUOTE_POLICY, **(policy or {})}
    by_source: dict[str, int] = {}
    by_work: defaultdict[str, int] = defaultdict(int)
    by_holder: defaultdict[str, int] = defaultdict(int)
    violations: list[dict] = []
    for c in cards or []:
        n = _quote_chars(c.get("quote") or "")
        if not n:
            continue
        sid = c.get("id") or "?"
        by_source[sid] = n
        by_work[c.get("work_id") or c.get("title") or sid] += n
        by_holder[c.get("creator") or c.get("publisher") or "未知"] += n
        if n > pol["single_char_limit"]:
            violations.append({"type": "single", "source_id": sid, "chars": n, "limit": pol["single_char_limit"]})
    for work, n in by_work.items():
        if n > pol["work_char_limit"]:
            violations.append({"type": "work", "work": work, "chars": n, "limit": pol["work_char_limit"]})
    for holder, n in by_holder.items():
        if n > pol["holder_char_limit"]:
            violations.append({"type": "holder", "holder": holder, "chars": n, "limit": pol["holder_char_limit"]})
    total = sum(by_source.values())
    if total > pol["project_char_limit"]:
        violations.append({"type": "project", "chars": total, "limit": pol["project_char_limit"]})
    return {
        "by_source": by_source, "by_work": dict(by_work), "by_rights_holder": dict(by_holder),
        "project_chars": total, "violations": violations,
        "thresholds": {k: pol[k] for k in ("single_char_limit", "work_char_limit", "holder_char_limit", "project_char_limit")},
        "policy": {"calibration": pol.get("calibration"), "note": pol.get("note")},
    }

# --------------------------------------------------------------------------- 来源标识（mock 语境下把证据绑定到采集卡）
_KEY_PATTERNS = (
    ("public-case-review", "web_case"),
    ("scenario-observation", "web_scenario"),
    ("unknown-repost", "forbidden_web"),
    ("blog/overclaim", "blog_overclaim"),
    ("forum/", "forum"),
    ("mag/", "magazine"),
    ("county-news/", "county_news"),
    ("news/", "newspaper"),
    ("novel/", "novel"),
    ("film/", "film"),
    ("book/", "book"),
    ("gazetteer/", "gazetteer"),
    ("interview-", "interview"),
    ("content-policy", "policy"),
)

# 证据编号 → 来源卡（key）。E3/E4/E6 同出杂志特稿，E5/E7 同出专业书，E9/E10 同出内部规范。
EVIDENCE_SOURCE_KEY = {
    "E1": "web_case", "E2": "web_scenario", "E3": "magazine", "E4": "magazine",
    "E5": "book", "E6": "magazine", "E7": "book",
    "E8": "interview", "E9": "policy", "E10": "policy",
}
EVIDENCE_FORM = {
    "E1": "claim", "E2": "data", "E3": "claim", "E4": "claim", "E5": "claim",
    "E6": "claim", "E7": "claim", "E8": "quote", "E9": "claim", "E10": "technique",
}


def source_key(card: dict) -> str:
    """从 URL 推断来源卡的稳定逻辑键（仅 mock 占位数据用；真实数据用 source_id）。"""
    url = card.get("url") or ""
    for pat, key in _KEY_PATTERNS:
        if pat in url:
            return key
    return url or "unknown"


def rights_verdict(rights: str) -> dict:
    return dict(_RIGHTS_VERDICTS.get(rights, _RIGHTS_VERDICTS["forbidden"]))


def can_use_as_evidence(source: dict | None) -> bool:
    """只有「可引用」的来源才能派证据卡进正文；inspiration-only / forbidden 一律不行。"""
    if not source:
        return False
    v = rights_verdict(source.get("rights", "forbidden"))
    return v["quote"] == "allowed"


# --------------------------------------------------------------------------- GB/T 7714-2015 格式化
def _first_page(locator: str) -> str:
    m = re.search(r"第\s*(\d+)\s*页", locator or "")
    if m:
        return m.group(1)
    m = re.search(r":\s*(\d+)\s*[-–]\s*(\d+)", locator or "")
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    return ""


def format_gbt7714(src: dict, accessed: str = "2026-12-20") -> str:
    """按 GB/T 7714-2015 顺序编码制生成引用串（mock 级实现：覆盖常见类型，细节需 M2 用 CSL 引擎替换）。"""
    t = src.get("source_type", "web")
    creator = (src.get("creator") or "佚名").strip()
    title = (src.get("title") or "无题").strip()
    year = str(src.get("year") or "")
    publisher = (src.get("publisher") or "").strip()
    locator = src.get("locator") or ""
    url = src.get("url") or ""

    if t in ("local_gazetteer", "professional_book", "novel"):
        pub = ", ".join(x for x in (publisher, year) if x)
        page = _first_page(locator)
        tail = f": {page}" if page else ""
        return f"{creator}. {title}[M]. {pub}{tail}.".replace(". .", ".")
    if t == "magazine":
        pages = _first_page(locator)
        tail = f": {pages}" if pages else ""
        source_title = publisher or "期刊"
        return f"{creator}. {title}[J]. {source_title}, {year}{tail}."
    if t == "newspaper":
        pub = publisher or "报纸"
        return f"{creator}. {title}[N]. {pub}, {year}."
    if t == "film_tv":
        pub = ", ".join(x for x in (publisher, year) if x)
        return f"{creator}. {title}[Z]. {pub}."
    # web / forum / internal 以电子资源处理
    pub = f"({year})" if year else ""
    return f"{creator}. {title}[EB/OL]. {pub}[{accessed}]. {url}."


def quote_hash(quote: str) -> str:
    return hashlib.sha1((quote or "").encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- 证据绑定
def bind_evidence(evidence: list[dict]) -> list[dict]:
    """给证据卡补 source_key / form / quote_hash（S1 采集阶段由采集方调用）。"""
    out = []
    for e in evidence or []:
        e = dict(e)
        key = e.get("source_key") or EVIDENCE_SOURCE_KEY.get(e.get("id"), "")
        if key:
            e["source_key"] = key
        e.setdefault("form", EVIDENCE_FORM.get(e.get("id"), "claim"))
        if e.get("quote"):
            e["quote_hash"] = quote_hash(e["quote"])
        out.append(e)
    return out


def bind_sources(evidence: list[dict], cards: list[dict]) -> tuple[list[dict], list[dict]]:
    """把证据卡绑定到已入库的采集卡：回填 source_id / privacy / citation / locator。

    禁止来源（forbidden）、仅灵感来源（inspiration-only）与找不到卡片的证据一律剔除并返回 dropped。
    """
    by_key: dict[str, dict] = {}
    for c in sorted(cards, key=lambda x: int("".join(ch for ch in str(x.get("id", "")) if ch.isdigit()) or 0)):
        by_key.setdefault(source_key(c), c)
    out: list[dict] = []
    dropped: list[dict] = []
    for e in evidence or []:
        e = dict(e)
        c = by_key.get(e.get("source_key", ""))
        if not c or not can_use_as_evidence(c):
            dropped.append({"id": e.get("id"), "title": e.get("title"),
                            "reason": "来源卡缺失或权利不允许引用（forbidden / inspiration-only）"})
            continue
        e["source_id"] = c["id"]
        e["privacy"] = c.get("privacy", "green")
        e["citation"] = c.get("citation") or format_gbt7714(c)
        e["locator"] = c.get("locator") or e.get("locator") or ""
        out.append(e)
    return out, dropped


def enrich_evidence(evidence: list[dict], sources_by_id: dict[str, dict]) -> list[dict]:
    out = []
    for e in evidence or []:
        e = dict(e)
        src = sources_by_id.get(e.get("source_id", ""))
        if src:
            e["citation"] = src.get("citation") or format_gbt7714(src)
            e.setdefault("locator", src.get("locator", ""))
        out.append(e)
    return out


# --------------------------------------------------------------------------- 整理（S3 的确定性部分）
def build_source_map(sources: list[dict]) -> dict:
    """素材地图：类型/权利/隐私/可信度分布、去重簇、时间线、覆盖缺口。"""
    by_type = Counter(s.get("source_type", "") for s in sources)
    by_rights = Counter(s.get("rights", "") for s in sources)
    by_privacy = Counter(s.get("privacy", "green") for s in sources)
    creds = [int(s.get("credibility") or 0) for s in sources]

    # 近重去重：标题归一后相同 → 同簇（真实实现应加 shingle/embedding）
    clusters: dict[str, list[str]] = defaultdict(list)
    for s in sources:
        key = re.sub(r"[\s《》（）()：:·\-—]", "", s.get("title", "")).lower()
        clusters[key].append(s["id"])
    dup_clusters = [ids for ids in clusters.values() if len(ids) > 1]

    timeline = sorted(
        [{"year": str(s.get("year") or ""), "id": s["id"], "title": s.get("title", ""),
          "source_type": s.get("source_type", "")}
         for s in sources if s.get("year")],
        key=lambda x: x["year"])

    # 覆盖缺口：约定 8 类外部来源；内部资料不计入外部覆盖
    expected = [k for k in SOURCE_TYPES if k != "internal"]
    gaps = [f"缺少「{SOURCE_TYPES[k]}」类来源" for k in expected if by_type.get(k, 0) == 0]
    if by_type.get("forum", 0) < 1:
        gaps.append("缺少论坛/一线语料（听不到反方与真实细节）")

    return {
        "total": len(sources),
        "by_type": dict(by_type),
        "type_coverage": f"{sum(1 for k in expected if by_type.get(k, 0) > 0)}/{len(expected)}",
        "by_rights": dict(by_rights),
        "by_privacy": dict(by_privacy),
        "credibility_avg": round(sum(creds) / len(creds), 2) if creds else 0.0,
        "credibility_hist": dict(sorted(Counter(creds).items())),
        "primary_or_secondary": sum(1 for s in sources if s.get("source_level") in ("primary", "secondary")),
        "duplicate_clusters": dup_clusters,
        "timeline": timeline,
        "gaps": gaps,
        "forbidden": [s["id"] for s in sources if s.get("rights") == "forbidden"],
    }


# --------------------------------------------------------------------------- 分类（S4）与本地复核
def classify_cards(cards: list[dict], local: bool = False) -> list[dict]:
    """分类学家（dsh）或本地模型的确定性 mock：为每张卡产出受控标签与置信度。

    - 常规卡 0.90–0.95；
    - 论坛语料（三手、有偏）0.71、杂志特稿（观点/案例多标签歧义）0.70 → 进入本地盲复核；
    - 禁用卡 0.40 且直接剔除，不进入复核。
    本地模型分类（red 卡）置信度 0.88 起。
    """
    out = []
    for c in cards:
        tags = dict(c.get("tags") or {})
        t = c.get("source_type")
        if c.get("rights") == "forbidden":
            conf = 0.40
        elif local:
            h = int(hashlib.sha1((c.get("title") or "").encode("utf-8")).hexdigest()[:6], 16)
            conf = round(0.88 + (h % 6) / 100.0, 2)
        elif t == "forum":
            conf = 0.71
        elif t == "magazine":
            conf = 0.70
        else:
            h = int(hashlib.sha1((c.get("title") or "").encode("utf-8")).hexdigest()[:6], 16)
            conf = round(0.90 + (h % 6) / 100.0, 2)
        tags["confidence"] = conf
        tags.setdefault("primary", (tags.get("function") or ["背景"])[0])
        out.append({"source_id": c["id"], "title": c.get("title", ""), "source_type": t,
                    "tags": tags, "confidence": conf})
    return out


def recheck_cards(low: list[dict]) -> list[dict]:
    """本地模型对低置信云卡做盲复核（只看卡片摘要与初判，不看作答模型）。

    - 论坛语料：一致，置信度抬到 0.86；
    - 杂志特稿：对「是否承担结构参考用途」有分歧 → 保留初判并转人工抽检队列。
    """
    out = []
    for a in low or []:
        sid = a.get("source_id")
        t = a.get("source_type")
        tags = dict(a.get("tags") or {})
        if t == "forum":
            tags["confidence"] = 0.86
            out.append({"source_id": sid, "agree": True, "tags": tags, "confidence": 0.86,
                        "note": "一线语料，标签一致（形态=语料，用途=语料/反例）"})
        elif t == "magazine":
            local_tags = dict(tags)
            local_tags["function"] = ["论据", "背景"]
            local_tags["primary"] = "论据"
            local_tags["confidence"] = 0.66
            out.append({"source_id": sid, "agree": False, "tags": local_tags, "confidence": 0.66,
                        "note": "对“是否承担结构参考用途”存在分歧：初判含 structure，复核判为论据/背景 → 转人工抽检"})
        else:
            conf = min(0.9, round(float(tags.get("confidence") or 0.7) + 0.12, 2))
            tags["confidence"] = conf
            out.append({"source_id": sid, "agree": True, "tags": tags, "confidence": conf, "note": "复核一致"})
    return out


# --------------------------------------------------------------------------- 规范（S5）：引用、权利、冲突
_CONFLICT = {
    "id": "C1",
    "claim_a": "多数企业试点停留在单点试用，未进入核心业务流程",
    "key_a": "newspaper",
    "claim_b": "某公司“已全员用 AI 写周报，效率翻倍”",
    "key_b": "blog_overclaim",
    "likely_reason": "样本偏差与利益相关：单一公司自述、带推广口吻，与报纸报道及公开案例综述的样本范围不同",
    "resolution": "pending",
    "suggestion": "正文不以该帖作现状论据；如需提及，须与报纸/综述并列并注明“单一案例、未经验证”",
}


def build_conflicts(cards: list[dict]) -> list[dict]:
    by_key = {source_key(c): c for c in cards}
    a, b = by_key.get(_CONFLICT["key_a"]), by_key.get(_CONFLICT["key_b"])
    if not (a and b):
        return []
    return [{
        "id": _CONFLICT["id"], "claim_a": _CONFLICT["claim_a"], "source_a": a["id"], "title_a": a["title"],
        "claim_b": _CONFLICT["claim_b"], "source_b": b["id"], "title_b": b["title"],
        "likely_reason": _CONFLICT["likely_reason"], "resolution": _CONFLICT["resolution"],
        "suggestion": _CONFLICT["suggestion"], "resolved_by": None,
    }]


def normalize_card(card: dict) -> dict:
    """规范单卡：GB/T 7714 引用串、权利裁定、缺项与风险提示。"""
    rights = card.get("rights", "forbidden")
    verdict = rights_verdict(rights)
    issues: list[str] = []
    citation = format_gbt7714(card)
    if rights == "forbidden":
        issues.append("来源不明/被排除：禁止进上下文包、禁止作证据（状态→rejected）")
    if rights == "inspiration-only":
        issues.append("仅灵感：只可学方法，正文不得引用原文（不得派证据卡）")
    if not (card.get("locator") or "").strip():
        issues.append("缺定位（locator）：不允许编造，标记 needs_human")
    if card.get("source_type") in ("newspaper", "magazine") and _first_page(card.get("locator", "")) == "" \
            and card.get("source_type") == "magazine":
        issues.append("期刊缺页码：引文页码留空，标记 needs_human")
    if int(card.get("credibility") or 0) <= 1 and rights != "forbidden":
        issues.append("可信度 C1（线索级）：不得单独支撑关键数字，须回溯原始来源")
    return {"source_id": card["id"], "citation": citation, "rights_verdict": verdict, "issues": issues}


def build_catalog(cards: list[dict], evidence: list[dict], conflicts: list[dict],
                  classification: dict | None = None) -> dict:
    """规范包 library/catalog：引用串、权利裁定、冲突登记、证据—来源对照、质检指标。"""
    refs = [{"source_id": c["id"], "source_type": c.get("source_type"), "title": c.get("title"),
             "citation": c.get("citation") or format_gbt7714(c), "rights": c.get("rights"),
             "rights_verdict": c.get("rights_verdict") or rights_verdict(c.get("rights", "forbidden")),
             "locator": c.get("locator", ""), "status": c.get("status")}
            for c in cards]
    ev_refs = [{"id": e.get("id"), "source_id": e.get("source_id"), "form": e.get("form"),
                "citation": e.get("citation"), "privacy": e.get("privacy")} for e in evidence]
    return {
        "references": refs,
        "evidence_refs": ev_refs,
        "conflicts": conflicts,
        "rights_summary": dict(Counter(c.get("rights", "") for c in cards)),
        "forbidden": [c["id"] for c in cards if c.get("rights") == "forbidden"],
        "inspiration_only": [c["id"] for c in cards if c.get("rights") == "inspiration-only"],
        "classification": classification or {},
        "style": {"banned_words": list(BANNED_WORDS)},
        "quote_policy": {"thresholds": {k: QUOTE_POLICY[k] for k in (
            "single_char_limit", "work_char_limit", "holder_char_limit", "project_char_limit")},
            "calibration": QUOTE_POLICY["calibration"], "note": QUOTE_POLICY["note"]},
        "quote_ledger": {k: v for k, v in quote_ledger(cards).items() if k not in ("by_work", "by_rights_holder")},
    }


# --------------------------------------------------------------------------- 参考文献与合规
def build_references_md(article: str, evidence: list[dict]) -> tuple[str, list[dict]]:
    """按正文首次出现顺序生成参考文献表（GB/T 7714-2015 顺序编码制）；同一来源合并编号。"""
    by_id = {e.get("id"): e for e in evidence or []}
    order: list[str] = []
    for eid in re.findall(r"\[(E\d+)\]", article or ""):
        if eid not in order:
            order.append(eid)
    entries: list[dict] = []
    key_to_no: dict[str, int] = {}
    for eid in order:
        e = by_id.get(eid)
        if not e:
            continue
        key = e.get("source_id") or e.get("citation") or e.get("title") or eid
        if key not in key_to_no:
            key_to_no[key] = len(entries) + 1
            entries.append({"no": len(entries) + 1, "source_id": e.get("source_id"),
                            "citation": e.get("citation") or e.get("source") or e.get("title"),
                            "evidence_ids": []})
        entries[key_to_no[key] - 1]["evidence_ids"].append(eid)
    lines = ["## 参考文献", ""]
    for ent in entries:
        lines.append(f"[{ent['no']}] {ent['citation']}（对应正文 {'、'.join(ent['evidence_ids'])}）")
    if not entries:
        lines.append("（正文未使用外部证据引用）")
    return "\n".join(lines), entries


def _ngrams(text: str, n: int = 8) -> set[str]:
    t = re.sub(r"[\s，。；：、“”‘’！？（）()《》\[\]0-9A-Za-z]", "", text or "")
    return {t[i:i + n] for i in range(max(0, len(t) - n + 1))}


def overlap_ratio(article: str, quote: str, n: int = 8) -> float:
    """反抄袭粗检：成稿与某段来源原文的 n-gram 重合率（占来源片段的比例）。"""
    q = _ngrams(quote, n)
    if not q or not article:
        return 0.0
    a = _ngrams(article, n)
    return round(len(q & a) / len(q), 3)


def compliance_checks(article: str, glossary: list[dict], evidence: list[dict],
                      cards: list[dict], banned_words: tuple[str, ...] | list[str] | None = None) -> dict:
    """发布前合规检查（本地规则引擎）：术语、禁用词、引用编号、权利、参考文献、原创性信号、引文内控、AI 标识。

    边界：通过 ≠ 版权合法或原创性已核实。禁止词/引用/权利/参考文献/引文内控/AI 标识 是硬检查；
    8-gram 原创性只作风险信号（advisory），高信号进入 review_required 由人复核。
    """
    article = article or ""
    banned = list(banned_words or BANNED_WORDS)
    by_id = {e.get("id"): e for e in evidence or []}
    by_sid = {c.get("id"): c for c in cards or []}
    cited = []
    for eid in re.findall(r"\[(E\d+)\]", article):
        if eid not in cited:
            cited.append(eid)
    checks: list[dict] = []

    # 1 术语一致
    gloss = [f"{g['term']}→{g['zh']}" for g in glossary or []]
    gloss_ok = ("智能体（Agent）" in article) or ("Agent" not in article)
    checks.append({"rule": "术语表：英文术语首次出现给出中文对照（如 智能体（Agent））", "passed": gloss_ok,
                   "note": "已按术语表统一" if gloss_ok else "出现未加中文对照的英文术语"})

    # 2 禁用词 / 营销腔
    hits = [w for w in banned if w in article]
    checks.append({"rule": "文风：不得出现营销化禁用词（" + " / ".join(banned[:5]) + " 等）", "passed": not hits,
                   "note": "未检出禁用词" if not hits else "检出：" + "、".join(hits)})

    # 3 引用编号可解析
    unknown = [eid for eid in cited if eid not in by_id]
    checks.append({"rule": "引用：正文 [E#] 均存在于证据表", "passed": not unknown,
                   "note": f"正文引用 {len(cited)} 处 / {len(cited) - len(unknown)} 条证据可解析" +
                           ("" if not unknown else "；未知：" + "、".join(unknown))})

    # 4 引用权利
    bad_rights = []
    for eid in cited:
        e = by_id.get(eid) or {}
        c = by_sid.get(e.get("source_id")) or {}
        if not can_use_as_evidence(c):
            bad_rights.append(eid)
    checks.append({"rule": "权利：被引证据的来源卡允许引用（非 forbidden / inspiration-only）", "passed": not bad_rights,
                   "note": "全部可引" if not bad_rights else "违规引用：" + "、".join(bad_rights)})

    # 5 参考文献与正文一一对应
    refs_block = article.split("## 参考文献", 1)[1] if "## 参考文献" in article else ""
    missing_ref = [eid for eid in cited if eid not in refs_block]
    checks.append({"rule": "参考文献：按 GB/T 7714-2015 生成，并与正文引用一一对应", "passed": bool(cited) and not missing_ref,
                   "note": f"{len(cited)} 条正文引用均出现在参考文献表" if (cited and not missing_ref)
                           else ("缺参考文献" if not cited else "缺：" + "、".join(missing_ref))})

    # 6 原创性风险信号（advisory：只提示复核，不是合规结论，也不构成原创保证）
    insp = [c for c in cards or [] if c.get("rights") == "inspiration-only"]
    worst, worst_id = 0.0, None
    for c in insp:
        r = overlap_ratio(article, c.get("quote") or "", 8)
        if r > worst:
            worst, worst_id = r, c.get("id")
    signal = "high" if worst > 0.12 else ("medium" if worst > 0.06 else "low")
    review_required: list[str] = []
    if signal != "low":
        review_required.append(f"原创性复核（8-gram 信号={signal}，最高重合 {worst * 100:.1f}%" + (f"，{worst_id}）" if worst_id else "）"))
    checks.append({"rule": "原创性风险信号（8-gram 重合，仅提示、非合规结论）：与 inspiration-only 来源原文的重合率",
                   "passed": True, "advisory": True, "signal": signal,
                   "note": (f"信号 {signal}：最高重合 {worst * 100:.1f}%" + (f"（{worst_id}）" if worst_id else "")
                            + "；8-gram 对短文、跨语言、语义改写与结构相似不敏感，命中只触发人工复核")
                           if worst > 0 else "未检出与灵感来源原文的 8-gram 重合（低信号，不等于原创性已核实）"})

    # 7 引文台账（内部控制阈值；不是法律判断，超限阻断自动放行）
    ledger = quote_ledger(cards or [])
    q_over = ledger["violations"]
    checks.append({"rule": "引文：单条 ≤ 300 字、累计引文不超内部控制阈值（内部规则，不构成合法引用判断或安全港）",
                   "passed": not q_over,
                   "note": (f"单条最长 {max(ledger['by_source'].values() or [0])} 字；项目累计 {ledger['project_chars']} 字，"
                            f"阈值 单条 {ledger['thresholds']['single_char_limit']} / 作品 {ledger['thresholds']['work_char_limit']}"
                            f" / 权利人 {ledger['thresholds']['holder_char_limit']} / 项目 {ledger['thresholds']['project_char_limit']}（待校准假设）")
                           if not q_over else "超限：" + "；".join(f"{v['type']} {v['chars']}>{v['limit']}" for v in q_over)})
    if q_over:
        review_required.append("引文超内部控制阈值：需人工/法务复核，或取得授权、缩短引文、改写转述")

    # 8 AI 标识（按渠道配置的模板；模板本身待法务确认）
    has_label = "AI 生成内容标识" in article
    checks.append({"rule": "标识：按渠道配置的显式 AI 生成标识已写入（渠道模板，待法务确认）", "passed": has_label,
                   "note": "文末已附 AI 生成内容标识与协作参与方" if has_label else "缺少 AI 生成内容标识"})

    passed = all(c["passed"] for c in checks if not c.get("advisory"))
    return {"passed": passed, "checks": checks, "review_required": review_required,
            "quote_ledger": {"project_chars": ledger["project_chars"], "violations": q_over,
                             "thresholds": ledger["thresholds"], "policy_calibration": ledger["policy"]["calibration"]},
            "stats": {"cited": len(cited), "references": len(re.findall(r"^\[\d+\]", refs_block, flags=re.M)),
                      "banned_hits": len(hits), "max_overlap": worst, "originality_signal": signal}}


# --------------------------------------------------------------------------- mock 数据（仅演示）
_TOPIC = "企业如何落地 AI Agent：从试点到规模化"


def _is_default(topic: str | None) -> bool:
    return (topic or _TOPIC) == _TOPIC


def _mk(st, title, creator, year, publisher, locator, url, quote, summary, level, cred, rights, privacy, tags,
        edition="") -> dict:
    return {"source_type": st, "title": title, "creator": creator, "year": year, "publisher": publisher,
            "edition": edition, "locator": locator, "url": url, "quote": quote, "summary": summary,
            "source_level": level, "credibility": cred, "rights": rights,
            "ai_ingest": "no" if privacy == "red" else "yes", "privacy": privacy, "tags": tags}


def _default_cards() -> dict[str, list[dict]]:
    return {
        "workbuddy": [
            _mk("web", "公开案例综述：企业智能体试点观察（演示占位）", "行业观察汇编", "2025", "公开网络", "第 2 节",
                "mock://web/public-case-review", "多数试点停留在单点试用，未进入核心业务流程。",
                "公开案例显示：试点多停在单点试用，未进入核心业务流程。", "secondary", 3, "cite-only", "green",
                {"topic": "智能体落地", "form": "观点", "function": ["论据", "背景"]}),
            _mk("web", "场景分布观察：客服、营销文案与知识检索最集中（演示占位）", "行业观察汇编", "2025", "公开网络",
                "表 1", "mock://web/scenario-observation",
                "客服、营销文案与内部知识检索是当前落地最集中的三类场景。",
                "公开数据观察：落地集中在客服、营销文案、内部知识检索三类场景。", "secondary", 3, "cite-only", "green",
                {"topic": "智能体落地", "form": "数据", "function": ["论据", "背景"]}),
            _mk("newspaper", "试点为何停在演示阶段", "张某某", "2025", "示例日报", "2025-11-03(05)",
                "mock://news/demo-1103", "一家企业的负责人说，演示时人人都说好，一到真实流程就没人愿意改工序。",
                "报纸深度报道：试点停在演示，卡在没人愿意改真实工序。", "secondary", 4, "cite-only", "green",
                {"topic": "智能体落地", "form": "案例", "function": ["论据", "细节"]}),
            _mk("magazine", "从演示到生产：智能体落地的三道坎", "李某某", "2026", "示例管理评论", "2026(3): 45-52",
                "mock://mag/2026-3", "把成本从单次调用价格换算到单任务完成成本，是扩张前必须补的一课。",
                "杂志特稿：数据口径、责任人、单任务成本是规模化的三道坎。", "secondary", 4, "cite-only", "green",
                {"topic": "智能体落地", "form": "观点", "function": ["论据", "结构参考"]}),
            _mk("forum", "一线实施者聊智能体：最难的是口径和责任人", "匿名网友（已脱敏）", "2026", "示例行业论坛",
                "帖子 #4821, 3 楼", "mock://forum/4821", "系统不难用，难的是每天多填两张表，还没人认这个数。",
                "论坛一线讨论：负担在填表与口径，不在模型能力。", "tertiary", 2, "cite-only", "green",
                {"topic": "智能体落地", "form": "语料", "function": ["语料", "反例"]}),
            _mk("newspaper", "县域工厂里的“数字师傅”", "赵某某", "2026", "示例县报", "2026-06-18(02)",
                "mock://county-news/0618",
                "老周在这个车间干了二十八年，如今他每天上班的第一件事，是给新来的“数字师傅”对一遍昨天的数。",
                "县报特写：从一位老师傅与系统的日常配合写起，给正文提供时间锚点与细节。", "secondary", 3, "cite-only",
                "green", {"topic": "智能体落地", "form": "场景", "function": ["细节", "背景"]}),
            _mk("web", "某公司称“全员用 AI 写周报，效率翻倍”", "某科技博主", "2026", "个人博客", "2026-10-02 推文",
                "mock://blog/overclaim", "我们公司已经全员用 AI 写周报，效率翻倍，还没上车的都该着急了。",
                "个人博客宣称全员使用、效率翻倍；与行业报道相左，样本单一、带推广口吻，仅作线索并登记冲突。",
                "tertiary", 1, "cite-only", "green",
                {"topic": "智能体落地", "form": "观点", "function": ["反例", "线索"]}),
            _mk("web", "匿名转载：AI 落地十大法则（来源不明）", "不详", "2026", "未知转载站", "无",
                "mock://web/unknown-repost", "", "来源不明、疑似拼凑的营销汇编，按禁用来源处理。",
                "tertiary", 0, "forbidden", "green", {"topic": "智能体落地", "form": "观点", "function": []}),
        ],
        "deepseek-harness": [
            _mk("novel", "《示例小说》拆书笔记：三线并置的写法", "佚名（公版）", "1920", "公版", "拆书笔记 第 2 页",
                "mock://novel/reading-notes", "三条时间线交替推进，让读者在对照里自己看见变化。",
                "公版小说的结构技法：三线并置（只学方法，不引原文）。", "secondary", 3, "inspiration-only", "green",
                {"topic": "叙事技法", "form": "技法", "genre": "小说", "function": ["结构参考"]}),
            _mk("film_tv", "纪录片《示例工厂》拉片笔记：问题—尝试—复盘", "拉片笔记（演示占位）", "2024",
                "影视资料（仅笔记）", "00:12:30–00:18:10", "mock://film/notes",
                "第二幕先给一次失败，再让老师傅说出真正的门槛。",
                "影视拉片：问题—尝试—复盘的三段式，可用于正文的叙事骨架。", "secondary", 3, "inspiration-only",
                "green", {"topic": "叙事结构", "form": "技法", "genre": "纪录片", "function": ["结构参考"]}),
            _mk("professional_book", "《智能体系统工程（示例）》", "王某某", "2025", "北京: 示例科技出版社",
                "第 4 章, 第 112 页", "mock://book/agent-se",
                "先把智能体当作流程中的一个岗位，写清输入、输出与验收，再讨论模型选型。",
                "专业书：把智能体当作流程岗位，先定边界与验收标准。", "secondary", 4, "cite-only", "green",
                {"topic": "智能体落地", "form": "观点", "genre": "专业书", "function": ["论据", "结构参考"]}),
        ],
        "anythingllm": [
            _mk("local_gazetteer", "《示例县工业志·机械卷》", "示例县地方志编纂委员会", "1998", "内部印行",
                "机械卷·企业技改, 第 208 页", "mock://gazetteer/demo/jixie/208",
                "1996 年，县机械厂引进首条数控线，因操作与维护规程未同步，停机一月有余。",
                "县志记载：设备先进而规程滞后，曾导致停产一月。可作历史细节。", "secondary", 4, "cite-only", "red",
                {"topic": "地方工业史", "form": "场景", "era": "1990s", "region": "示例县", "function": ["细节", "背景"]},
                edition="1998 年点校本"),
            _mk("internal", "脱敏客户访谈纪要：某制造企业 12 周试点", "项目组", "2026", "内部资料",
                "纪要 03, 第 2 段", "mock://kb/interview-03", "工人说：系统不难用，难的是每天要多填两张表。",
                "客户访谈：一线更在意少填表、少切换系统，而不是模型参数规模。", "primary", 4, "licensed", "red",
                {"topic": "一线使用", "form": "引语", "function": ["论据", "细节"]}),
            _mk("internal", "内部《内容发布规范》与术语表", "内容委员会", "2026", "内部资料",
                "发布规范 第 1 节 / 术语表第 2 条", "mock://kb/content-policy",
                "对外稿件中的案例数据必须来自可追溯的访谈或公开来源，并标注口径。",
                "内部规范：案例数据须可追溯并标口径；英文术语首次出现给中文对照。", "primary", 4, "licensed", "red",
                {"topic": "内容规范", "form": "观点", "function": ["论据"]}),
        ],
    }


def _generic_cards(t: str) -> dict[str, list[dict]]:
    """任意主题的占位采集卡：结构与默认主题一致（八类外部来源 + 内部资料 + 禁用卡 + 冲突卡）。"""
    return {
        "workbuddy": [
            _mk("web", f"公开资料综述：{t}", "行业观察汇编", "2025", "公开网络", "第 2 节",
                "mock://web/public-case-review", f"围绕“{t}”的公开讨论很多，但可复核的一手材料有限。",
                f"公开资料显示：围绕“{t}”的讨论多、可复核的一手材料少。", "secondary", 3, "cite-only", "green",
                {"topic": t[:12], "form": "观点", "function": ["论据", "背景"]}),
            _mk("web", f"场景观察：{t}最常见的三类切入点", "行业观察汇编", "2025", "公开网络", "表 1",
                "mock://web/scenario-observation", f"能把目标写成可验收指标的团队仍是少数。",
                f"观察：推进“{t}”时能把目标写成可验收指标的团队仍是少数。", "secondary", 3, "cite-only", "green",
                {"topic": t[:12], "form": "数据", "function": ["论据", "背景"]}),
            _mk("newspaper", f"{t}：实践中的三道坎", "张某某", "2025", "示例日报", "2025-11-03(05)",
                "mock://news/demo-1103", f"报道指出，推进“{t}”最常见的阻碍是目标模糊与口径不一。",
                f"报纸报道：推进“{t}”常见的阻碍是目标模糊与口径不一。", "secondary", 4, "cite-only", "green",
                {"topic": t[:12], "form": "案例", "function": ["论据", "细节"]}),
            _mk("magazine", f"从演示到落地：{t}的路径", "李某某", "2026", "示例管理评论", "2026(3): 45-52",
                "mock://mag/2026-3", f"特稿认为，{t}应按单任务完成成本核算投入。",
                f"杂志特稿：{t}应按单任务完成成本核算，并预留复核预算。", "secondary", 4, "cite-only", "green",
                {"topic": t[:12], "form": "观点", "function": ["论据", "结构参考"]}),
            _mk("forum", f"一线聊{t}：最难的是责任与口径", "匿名网友（已脱敏）", "2026", "示例行业论坛",
                "帖子 #4821, 3 楼", "mock://forum/4821", f"一线讨论更关心{t}带来的填表与切系统成本。",
                f"论坛一线讨论：负担在填表与口径，不在工具本身。", "tertiary", 2, "cite-only", "green",
                {"topic": t[:12], "form": "语料", "function": ["语料", "反例"]}),
            _mk("newspaper", f"{t}改变了一座县城工厂的早晨", "赵某某", "2026", "示例县报", "2026-06-18(02)",
                "mock://county-news/0618", "老周每天上班的第一件事，是给新来的“数字师傅”对一遍昨天的数。",
                f"县报特写：从一位老师傅的日常写起，给正文提供时间锚点与细节。", "secondary", 3, "cite-only", "green",
                {"topic": t[:12], "form": "场景", "function": ["细节", "背景"]}),
            _mk("web", f"某公司称“{t}我们已全员用上，效果翻倍”", "某科技博主", "2026", "个人博客", "2026-10-02 推文",
                "mock://blog/overclaim", f"我们公司已经全员用上，效果翻倍，还没行动的都该着急了。",
                "个人博客宣称全员使用、效果翻倍；样本单一、带推广口吻，仅作线索并登记冲突。", "tertiary", 1,
                "cite-only", "green", {"topic": t[:12], "form": "观点", "function": ["反例", "线索"]}),
            _mk("web", "匿名转载：速成法则（来源不明）", "不详", "2026", "未知转载站", "无",
                "mock://web/unknown-repost", "", "来源不明、疑似拼凑的营销汇编，按禁用来源处理。",
                "tertiary", 0, "forbidden", "green", {"topic": t[:12], "form": "观点", "function": []}),
        ],
        "deepseek-harness": [
            _mk("novel", "《示例小说》拆书笔记：三线并置的写法", "佚名（公版）", "1920", "公版", "拆书笔记 第 2 页",
                "mock://novel/reading-notes", "三条时间线交替推进，让读者在对照里自己看见变化。",
                f"公版小说的结构技法：三线并置（只学方法，不引原文），可用于“{t}”。", "secondary", 3,
                "inspiration-only", "green",
                {"topic": "叙事技法", "form": "技法", "genre": "小说", "function": ["结构参考"]}),
            _mk("film_tv", "纪录片《示例工厂》拉片笔记：问题—尝试—复盘", "拉片笔记（演示占位）", "2024",
                "影视资料（仅笔记）", "00:12:30–00:18:10", "mock://film/notes",
                "第二幕先给一次失败，再让老师傅说出真正的门槛。",
                "影视拉片：问题—尝试—复盘的三段式，可用于正文的叙事骨架。", "secondary", 3, "inspiration-only",
                "green", {"topic": "叙事结构", "form": "技法", "genre": "纪录片", "function": ["结构参考"]}),
            _mk("professional_book", f"《{t}导论（示例）》", "王某某", "2025", "北京: 示例科技出版社",
                "第 4 章, 第 112 页", "mock://book/agent-se",
                f"把工作拆成可验收的岗位与闭环，是推进{t}的基本方法。",
                f"专业书：把“{t}”拆成可验收的岗位与闭环。", "secondary", 4, "cite-only", "green",
                {"topic": t[:12], "form": "观点", "genre": "专业书", "function": ["论据", "结构参考"]}),
        ],
        "anythingllm": [
            _mk("local_gazetteer", "《示例县工业志·机械卷》", "示例县地方志编纂委员会", "1998", "内部印行",
                "机械卷·企业技改, 第 208 页", "mock://gazetteer/demo/jixie/208",
                "1996 年，县机械厂引进首条数控线，因操作与维护规程未同步，停机一月有余。",
                f"县志记载：设备先进而规程滞后，曾导致停产一月。可作“{t}”的历史细节。", "secondary", 4, "cite-only",
                "red", {"topic": "地方工业史", "form": "场景", "era": "1990s", "region": "示例县",
                        "function": ["细节", "背景"]}, edition="1998 年点校本"),
            _mk("internal", "脱敏客户访谈纪要：某制造企业 12 周试点", "项目组", "2026", "内部资料",
                "纪要 03, 第 2 段", "mock://kb/interview-03", "工人说：系统不难用，难的是每天要多填两张表。",
                "客户访谈：一线更在意少填表、少切换系统，而不是模型参数规模。", "primary", 4, "licensed", "red",
                {"topic": "一线使用", "form": "引语", "function": ["论据", "细节"]}),
            _mk("internal", "内部《内容发布规范》与术语表", "内容委员会", "2026", "内部资料",
                "发布规范 第 1 节 / 术语表第 2 条", "mock://kb/content-policy",
                "对外稿件中的案例数据必须来自可追溯的访谈或公开来源，并标注口径。",
                "内部规范：案例数据须可追溯并标口径；英文术语首次出现给中文对照。", "primary", 4, "licensed", "red",
                {"topic": "内容规范", "form": "观点", "function": ["论据"]}),
        ],
    }


def mock_sources(topic: str | None, origin: str) -> list[dict]:
    """按参与方返回采集卡（不带 id；id 由导演入库时分配为 S#）。"""
    cards = _default_cards() if _is_default(topic) else _generic_cards(topic or _TOPIC)
    out = []
    for card in cards.get(origin, []):
        c = dict(card)
        c["origin"] = origin
        c["tags"] = dict(card.get("tags") or {})
        out.append(c)
    return out


def mock_inspirations(topic: str | None) -> list[dict]:
    """灵感策划（dsh）mock：derived_from_types 为逻辑来源类型，入库前由 bind_inspirations 绑定为真实卡号。"""
    if not _is_default(topic):
        t = topic or _TOPIC
        return [
            dict(kind="structure", title=f"用“三个切片”讲清{t}",
                 statement="选三个具象时间点（起念/受挫/转机），每个切片给一个物件、一段对话、一个数字。",
                 example="三线并置写法与问题—尝试—复盘结构。",
                 derived_from_types=["novel", "film_tv"], use_for=["outline", "s2"],
                 caution="只借切片结构，不借原文句式；每片须有独立证据。", originality_distance=0.7),
            dict(kind="motif", title="把对象当作“新入职的同事”：先写岗位说明，再谈能力",
                 statement=f"先写岗位说明与验收，再谈能力，能自然带出{t}的边界问题。",
                 example="专业书把工作拆成可验收的岗位与闭环。",
                 derived_from_types=["professional_book"], use_for=["outline", "s3"],
                 caution="比喻后必须落到具体流程，避免拟人化营销。", originality_distance=0.6),
            dict(kind="device", title="先给一个失败现场，再拆同构问题",
                 statement="开头用一个可核验的小失败抓住读者，再回到结构性原因。",
                 example="县报特写里的清晨车间；杂志特稿对“三道坎”的概括。",
                 derived_from_types=["county_news", "magazine"], use_for=["s2"],
                 caution="案例只作类比，不替代论证。", originality_distance=0.65),
            dict(kind="voice", title="克制叙述：少形容词，多现场细节",
                 statement="用短句与具体名词写作，每段 3–5 句，数据必须带口径。",
                 example="杂志特稿的语体与论坛里的一线口吻。",
                 derived_from_types=["magazine", "forum"], use_for=["outline", "style"],
                 caution="学语体不抄句式；细节须来自可用权利的卡片。", originality_distance=0.75),
            dict(kind="anti_cliche", title="先列套话，再逐条规避",
                 statement=f"列出关于{t}的 5 个套话（万能、颠覆、风口、神器、全员），正文中一律不用。",
                 example="论坛语料显示读者对营销腔高度敏感。",
                 derived_from_types=["forum"], use_for=["outline", "review"],
                 caution="套话只在反例中可被提及，不得作正面表述。", originality_distance=0.9),
            dict(kind="question", title="如果条件不变、只换工具，结果会怎样？",
                 statement="在正文中段抛出设问，再用资料卡里的证据与约束回答。",
                 example="公开资料综述；报纸报道。",
                 derived_from_types=["web_case", "newspaper"], use_for=["outline", "s4"],
                 caution="设问后必须给出证据或明确标注为经验判断。", originality_distance=0.8),
        ]
    cards = [
        dict(kind="structure", title="三段时间切片：把“演示—试点—推广”讲成一个工厂的三年",
             statement="不按论点平铺，而选三个时间点（第一次演示、试点卡壳、扩大之前）各给一个物件、一段对话、一个数字，让变化自己显形。",
             example="三线并置的写法 + 问题—尝试—复盘的三段式 + 县域工厂报道的时间锚点。",
             derived_from_types=["novel", "film_tv", "county_news"], use_for=["outline", "s2", "s4"],
             caution="只借切片结构，不借原文句式与人物；每片必须有独立证据，不得用同一来源三次。", originality_distance=0.7),
        dict(kind="motif", title="把智能体当作“新入职的同事”：先写岗位说明，再谈能力",
             statement="用“岗位说明—试用期—转正考核”的隐喻串起 s3：先定输入、输出与验收，再谈模型选型。",
             example="专业书把智能体视为流程中的岗位；拆书笔记里“给角色写小传”的方法。",
             derived_from_types=["professional_book", "novel"], use_for=["outline", "s3"],
             caution="比喻每出现一次就要落到具体流程，避免拟人化营销腔；全文不超过两处。", originality_distance=0.6),
        dict(kind="device", title="先给一个“演示翻车”的现场，再拆今天的同构问题",
             statement="s2 开头用一次“演示时人人说好、一到真实流程就没人愿意改工序”的现场，再引出流程与验收的同构原因。",
             example="报纸报道里“演示时人人都说好，一到真实流程就没人愿意改工序”；拉片笔记里“先给一次失败，再让老师傅说出真正的门槛”。",
             derived_from_types=["newspaper", "film_tv"], use_for=["s2"],
             caution="现场只作类比与引入，不替代现状论据；现状判断仍须用证据编号。", originality_distance=0.65),
        dict(kind="voice", title="行业特稿的克制叙述：少形容词，多现场细节与数字口径",
             statement="删除“颠覆、赋能、飞跃”一类词；每段只讲一件事，3–5 句；凡数字必带口径与年份。",
             example="杂志特稿的语体；论坛里对“多填两张表”的具体抱怨。",
             derived_from_types=["magazine", "forum"], use_for=["outline", "style"],
             caution="学语体不抄句式；现场细节必须来自可用权利的卡片或明确标注为虚构示例。", originality_distance=0.75),
        dict(kind="anti_cliche", title="先列 5 个 AI 写作套话并逐条规避",
             statement="本题材最常见的套话：颠覆、降本增效、数字员工、弯道超车、全员 AI。正文一律不用；评审在 originality 维度逐条检查。",
             example="论坛语料显示一线读者对营销腔高度敏感；专业书强调验收而非口号。",
             derived_from_types=["forum", "professional_book"], use_for=["outline", "review"],
             caution="套话只在反例中可被提及，不得作正面表述。", originality_distance=0.9),
        dict(kind="question", title="如果流程不变、模型变强，结果会怎样？——把答案留给反方与实证",
             statement="在 s4 末尾抛出这个设问，再用成本台账与合规约束回答：不变的是流程与责任，变强的是单点能力。",
             example="公开案例综述里“停在单点试用”与报纸报道里“没人愿意改工序”。",
             derived_from_types=["web_case", "newspaper"], use_for=["outline", "s4"],
             caution="设问后必须给出证据或明确标注为经验判断，不能悬空。", originality_distance=0.8),
        dict(kind="scene", title="一个班组的早晨：交接班、填表、看板——用 200 字场景替代抽象论证",
             statement="从班前会的三分钟写起：谁在填表、谁在看板、谁在等数据，让“流程摩擦”可见。",
             example="拉片笔记里的车间开场；论坛里“每天多填两张表”。",
             derived_from_types=["film_tv", "forum"], use_for=["s2", "s3"],
             caution="场景是写法示例；细节须来自真实卡片，或明确标注为“虚构示例”。", originality_distance=0.7),
        dict(kind="character", title="让一位“老师傅”贯穿首尾：他是流程的活地图，也是最严格的验收人",
             statement="用县报特写里那位老师傅作为叙事锚点：开头他给系统对数，结尾由他判断“这东西到底有没有用”。",
             example="县域工厂报道里“干了二十八年”的老师傅；访谈里“多填两张表”的一线口吻。",
             derived_from_types=["county_news", "forum"], use_for=["opening", "ending", "s5"],
             caution="人物只取报道中的公开细节，不虚构姓名与对白；不得把受访者的原话移花接木。", originality_distance=0.65),
    ]
    return cards


def bind_inspirations(cards: list[dict], sources: list[dict]) -> list[dict]:
    """把灵感卡绑定为真实来源卡号（只允许非 red、非 forbidden 的卡）。

    mock 的灵感卡用 derived_from_types（逻辑类型）表达来源；真实模式返回的卡已带 derived_from，
    这里统一校验：不存在的、red 的、forbidden 的引用一律剔除，剔空则丢弃该卡。
    """
    ordered = sorted(sources, key=lambda x: int("".join(ch for ch in str(x.get("id", "")) if ch.isdigit()) or 0))
    by_type: dict[str, list[dict]] = defaultdict(list)
    allowed: set[str] = set()
    for s in ordered:
        if s.get("privacy", "green") != "red" and s.get("rights") != "forbidden":
            by_type[s.get("source_type", "")].append(s)
            allowed.add(s["id"])
    out = []
    for card in cards or []:
        c = dict(card)
        types = c.pop("derived_from_types", []) or []
        ids, titles = [], []
        for t in types:
            if by_type.get(t):
                s = by_type[t][0]
                if s["id"] not in ids:
                    ids.append(s["id"])
                    titles.append(f"{s['id']}《{s['title']}》")
        if not ids:
            for sid in c.get("derived_from") or []:
                if sid in allowed and sid not in ids:
                    ids.append(sid)
        if not ids:
            continue
        c["derived_from"] = ids
        if titles:
            c["example"] = f"{c.get('example', '')}（参考卡：{'、'.join(titles)}）" if c.get("example") else f"参考卡：{'、'.join(titles)}"
        out.append(c)
    return out
