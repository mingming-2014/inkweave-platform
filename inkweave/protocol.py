"""InkWeave 协同协议 v1：消息信封、评分 rubric、通用小工具。

协议参考了三条业界经验：
1. MCP：工具/数据接入用同一套工具面（见 mcp_server.py）
2. A2A：参与方用 Agent Card 声明能力，任务有生命周期（见 adapters.py 的 card）
3. 黑板架构：消息只带引用与结论，正文留在共享产物库（本文件的 artifact refs）
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))

# 消息类型（kind）——控制面集合（v2：在 v1 的 11 种上新增 3 种资料/灵感/规范事件）
KINDS = (
    "task.assigned",      # 导演派活：谁、做什么、上下文包、截止时间
    "proposal",           # 提交产出 / 研究笔记
    "critique",           # 评审意见：评分 + 问题列表
    "patch",              # 修订补丁：基于评审意见产生的新版本
    "vote",               # 评审团投票 / 合规检查结论
    "question",           # 阻塞性问题，需要对方或人类回答
    "answer",             # 对 question / 批注的回应
    "decision",           # 人类或导演的裁决（门禁、取舍）
    "artifact.published", # 新产物发布
    "handoff",            # 阶段交接 / 最终交付
    "heartbeat",          # 存活与健康上报
    "source.registered",  # 采集卡入库（资料库公共事件）
    "insight.proposed",   # 灵感卡提交
    "norm.flagged",       # 规范/权利问题被标记（需替换来源、补页码、冲突等）
)

REQUIRED_FIELDS = ("msg_id", "ts", "project_id", "from", "kind", "summary")

# 六维写作评审 rubric（权重合计 1.0）。所有评审者使用同一把尺子，便于聚合。
RUBRIC = {
    "relevance_structure": {"label": "切题与结构", "weight": 0.20},
    "accuracy_evidence":   {"label": "准确与证据", "weight": 0.25},
    "depth_argument":      {"label": "论证深度", "weight": 0.20},
    "style_consistency":   {"label": "文风一致", "weight": 0.15},
    "audience_fit":        {"label": "读者契合", "weight": 0.10},
    "originality":         {"label": "表达原创", "weight": 0.10},
}


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def approx_tokens(text: str) -> int:
    """粗估 token 数（中文约 0.7~0.9 token/字）。仅用于预算与展示，标注为估算。"""
    if not text:
        return 0
    return max(1, int(len(text) * 0.75))


def artifact_ref(project_id: str, kind: str, name: str, version: int) -> str:
    """产物引用：art://<project>/<kind>/<name>@v<version>。消息里只放引用，不放正文。"""
    return f"art://{project_id}/{kind}/{name}@v{version}"


def make_message(
    project_id: str,
    sender: str,
    kind: str,
    summary: str,
    *,
    to=None,
    thread_id: str | None = None,
    task_id: str | None = None,
    payload: dict | None = None,
    artifact_refs=None,
    evidence=None,
    confidence: float | None = None,
    cost: dict | None = None,
    privacy: str = "green",
    requires_human: bool = False,
    reply_to: str | None = None,
) -> dict:
    if kind not in KINDS:
        raise ValueError(f"未知消息类型: {kind}")
    if len(summary) > 140:
        summary = summary[:137] + "…"
    return {
        "msg_id": new_id("m"),
        "ts": now_iso(),
        "project_id": project_id,
        "thread_id": thread_id,
        "task_id": task_id,
        "from": sender,
        "to": list(to or []),
        "kind": kind,
        "summary": summary,
        "payload": payload or {},
        "artifact_refs": list(artifact_refs or []),
        "evidence": list(evidence or []),
        "confidence": confidence,
        "cost": cost,
        "privacy": privacy,
        "requires_human": requires_human,
        "reply_to": reply_to,
    }


def validate_message(env: dict) -> list[str]:
    """返回缺失/非法字段列表；空列表代表通过。"""
    problems = [f"缺少 {k}" for k in REQUIRED_FIELDS if not env.get(k)]
    if env.get("kind") and env["kind"] not in KINDS:
        problems.append(f"非法 kind: {env['kind']}")
    if env.get("privacy") and env["privacy"] not in ("green", "amber", "red"):
        problems.append(f"非法 privacy: {env['privacy']}")
    return problems


def weighted_score(scores: dict) -> float:
    """按 rubric 权重计算维度分的加权平均（只统计给出的维度并重新归一化）。"""
    usable = {d: float(v) for d, v in (scores or {}).items() if d in RUBRIC}
    total_w = sum(RUBRIC[d]["weight"] for d in usable)
    if total_w <= 0:
        return 0.0
    return sum(usable[d] * RUBRIC[d]["weight"] for d in usable) / total_w
