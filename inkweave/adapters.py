"""参与方适配器：WorkBuddy / DeepSeek Harness / AnythingLLM（本地模型）。

统一契约：invoke(req) -> dict
  req = {
    "action": "brief|research|outline|draft|review|revise|copyedit|compliance|deliver",
    "task_id": "...",
    "project": {"id": "...", "title": "..."},
    "context": {...},     # 导演组装的上下文包（不是全量历史）
  }
  res = {
    "summary": str, "content": str, "data": dict, "evidence": list,
    "confidence": float|None,
    "tokens_in": int, "tokens_out": int, "usd": float|None, "estimated": bool,
    "engine": "mock"|"real"|"mock-fallback",
  }

三种运行模式：
  mock —— 全部走内置的确定性占位生成器（不联网、不花钱，用于验证协作链路）
  auto —— 配了凭据的参与方走真实接口，其余自动回退到 mock
  real —— 全部走真实接口，缺少配置直接报错

真实接入面：
  DeepSeek Harness  : pip install deepseek-harness-sdk → DeepSeekHarness(...).run(prompt, session_id=...)
                      （也可用 `dsh --profile headless` / ACP / dsh 的 MCP 插件，设计文档有说明）
  AnythingLLM       : POST {base}/api/v1/workspace/{slug}/chat  （Developer API，Bearer Key）
  WorkBuddy         : 设计上以「主编台 + MCP 客户端」身份接入；这里提供 webhook 桥接作为可选的无人值守模式
"""
from __future__ import annotations

import json
import os
import random
import re
import urllib.error
import urllib.request
from pathlib import Path

from .library import (
    AI_LABEL_TEXT, BANNED_WORDS, INSPIRATION_KINDS, SOURCE_TYPES, bind_evidence, bind_inspirations,
    build_conflicts, classify_cards, compliance_checks, format_gbt7714, mock_inspirations, mock_sources,
    normalize_card, recheck_cards, rights_verdict,
)
from .protocol import RUBRIC, approx_tokens, weighted_score


def _sources_to_md(cards: list[dict]) -> str:
    lines = ["## 采集卡（mock 占位）", ""]
    for c in cards:
        flag = "（禁用来源，已标记剔除）" if c.get("rights") == "forbidden" else ""
        lines.append(f"- `{c.get('source_type')}`｜{c.get('title')} — {c.get('summary')}（可信度 C{c.get('credibility')}，{c.get('rights')}）{flag}")
    return "\n".join(lines)


def _inspirations_to_md(cards: list[dict]) -> str:
    lines = ["## 灵感卡（mock 占位）", ""]
    for c in cards:
        lines.append(f"- [{c.get('kind')}] **{c.get('title')}** — {c.get('statement')}（用途：{'/'.join(c.get('use_for') or [])}；来源：{'、'.join(c.get('derived_from') or [])}）")
    return "\n".join(lines)

DEFAULT_TOPIC = "企业如何落地 AI Agent：从试点到规模化"

STYLE_GUIDE = (
    "1) 结论先行：每节第一段先给判断，再给依据与边界。\n"
    "2) 具体：能用案例、口径或流程步骤说明的，不用形容词。\n"
    "3) 克制：不用“颠覆、神器、遥遥领先、炸裂”等营销词，不堆感叹号。\n"
    "4) 术语：首次出现的英文术语按术语表给出中文对照，之后统一用中文。\n"
    "5) 证据：关键判断后用 [E编号] 标注证据；没有证据时写明“经验判断”。\n"
    "6) 段落：每段只讲一个中心意思，3~5 句，以短句为主。"
)

GLOSSARY = [
    {"term": "Agent", "zh": "智能体（Agent）"},
    {"term": "PoC", "zh": "概念验证（PoC）"},
    {"term": "RAG", "zh": "检索增强生成（RAG）"},
    {"term": "SOP", "zh": "标准作业流程（SOP）"},
]

DISPLAY = {
    "workbuddy": "WorkBuddy",
    "deepseek-harness": "DeepSeek Harness",
    "anythingllm": "AnythingLLM · 本地模型",
}

REVIEW_LENS = {
    "deepseek-harness": "结构与论证",
    "anythingllm": "事实一致与文风",
    "workbuddy": "证据与交付",
}


# ============================================================================
# 一、Mock 数据与占位文本生成（确定性、可复现；报告里会标注“演示占位”）
# ============================================================================

def _default_evidence() -> list[dict]:
    return [
        {"id": "E1", "source": "mock://web/public-case-review", "title": "公开案例综述（演示占位）", "origin": "workbuddy",
         "claim": "多个公开案例显示，企业试点常停留在单点试用，未进入核心业务流程"},
        {"id": "E2", "source": "mock://web/scenario-observation", "title": "场景分布观察（演示占位）", "origin": "workbuddy",
         "claim": "客服、营销文案与内部知识检索是当前落地最集中的三类场景"},
        {"id": "E3", "source": "mock://web/retro-notes", "title": "实施复盘笔记（演示占位）", "origin": "workbuddy",
         "claim": "数据分散在多个系统、口径不统一，是项目从试点走向推广时最常见的阻碍"},
        {"id": "E4", "source": "mock://web/PM-interview", "title": "项目管理访谈摘要（演示占位）", "origin": "workbuddy",
         "claim": "明确的责任人、可量化的验收指标与固定的复盘节奏，与项目能否持续投入强相关"},
        {"id": "E5", "source": "mock://dsh/multi-perspective-notes#p1", "title": "多视角提问笔记·实践者视角（演示占位）", "origin": "deepseek-harness",
         "claim": "把智能体当作流程中的一个岗位而非万能助手，更容易界定边界与验收标准"},
        {"id": "E6", "source": "mock://dsh/multi-perspective-notes#p3", "title": "多视角提问笔记·经济学视角（演示占位）", "origin": "deepseek-harness",
         "claim": "成本要从单次调用价格换算到单任务完成成本，否则会低估人工复核与异常处理的投入"},
        {"id": "E7", "source": "mock://dsh/multi-perspective-notes#p5", "title": "多视角提问笔记·合规视角（演示占位）", "origin": "deepseek-harness",
         "claim": "越接近客户与内部数据，权限、审计与数据出域约束越需要提前设计进流程"},
        {"id": "E8", "source": "mock://kb/workspace-demo/customer-interview#chunk-03", "title": "脱敏客户访谈纪要（演示占位）", "origin": "anythingllm",
         "claim": "一线团队更在意少填表、少切换系统，而不是模型参数规模"},
        {"id": "E9", "source": "mock://kb/workspace-demo/content-policy#chunk-01", "title": "内部《内容发布规范》（演示占位）", "origin": "anythingllm",
         "claim": "对外稿件中的案例数据必须来自可追溯的访谈或公开来源，并标注口径"},
        {"id": "E10", "source": "mock://kb/workspace-demo/glossary#chunk-02", "title": "内部《术语表》（演示占位）", "origin": "anythingllm",
         "claim": "Agent 首次出现写作“智能体（Agent）”，PoC 写作“概念验证（PoC）”"},
    ]


def _default_sections() -> list[dict]:
    return [
        {"id": "s1", "title": "先说结论：Agent 落地难在流程，不在模型", "privacy": "green", "target_words": 260,
         "goal": "用三句话给出全文判断与阅读地图",
         "key_points": ["试点失败多因流程与数据未就绪，而非模型能力不足", "把智能体当作流程里的一个岗位，先界定边界与验收标准", "全文依次从现状、关键路径、成本风险到行动清单展开"]},
        {"id": "s2", "title": "现状：为什么试点总停在演示阶段", "privacy": "green", "target_words": 330,
         "goal": "解释试点停滞的三个典型原因",
         "key_points": ["场景选得太大，验收标准模糊", "数据口径不统一，输出难以被业务直接采用", "缺少持续运营的责任人，项目随人走而停"]},
        {"id": "s3", "title": "关键路径：把智能体放进流程里", "privacy": "green", "target_words": 360,
         "goal": "从流程、数据与人三方面给出可操作的做法",
         "key_points": ["先画流程、定岗位，再谈选模型", "为每个环节准备干净、可追溯的输入", "让一线员工参与规则制定与反馈闭环"]},
        {"id": "s4", "title": "成本与风险：算清总账再扩大", "privacy": "green", "target_words": 320,
         "goal": "说明如何核算单任务成本并管理主要风险",
         "key_points": ["按单任务完成成本核算，而不是只看调用单价", "为人工复核与异常处理预留预算", "把权限、审计与数据出域约束前置设计"]},
        {"id": "s5", "title": "行动清单：从下一个季度开始", "privacy": "green", "target_words": 260,
         "goal": "给出分阶段的行动建议与最小可行起点",
         "key_points": ["用两周选定一个窄场景并定义验收指标", "用一个月跑通“人机协作 + 人工复核”的闭环", "第三个月起按数据复盘，再决定是否扩展"]},
    ]


def _generic_sections(topic: str) -> list[dict]:
    return [
        {"id": "s1", "title": f"先说结论：关于{topic}的三个判断", "privacy": "green", "target_words": 260,
         "goal": f"用三句话给出全文关于“{topic}”的核心判断与阅读地图",
         "key_points": [f"判断一：{topic}的关键约束首先在流程与数据，而非工具本身", "判断二：先把目标拆成可验收的小闭环，再谈规模", "判断三：成本要按结果核算，并预留复核与异常处理的余量"]},
        {"id": "s2", "title": f"现状：{topic}为什么常常停在演示阶段", "privacy": "green", "target_words": 330,
         "goal": f"解释“{topic}”在实践中停滞的三个典型原因",
         "key_points": ["目标选得太大，验收标准模糊", "输入数据口径不统一，结果难以被直接采用", "缺少持续运营的责任人"]},
        {"id": "s3", "title": f"关键路径：推进{topic}的可行做法", "privacy": "green", "target_words": 360,
         "goal": f"从流程、数据与人三方面给出推进“{topic}”的可操作做法",
         "key_points": ["先画流程、定岗位，再选工具", "为每个环节准备干净、可追溯的输入", "让一线参与者加入规则制定与反馈闭环"]},
        {"id": "s4", "title": f"成本与风险：算清{topic}的总账", "privacy": "green", "target_words": 320,
         "goal": f"说明如何核算“{topic}”的单任务成本并管理主要风险",
         "key_points": ["按单任务完成成本核算，而非只看单价", "为人工复核与异常处理预留预算", "把权限、审计与合规约束前置设计"]},
        {"id": "s5", "title": f"行动清单：从下一个季度开始推进{topic}", "privacy": "green", "target_words": 260,
         "goal": f"给出分阶段的行动建议与最小可行起点",
         "key_points": ["用两周选定一个窄场景并定义验收指标", "用一个月跑通“人机协作 + 人工复核”的闭环", "第三个月起按数据复盘，再决定是否扩展"]},
    ]


def _extra_evidence(topic: str) -> list[dict]:
    return [
        {"id": "E1", "source": "mock://web/public-case-review", "title": "公开案例综述（演示占位）", "origin": "workbuddy",
         "claim": f"围绕“{topic}”的公开讨论很多，但可复核的一手材料仍然有限"},
        {"id": "E2", "source": "mock://web/scenario-observation", "title": "场景分布观察（演示占位）", "origin": "workbuddy",
         "claim": f"在“{topic}”相关实践中，能把目标说成可验收指标的团队仍是少数"},
        {"id": "E3", "source": "mock://web/retro-notes", "title": "实施复盘笔记（演示占位）", "origin": "workbuddy",
         "claim": f"推进“{topic}”时，数据口径不统一是复盘里出现频率最高的阻碍"},
        {"id": "E4", "source": "mock://web/PM-interview", "title": "项目管理访谈摘要（演示占位）", "origin": "workbuddy",
         "claim": f"明确的责任人与固定复盘节奏，与“{topic}”类项目能否持续推进强相关"},
        {"id": "E5", "source": "mock://dsh/multi-perspective-notes#p1", "title": "多视角提问笔记·实践者视角（演示占位）", "origin": "deepseek-harness",
         "claim": f"实践者更愿意把“{topic}”拆成流程里的具体岗位，而不是追求一次到位的方案"},
        {"id": "E6", "source": "mock://dsh/multi-perspective-notes#p3", "title": "多视角提问笔记·经济学视角（演示占位）", "origin": "deepseek-harness",
         "claim": f"讨论“{topic}”的成本要换算到单任务完成成本，否则会低估复核与异常处理"},
        {"id": "E7", "source": "mock://dsh/multi-perspective-notes#p5", "title": "多视角提问笔记·合规视角（演示占位）", "origin": "deepseek-harness",
         "claim": f"越是涉及真实数据，“{topic}”越需要提前设计权限、审计与出域约束"},
        {"id": "E8", "source": "mock://kb/workspace-demo/interview#chunk-03", "title": "脱敏访谈纪要（演示占位）", "origin": "anythingllm",
         "claim": "一线团队更在意少填表、少切换系统，而不是工具本身有多先进"},
        {"id": "E9", "source": "mock://kb/workspace-demo/content-policy#chunk-01", "title": "内部《内容发布规范》（演示占位）", "origin": "anythingllm",
         "claim": "对外稿件中的案例与数据必须来自可追溯的来源，并标注口径"},
        {"id": "E10", "source": "mock://kb/workspace-demo/glossary#chunk-02", "title": "内部《术语表》（演示占位）", "origin": "anythingllm",
         "claim": "英文术语首次出现需给出中文对照，之后统一用中文"},
    ]


def _is_default(topic: str | None) -> bool:
    return (topic or DEFAULT_TOPIC) == DEFAULT_TOPIC


def _brief_to_md(brief: dict) -> str:
    lines = [f"# 写作 Brief：{brief.get('title', '')}", ""]
    lines += [f"- **读者**：{brief.get('audience', '')}", f"- **目的**：{brief.get('purpose', '')}",
              f"- **语气**：{brief.get('tone', '')}", f"- **目标篇幅**：约 {brief.get('length_target', '')} 字",
              f"- **截止时间**：{brief.get('deadline', '')}", f"- **敏感章节**：{', '.join(brief.get('sensitive_sections') or []) or '无'}（仅本地模型处理）", ""]
    if brief.get("assumptions"):
        lines.append("## 默认假设")
        lines += [f"- {a}" for a in brief["assumptions"]]
        lines.append("")
    if brief.get("questions_for_human"):
        lines.append("## 需要主编确认的问题")
        lines += [f"- {q}" for q in brief["questions_for_human"]]
        lines.append("")
    return "\n".join(lines)


def _outline_to_md(sections: list[dict]) -> str:
    lines = ["# 写作大纲 v1", ""]
    for sec in sections:
        flag = "（保密 · 仅本地模型）" if sec.get("privacy") == "red" else ""
        lines.append(f"## {sec['id'].upper()} {sec['title']}{flag}")
        lines.append(f"- 目标：{sec['goal']}")
        lines.append(f"- 目标字数：约 {sec.get('target_words', 300)} 字")
        if sec.get("key_points"):
            lines.append("- 要点：")
            lines += [f"  - {p}" for p in sec["key_points"]]
        lines.append("")
    return "\n".join(lines)


def _generic_section_paragraphs(sec: dict, evidence: list[dict], round_no: int) -> list[str]:
    """任意主题的占位正文生成器（默认主题有手写版本，见 _HAND_DRAFTS）。"""
    title, goal = sec["title"], sec["goal"]
    kps = sec.get("key_points") or []
    ev = list(evidence or [])
    kp = lambda i: kps[i] if i < len(kps) else ""
    cite = lambda e: f" [{e['id']}]"
    claim = lambda e: str(e.get("claim", "")).rstrip("。")
    p: list[str] = []
    if round_no <= 1:
        p1 = f"关于“{title}”，先说一个基本判断。"
        if kp(0):
            p1 += f"{kp(0)}。"
        if ev:
            p1 += f"这一判断与公开观察、访谈材料的结论方向一致{cite(ev[0])}。"
        p.append(p1)
        p2 = ""
        if kp(1):
            p2 += f"具体来看，{kp(1)}。"
        if len(ev) > 1:
            p2 += f"相关材料也显示，{claim(ev[1])}{cite(ev[1])}。"
        if kp(2):
            p2 += f"此外，{kp(2)}。"
        if p2:
            p.append(p2)
        p.append(f"回到“{title}”这个主题，启示很直接：先承认现实约束，再设计可执行的最小步骤，而不是反过来。")
    else:
        p1 = f"关于“{title}”，这里把判断说得更准确一些。"
        if kp(0):
            p1 += f"{kp(0)}——这一判断有明确边界：它成立的前提是责任人与数据口径都已落实。"
        if ev:
            p1 += f"公开观察与访谈材料支持这一方向{cite(ev[0])}。"
        p.append(p1)
        p2 = ""
        if len(ev) > 1:
            p2 += f"从机制上看，{claim(ev[1])}{cite(ev[1])}。"
        if kp(1):
            p2 += f"这也解释了为什么{kp(1)}。"
        if len(ev) > 2:
            p2 += f"另一份材料给出了相近的旁证：{claim(ev[2])}{cite(ev[2])}。"
        if p2:
            p.append(p2)
        p3 = ""
        if kp(2):
            p3 += f"落到操作层面，{kp(2)}。"
        p3 += f"这两点合起来，构成了回答“{title}”的最小闭环：先把输入和验收说清楚，再谈工具与规模。"
        p.append(p3)
    return p


# 默认演示主题的手写占位稿（第 1 稿 / 第 2 稿）。这是 mock 生成器的固定文案，不是任何模型的真实输出。
# 第 2 稿相对第 1 稿补了机制解释、限定语与旁证，用于演示“评审 → 定点修订 → 复评”的可观测变化。
_HAND_DRAFTS: dict[str, dict[str, list[str]]] = {
    "s1": {
        "r1": [
            "先把结论放在前面：很多概念验证（PoC）跑得很好，一到推广就熄火，原因往往不是模型不够强，而是流程没准备好——场景选得太大、数据口径不统一、验收标准说不清。把智能体（Agent）当成流程里的一个岗位，而不是万能助手，是更现实的起点 [E5]。",
            "这也决定了本文的展开顺序：先看试点为什么容易停在演示阶段，再讲把智能体放进流程的三件具体事，然后算一笔包含复核成本的总账，最后落到一份从下季度开始就能用的行动清单。",
            "如果只记一句话，那就是：先改流程，再选模型；先定验收，再谈规模。",
        ],
        "r2": [
            "先把结论放在前面：很多概念验证（PoC）跑得很好，一到推广就熄火，原因往往不是模型不够强，而是流程没准备好——场景选得太大、数据口径不统一、验收标准说不清。把智能体（Agent）当成流程里的一个岗位，而不是万能助手，是更现实的起点 [E5]。",
            "需要说明的是，这一判断有明确边界：它针对的是希望把智能体接入现有业务的中小团队，而不是有专职算法团队、从零自研模型的公司。公开案例与场景观察都指向同一个方向 [E1][E2]。",
            "本文的展开顺序也由此而来：先看试点为什么容易停在演示阶段，再讲把智能体放进流程的三件具体事，然后算一笔包含复核成本的总账，最后落到一份从下季度开始就能用的行动清单。先改流程，再选模型；先定验收，再谈规模。",
        ],
    },
    "s2": {
        "r1": [
            "先看现状。多个公开案例显示，企业的智能体试点大多停留在单点试用，没有进入核心业务流程 [E1]。演示现场效果不错，一到真实业务里就“不好用”，原因通常不在模型本身。",
            "第一个原因是场景选得太大、验收标准模糊。第二个原因是数据分散在多个系统、口径不统一，输出难以被业务直接采用 [E3]。第三个原因是缺少持续运营的责任人，项目随人走而停 [E4]。",
            "这三件事叠在一起，就会出现一种熟悉的局面：试点阶段人人满意，推广阶段无人接手。",
        ],
        "r2": [
            "先看现状。多个公开案例显示，企业的智能体试点大多停留在单点试用，没有进入核心业务流程 [E1]。演示现场效果不错，一到真实业务里就“不好用”，原因通常不在模型本身。",
            "原因之一，是场景选得太大、验收标准模糊：没有说清“做到什么程度算成功”，项目就无法判断该继续还是该停。原因之二，是数据分散在多个系统、口径不统一，输出难以被业务直接采用 [E3]。原因之三，是缺少持续运营的责任人，项目随人走而停 [E4]。这三件事相互叠加：目标越模糊，越依赖数据兜底；数据越乱，越需要有人长期维护，而这个人往往并不存在。",
            "一个反例是：如果只把范围缩到“客服质检摘要”这类边界清晰的小任务，输入输出都能被逐条验收，试点就有机会真正进入流程。这也说明，问题更多出在流程设计，而不是工具选型。",
        ],
    },
    "s3": {
        "r1": [
            "如果症结在流程，关键路径也应该从流程开始：先画流程、定岗位，再谈选模型。把智能体当成一个岗位，就要回答它的输入是什么、输出交给谁、出错时谁来兜底。",
            "第一步，为每个环节准备干净、可追溯的输入，把散落在各个系统里的资料整理成统一口径 [E9]。第二步，让一线员工参与规则制定与反馈闭环：内部访谈里，一线团队最在意的不是模型参数，而是少填表、少切换系统 [E8]。",
            "第三步，权限、审计与数据出域约束要前置设计，而不是等出问题再补 [E7]。谁可以看什么数据、哪些内容只能留在本地，应该在流程图上就标清楚。",
        ],
        "r2": [
            "如果症结在流程，关键路径也应该从流程开始：先画流程、定岗位，再谈选模型。这里的“岗位”不是比喻，而是设计要求——有明确的输入、输出、上下游和兜底人；把智能体当成一个岗位，就要回答它的输入是什么、输出交给谁、出错时谁来兜底。",
            "第一步，为每个环节准备干净、可追溯的输入，把散落在各个系统里的资料整理成统一口径 [E9]；数据口径不统一，是实施复盘里出现频率最高的阻碍 [E3]。第二步，让一线员工参与规则制定与反馈闭环：内部访谈里，一线团队最在意的不是模型参数，而是少填表、少切换系统 [E8]。",
            "第三步，权限、审计与数据出域约束要前置设计，而不是等出问题再补 [E7]。谁可以看什么数据、哪些内容只能留在本地，应该在流程图上就标清楚——这也是本指南把保密内容交给本地模型处理的原因。三步走完，流程才算真正为智能体让出了位置。",
        ],
    },
    "s4": {
        "r1": [
            "算账要算总账。讨论成本时，不能只看调用单价，而要按单任务完成成本核算：一次任务要调用几次、人工复核多久、异常处理占多少，都应计入 [E6]。",
            "按这个口径，人工复核与异常处理的预算必须提前留出，否则规模越大、隐形账单越高。风险方面，越接近客户与内部数据，权限、审计与数据出域约束越需要提前设计 [E7]。",
            "我的建议是：在扩大之前，先用一个窄场景把单任务成本跑准，再决定要不要加量。",
        ],
        "r2": [
            "算账要算总账。讨论成本时，不能只看调用单价，而要按单任务完成成本核算：一次任务要调用几次、人工复核多久、异常处理占多少，都应计入 [E6]。单次调用再便宜，如果一半任务要返工，总成本依然会失控。",
            "按这个口径，人工复核与异常处理的预算必须提前留出，否则规模越大、隐形账单越高。公开案例也提醒，没有可追溯的来源与口径，输出就无法被业务直接验收 [E1]。风险方面，越接近客户与内部数据，权限、审计与数据出域约束越需要提前设计 [E7]。",
            "我的建议是：在扩大之前，先用一个窄场景把单任务成本跑准，再决定要不要加量。所谓“跑准”，至少包括三件事：记录每次任务的人工介入时长、统计返工比例、为异常处理留出固定预算。",
        ],
    },
    "s5": {
        "r1": [
            "最后是一条可以照着做的路径，分三个月推进。",
            "第一个月的前两周：选定一个窄场景，写下可量化的验收指标，例如“摘要一次通过率”或“平均处理时长”。剩下的两周到第二个月：跑通“人机协作 + 人工复核”的闭环，把复核人的修改记录下来，作为下一轮的输入。",
            "第三个月起：按数据复盘，重点看三件事——单任务成本、返工比例、一线是否真的在用，再决定是否扩展。",
        ],
        "r2": [
            "最后是一条可以照着做的路径，分三个月推进，每一步都有明确的产出物。",
            "第一个月的前两周：选定一个窄场景，写下可量化的验收指标，例如“摘要一次通过率不低于八成”或“平均处理时长缩短三分之一”。剩下的两周到第二个月：跑通“人机协作 + 人工复核”的闭环，把复核人的修改记录下来，作为下一轮的规则输入 [E4]。",
            "第三个月起：按数据复盘，重点看三件事——单任务成本、返工比例、一线是否真的在用，再决定是否扩展。需要提醒的是，如果前两个月里没有人愿意承担复核工作，这本身就是暂停信号：先解决责任人的问题，再谈规模化。",
        ],
    },
}
_DEFAULT_SECTION_TITLES = {s["id"]: s["title"] for s in _default_sections()}


def compose_section(sec: dict, evidence: list[dict], round_no: int = 1) -> str:
    """Mock 写手的占位正文：默认主题用手写稿，其它主题走模板生成。两稿内容不同，便于观察修订 diff。"""
    key = "r1" if round_no <= 1 else "r2"
    hand = _HAND_DRAFTS.get(sec.get("id"))
    if hand and _DEFAULT_SECTION_TITLES.get(sec["id"]) == sec["title"]:
        paras = hand[key]
    else:
        paras = _generic_section_paragraphs(sec, evidence, round_no)
    return f"## {sec['title']}\n\n" + "\n\n".join(paras)


def _para_quote(content: str) -> str:
    parts = content.split("\n\n")
    para = parts[2] if len(parts) > 2 else (parts[-1] if parts else "")
    para = para.strip()
    return para[:26] + ("…" if len(para) > 26 else "")


_REVIEW_PROFILES = {
    "deepseek-harness": {
        "base": 78.0, "gain": 11.0, "bias": {"depth_argument": 2.0, "style_consistency": -1.0},
        "issue": "第二段从判断直接进入结论，缺少机制解释；建议补一层“为什么”，或给出反例边界。",
        "minor": "个别段落收束略快，下一版可补一个反例边界，说明结论不适用的情况。",
    },
    "anythingllm": {
        "base": 75.5, "gain": 12.5, "bias": {"accuracy_evidence": 2.0, "originality": -1.5},
        "issue": "术语与本地知识库口径需核对：英文术语首次出现应按术语表给出中文对照，并说明与内部规范的差异。",
        "minor": "引用处可补一句口径说明（来源、时间或样本范围），便于读者判断可信度。",
    },
    "workbuddy": {
        "base": 79.0, "gain": 10.0, "bias": {"audience_fit": 1.5, "depth_argument": -1.0},
        "issue": "引用只给了结论，缺少来源口径与时间限定；建议补全限定语，或注明这是演示占位来源。",
        "minor": "行动建议可再加一个可量化的验收示例，方便直接照做。",
    },
}


def mock_review(reviewer_id: str, ctx: dict) -> dict:
    round_no = int(ctx.get("round", 1))
    sections = ctx["sections"]
    contents = ctx["drafts"]
    prof = _REVIEW_PROFILES[reviewer_id]
    rng = random.Random(f"review:{reviewer_id}:{round_no}")
    scores: dict[str, dict] = {}
    issues: list[dict] = []
    per_section: list[float] = []
    for sec in sections:
        sid = sec["id"]
        sc: dict[str, float] = {}
        for dim in RUBRIC:
            v = prof["base"] + prof["gain"] * (round_no - 1) + prof["bias"].get(dim, 0.0) + rng.uniform(-1.8, 1.8)
            sc[dim] = round(max(40.0, min(98.0, v)), 1)
        scores[sid] = sc
        per_section.append(weighted_score(sc))
        if round_no == 1:
            issues.append({
                "section_id": sid, "anchor": f"{sid}.p2", "severity": "major",
                "quote": _para_quote(contents.get(sid, "")), "suggestion": prof["issue"],
            })
    if round_no > 1:
        worst = min(sections, key=lambda s: weighted_score(scores[s["id"]]))
        issues.append({
            "section_id": worst["id"], "anchor": f"{worst['id']}.p3", "severity": "minor",
            "quote": "", "suggestion": prof["minor"],
        })
    mean = sum(per_section) / max(1, len(per_section))
    has_major = any(i["severity"] in ("major", "blocking") for i in issues)
    verdict_word = "通过" if (mean >= 80.0 and not has_major) else "建议修订"
    return {
        "summary": f"{DISPLAY[reviewer_id]} 第{round_no}轮评审：综合 {mean:.1f} 分，{verdict_word}（视角：{REVIEW_LENS[reviewer_id]}）",
        "content": "",
        "data": {
            "scores": scores, "issues": issues,
            "overall_comment": f"第{round_no}轮综合均分 {mean:.1f}，视角：{REVIEW_LENS[reviewer_id]}。",
        },
        "evidence": [], "confidence": None,
    }


def _base_cost(req: dict, out_text: str, prompt_text: str = "") -> dict:
    tin = approx_tokens(prompt_text or json.dumps(req.get("context", {}), ensure_ascii=False))
    tout = approx_tokens(out_text or "")
    return {"tokens_in": tin, "tokens_out": tout, "usd": None, "estimated": True}


# ============================================================================
# 二、真实接口的辅助函数
# ============================================================================

def extract_json(text: str):
    """从模型输出里尽力抽取一个 JSON 对象（容忍 ```json 围栏与前后说明文字）。"""
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    start, end = t.find("{"), t.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(t[start:end + 1])
        except Exception:
            return None
    return None


def parse_structured(action: str, text: str) -> dict:
    """把结构化动作（outline/review/...）的模型文本解析成统一结果片段。"""
    json_actions = ("brief", "outline", "review", "compliance", "deliver", "research",
                    "collect", "ideate", "classify", "recheck", "normalize")
    if action in json_actions:
        parsed = extract_json(text)
        if parsed is None:
            raise RuntimeError(f"动作 {action} 需要结构化 JSON 输出，但解析失败")
        if action == "research":
            return {"content": parsed.get("notes_md") or text, "data": {}, "evidence": parsed.get("evidence") or []}
        if action == "collect":
            cards = parsed.get("sources") or []
            return {"content": (parsed.get("notes_md") or "") + "\n\n" + _sources_to_md(cards),
                    "data": {"sources": cards, "plan": parsed.get("plan") or ""},
                    "evidence": parsed.get("evidence") or []}
        if action == "ideate":
            cards = parsed.get("inspirations") or []
            return {"content": _inspirations_to_md(cards), "data": {"inspirations": cards}, "evidence": []}
        if action == "outline":
            sections = parsed.get("sections") or []
            return {"content": _outline_to_md(sections), "data": {"sections": sections}, "evidence": []}
        if action == "brief":
            return {"content": _brief_to_md(parsed), "data": parsed, "evidence": []}
        return {"content": "", "data": parsed, "evidence": []}
    return {"content": text.strip(), "data": {}, "evidence": []}


def build_prompt(req: dict) -> str:
    """把上下文包组装成给真实模型的任务指令（真实模式下使用；mock 模式不走这里）。"""
    action = req["action"]
    ctx = req.get("context", {})
    c = lambda o: json.dumps(o, ensure_ascii=False, indent=2)
    if action == "brief":
        return ("你是多模型写作团队的项目经理。根据主题产出一份写作 Brief，只输出 JSON，字段："
                '{"title","audience","purpose","tone","length_target","deadline","sensitive_sections":[],'
                '"assumptions":[],"questions_for_human":[]}。sensitive_sections 用 s1..s5 表示仅允许本地模型处理的章节。\n'
                f"主题：{ctx.get('topic')}")
    if action == "collect":
        plan = ctx.get("source_plan") or []
        return ("你是资料采集员。按来源计划检索并登记采集卡；只存摘录（≤300 字）与精确定位，不复制全文，不绕过付费墙。"
                "每张卡必须给出 locator；来源不明或疑似拼凑的按 forbidden 处理。只输出 JSON："
                '{"notes_md":"检索笔记（Markdown）","sources":[{"source_type":"novel|film_tv|forum|newspaper|magazine|'
                'local_gazetteer|professional_book|web|internal","title","creator","year","publisher","edition","locator",'
                '"url","quote","summary","source_level":"primary|secondary|tertiary","credibility":0-5,'
                '"rights":"public-domain|open-license|licensed|cite-only|inspiration-only|forbidden",'
                '"ai_ingest":"yes|no","privacy":"green|amber|red","tags":{"topic","form","genre","era","region","function":[]}}],'
                '"evidence":[{"id":"E1","title","claim","source"}]}。\n'
                f"主题：{ctx.get('topic')}\nBrief：{c(ctx.get('brief'))}\n来源计划：{c(plan)}")
    if action == "ideate":
        return ("你是灵感策划。只基于给定的采集卡摘要，提出结构/母题/场景/语体/手法/设问/反套路/人物等写法选项。"
                "每条必须给出 derived_from（来源卡 id）、use_for、caution（别怎么用）与 originality_distance(0-1)；"
                "只借方法不借文字，禁止复用原文句式。至少 6 张卡、覆盖 4 个以上类别。只输出 JSON："
                '{"inspirations":[{"kind":"structure|motif|character|scene|voice|device|question|anti_cliche","title",'
                '"statement","example","derived_from":["S#"],"use_for":["outline","s3"],"caution","originality_distance":0.7}]}。\n'
                f"主题：{ctx.get('topic')}\nBrief：{c(ctx.get('brief'))}\n可用采集卡：{c(ctx.get('sources'))}")
    if action == "classify":
        return ("你是分类学家。按受控维度给每张采集卡打标签并给置信度（0-1）：topic/form/genre/era/region/function（多选）+ primary。"
                "不确定就降低置信度，不要硬猜。只输出 JSON："
                '{"assignments":[{"source_id":"S#","tags":{"topic","form","genre","era","region","function":[],"primary"},"confidence":0.9}]}。\n'
                f"分类维度：{c(ctx.get('facets') or [])}\n采集卡：{c(ctx.get('sources'))}")
    if action == "recheck":
        return ("你是独立复核员。逐张盲复核下列低置信分类结果：给出一致的标签与置信度，并说明一致或分歧。只输出 JSON："
                '{"rechecks":[{"source_id":"S#","agree":true,"tags":{...},"confidence":0.86,"note":"..."}]}。\n'
                f"待复核：{c(ctx.get('low'))}")
    if action == "normalize":
        return ("你是规范编辑。为每张采集卡生成 GB/T 7714-2015 引用串、权利裁定与缺项提示（页码/定位缺失标 needs_human，不得编造），"
                "并登记相互冲突的说法。只输出 JSON："
                '{"updates":[{"source_id":"S#","citation":"...","rights_verdict":{"quote":"allowed|denied|per-license","adapt":"...","ai_ingest":"..."},"issues":["..."]}],'
                '"conflicts":[{"id":"C1","claim_a","source_a","claim_b","source_b","likely_reason","resolution":"pending","suggestion"}]}。\n'
                f"采集卡：{c(ctx.get('sources'))}")
    if action == "research":
        return ("你是研究助手，只输出 JSON："
                '{"notes_md":"Markdown 研究笔记，引用处用 [E1] 形式","evidence":[{"title","claim","source"}]}。'
                "claim 必须是你确有依据的判断，不要编造数字。\n"
                f"主题：{ctx.get('topic')}\nBrief：{c(ctx.get('brief'))}")
    if action == "outline":
        return ("你是资深编辑。基于 Brief 与证据写一份 5 节大纲，只输出 JSON："
                '{"sections":[{"id":"s1","title":"...","goal":"...","key_points":["..."],"target_words":300,"privacy":"green|amber|red"}]}。'
                "sensitive_sections 中的章节 privacy 必须为 red。\n"
                f"Brief：{c(ctx.get('brief'))}\n文风规范：{ctx.get('style')}\n证据：{c(ctx.get('evidence'))}")
    if action == "draft":
        return ("你是本节执笔。只输出该节的 Markdown 正文（以 `## 标题` 开头），不要输出解释。"
                "遵守文风规范，关键判断后标注 [E编号]。\n"
                f"Brief：{c(ctx.get('brief'))}\n文风规范：{ctx.get('style')}\n术语表：{c(ctx.get('glossary'))}\n"
                f"本节：{c(ctx.get('section'))}\n可用证据：{c(ctx.get('evidence'))}\n相邻章节摘要：{c(ctx.get('neighbors'))}")
    if action == "review":
        return ("你是独立评审，按 6 维 rubric（每维 0-100）给每一节打分并列出问题。只输出 JSON："
                '{"scores":{"s1":{"relevance_structure":80,"accuracy_evidence":80,"depth_argument":80,'
                '"style_consistency":80,"audience_fit":80,"originality":80}},"issues":[{"section_id":"s1","anchor":"s1.p2",'
                '"severity":"blocking|major|minor","quote":"被批评的原句","suggestion":"可执行的修改建议"}],"overall_comment":"..."}。'
                "批评要具体、可执行，不要客套。\n"
                f"评审视角：{ctx.get('lens')}\n第 {ctx.get('round')} 轮评审\nBrief：{c(ctx.get('brief'))}\n"
                f"rubric：{c(RUBRIC)}\n文风规范：{ctx.get('style')}\n待评审各节：{c(ctx.get('drafts'))}")
    if action == "revise":
        return ("你是本节执笔。根据评审意见修订本节，只输出修订后的 Markdown 正文（以 `## 标题` 开头）。"
                "必须逐条回应 blocking/major 意见，不改变未被批评的事实与引用。\n"
                f"本节：{c(ctx.get('section'))}\n当前正文：\n{ctx.get('previous_content')}\n"
                f"评审意见：{c(ctx.get('issues'))}\n可用证据：{c(ctx.get('evidence'))}\n文风规范：{ctx.get('style')}")
    if action == "copyedit":
        return ("你是统稿编辑。把各节合成一篇完整文章：补标题、导语与结尾，统一术语与语气，补足节间过渡，保留所有 [E编号] 引用。"
                "按 order 的顺序拼装：kind=public 的节使用 drafts 中给出的正文原文；kind=confidential 的节正文不在你的上下文里，"
                "只把它对应的 marker 单独一行、原样插入该位置，绝不改写、猜测、删除或评论其内容。只输出最终 Markdown。\n"
                f"Brief：{c(ctx.get('brief'))}\n文风规范：{ctx.get('style')}\n术语表：{c(ctx.get('glossary'))}\n"
                f"装配顺序：{c(ctx.get('order') or [{'id': s['id'], 'title': s['title']} for s in ctx.get('sections') or []])}\n"
                f"公开章节正文：{c(ctx.get('drafts'))}")
    if action == "compliance":
        return ("你是发布合规检查员。只输出 JSON："
                '{"passed":true,"checks":[{"rule":"...","passed":true,"note":"..."}]}。检查术语表一致性、引用是否带编号、是否有营销化禁用词。\n'
                f"术语表：{c(ctx.get('glossary'))}\n待检文章：\n{ctx.get('article')}")
    if action == "deliver":
        return ("你是交付经理。只输出 JSON："
                '{"summary":"...","channels":["..."],"checklist":[{"item":"...","done":true}]}。\n'
                f"Brief：{c(ctx.get('brief'))}\n终稿摘要：{ctx.get('article_excerpt')}")
    raise RuntimeError(f"未知动作: {action}")


# ============================================================================
# 三、参与方适配器
# ============================================================================

class Participant:
    id = "base"
    display = "base"
    model_label = "unknown"
    card: dict = {}

    def invoke(self, req: dict) -> dict:
        raise NotImplementedError

    # 子类在 real 模式下实现 _real；auto 模式下失败自动回退 mock
    def _real(self, req: dict) -> dict:
        raise RuntimeError("未实现真实接入")

    def _mock(self, req: dict) -> dict:
        raise NotImplementedError


class WorkBuddyAdapter(Participant):
    """WorkBuddy —— 主编台 / 交付层。

    设计角色：需求澄清（Brief）、联网调研与数据、证据核查、人审门禁的界面、
    终稿装配与发布。真实接入以「MCP 客户端 + 共享工作区」为主；
    无人值守场景可通过 WORKBUDDY_WEBHOOK_URL 把任务投递给一个 WorkBuddy 自动化。
    """

    id = "workbuddy"
    display = DISPLAY["workbuddy"]
    model_label = "workbuddy"

    card = {
        "id": "workbuddy",
        "role": "主编台 · 项目经理 · 交付层",
        "capabilities": ["intake/brief", "web_research", "fact_check", "human_gate", "doc_assembly", "publish", "async_notify"],
        "privacy_tier": "cloud",
        "transport": ["mcp-client", "shared-workspace", "webhook(optional)"],
        "best_for": ["需求澄清", "资料搜集与核查", "对外交付（docx/pptx/HTML/站点）", "人机交互"],
        "weak_for": ["不擅长逐字长文初稿（交给 DeepSeek Harness）", "不处理保密正文（交给本地模型）"],
    }

    def __init__(self, mode: str = "mock", webhook: str | None = None):
        self.mode = mode
        self.webhook = webhook or os.getenv("WORKBUDDY_WEBHOOK_URL") or ""

    def invoke(self, req: dict) -> dict:
        if self.mode == "real":
            return self._real(req)
        if self.mode == "auto":
            try:
                return self._real(req)
            except Exception as exc:  # 自动回退，并在结果里说明原因
                out = self._mock(req)
                out.update({"engine": "mock-fallback", "fallback_reason": str(exc)[:200]})
                return out
        return self._mock(req)

    # ------------------------------------------------------------ 真实接入
    def _real(self, req: dict) -> dict:
        if not self.webhook:
            raise RuntimeError("未配置 WORKBUDDY_WEBHOOK_URL（WorkBuddy 通常作为主编台通过 MCP 驱动本平台）")
        prompt = build_prompt(req)
        body = json.dumps({"action": req["action"], "task_id": req["task_id"], "prompt": prompt,
                           "context": req.get("context", {})}, ensure_ascii=False).encode("utf-8")
        http_req = urllib.request.Request(self.webhook, data=body, method="POST",
                                          headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(http_req, timeout=300) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict) and "summary" in payload:
            text = str(payload.get("text") or "")
            return {"summary": payload["summary"], "content": payload.get("content", text),
                    "data": payload["data"], "evidence": payload.get("evidence", []), "confidence": None,
                    "engine": "real", **_base_cost(req, text or payload["summary"], prompt)}
        text = str(payload.get("text") or payload.get("content") or "") if isinstance(payload, dict) else str(payload)
        parsed = parse_structured(req["action"], text)
        out = {"summary": "", "content": parsed["content"], "data": parsed["data"],
               "evidence": parsed["evidence"], "confidence": None, "engine": "real",
               **_base_cost(req, text, prompt)}
        out["summary"] = _auto_summary(req, out)
        return out

    # ------------------------------------------------------------ Mock
    def _mock(self, req: dict) -> dict:
        action = req["action"]
        ctx = req.get("context", {})
        topic = ctx.get("topic") or DEFAULT_TOPIC
        if action == "brief":
            if _is_default(topic):
                data = {
                    "title": DEFAULT_TOPIC,
                    "audience": "中小企业业务负责人与数字化负责人",
                    "purpose": "帮助读者判断从试点走向规模化需要具备的条件，并给出一条可分阶段执行的路线",
                    "tone": "专业、克制、具体；少用术语，不写营销腔",
                    "length_target": 1600, "deadline": "2026-12-27", "sensitive_sections": ["s3"],
                    "assumptions": [
                        "读者没有专职算法团队，但有可用的业务系统与一线负责人",
                        "不比较具体厂商报价，避免时效性偏差",
                        "s3 涉及内部客户访谈与实施数据，按“保密（red）”处理，仅由本地模型执笔",
                    ],
                    "questions_for_human": ["是否需要加入具体厂商的报价对比？（默认不加）"],
                }
            else:
                data = {
                    "title": topic, "audience": "对该主题感兴趣的业务负责人与从业者",
                    "purpose": f"帮助读者建立关于“{topic}”的判断框架，并给出可分阶段执行的行动建议",
                    "tone": "专业、克制、具体；少用术语，不写营销腔", "length_target": 1600,
                    "deadline": "2026-12-27", "sensitive_sections": ["s3"],
                    "assumptions": ["读者没有专职研究团队，希望获得可直接执行的建议",
                                    "不比较具体厂商报价，避免时效性偏差",
                                    "s3 涉及内部访谈与实施数据，按“保密（red）”处理，仅由本地模型执笔"],
                    "questions_for_human": ["是否需要加入具体案例或报价对比？（默认不加）"],
                }
            content = _brief_to_md(data)
            return {"summary": f"Brief v1：读者为{data['audience']}，约 {data['length_target']} 字；s3 标记为保密（仅本地模型）",
                    "content": content, "data": data, "evidence": [], "confidence": 0.82, "engine": "mock",
                    **_base_cost(req, content)}
        if action == "collect":
            base = self._mock({**req, "action": "research"})
            cards = mock_sources(topic, self.id)
            ev = bind_evidence(base.get("evidence") or [])
            content = base["content"] + "\n\n" + _sources_to_md(cards)
            n_forbidden = sum(1 for c in cards if c.get("rights") == "forbidden")
            return {"summary": f"采集完成：{len(cards)} 张采集卡（网络/报纸/杂志/论坛），{len(ev)} 条证据线索"
                               + (f"；{n_forbidden} 张来源不明已标禁用" if n_forbidden else ""),
                    "content": content, "data": {"sources": cards}, "evidence": ev,
                    "confidence": 0.8, "engine": "mock", **_base_cost(req, content)}
        if action == "research":
            if _is_default(topic):
                ev = [e for e in _default_evidence() if e["origin"] == "workbuddy"]
                notes = "\n".join([
                    "## 公开信息与数据线索（WorkBuddy · 联网检索）", "",
                    "- 试点常见停滞点：单点试用未进入核心流程，场景选择偏大 [E1][E2]。",
                    "- 推广期最常见阻碍：数据分散、口径不统一 [E3]。",
                    "- 持续投入的相关因素：责任人、量化验收指标、固定复盘节奏 [E4]。", "",
                    "> 说明：演示模式下以上来源为占位（mock://），真实运行时由 WorkBuddy 联网检索并写入证据表。",
                ])
            else:
                ev = [e for e in _extra_evidence(topic) if e["origin"] == "workbuddy"]
                notes = "\n".join([
                    f"## 公开信息与数据线索（WorkBuddy · 联网检索）", "",
                    f"- 关于“{topic}”，公开讨论多、可复核的一手材料少 [E1]。",
                    "- 能把目标写成可验收指标的团队仍是少数 [E2]。",
                    "- 数据口径不统一是复盘中最常见的阻碍 [E3]；责任人与复盘节奏与持续推进强相关 [E4]。", "",
                    "> 说明：演示模式下以上来源为占位（mock://），真实运行时由 WorkBuddy 联网检索并写入证据表。",
                ])
            return {"summary": f"联网调研完成：整理 {len(ev)} 条证据（公开案例/实施复盘/访谈）",
                    "content": notes, "data": {}, "evidence": ev, "confidence": 0.78, "engine": "mock",
                    **_base_cost(req, notes)}
        if action == "review":
            res = mock_review(self.id, ctx)
            res.update({"engine": "mock", **_base_cost(req, res["summary"])})
            return res
        if action == "deliver":
            comp = ctx.get("compliance") or {}
            smap = ctx.get("source_map") or {}
            n_src, n_insp, n_refs = ctx.get("n_sources", 0), ctx.get("n_inspirations", 0), ctx.get("n_references", 0)
            data = {
                "summary": "交付包：Markdown 终稿 + 阅读版 HTML + 协作复盘报告 + 资料板/参考文献/证据与成本清单",
                "channels": ["本地文件包（final.md / article.html / run_report.html / bus.jsonl / manifest.json）",
                             "可选：导出 DOCX / PPT（由 WorkBuddy 文档技能完成）",
                             "可选：发布为网页或同步飞书云文档（只做镜像与通知，Hub 为真源）",
                             "可选：导出 .bib / CSL-JSON（供 Zettlr / Pandoc / Zotero 使用）",
                             "可选：Agent Mail 通知审阅人"],
                "checklist": [
                    {"item": f"资料板通过 G2：来源覆盖 {smap.get('type_coverage', '—')}，禁用来源已剔除，冲突已登记", "done": True},
                    {"item": f"灵感卡 {n_insp} 张：均带来源与使用边界（只借方法不借文字）", "done": True},
                    {"item": "终稿通过三审（结构 / 事实与文风 / 证据与交付）", "done": True},
                    {"item": "所有关键判断带 [E#] 证据锚点，参考文献按 GB/T 7714-2015 生成", "done": bool(n_refs)},
                    {"item": "本地合规检查通过（术语 / 引用 / 权利 / 参考文献 / 引文内控 / 禁用词 / AI 标识；原创性信号另行复核）",
                     "done": bool(comp.get("passed"))},
                    {"item": "已添加显式 AI 生成内容标识", "done": True},
                    {"item": "人类门禁 G3 已确认", "done": True},
                    {"item": "成本台账与 provenance 已归档", "done": True},
                ],
            }
            content = "## 交付清单\n\n" + "\n".join(f"- [{'x' if c['done'] else ' '}] {c['item']}" for c in data["checklist"]) + "\n\n## 可选交付通道\n\n" + "\n".join(f"- {ch}" for ch in data["channels"])
            return {"summary": "交付包已生成：终稿、参考文献、阅读版页面、协作复盘报告与清单", "content": content,
                    "data": data, "evidence": [], "confidence": 0.9, "engine": "mock", **_base_cost(req, content)}
        raise RuntimeError(f"WorkBuddy 不支持动作: {action}")


class _SDKNotInstalled(RuntimeError):
    """deepseek-harness-sdk 未安装：改走 OpenAI 兼容 HTTP 直连。"""


class DeepSeekHarnessAdapter(Participant):
    """DeepSeek Harness —— 主笔 / 研究员 / 统稿编辑。

    真实接入：pip install deepseek-harness-sdk
      export DEEPSEEK_API_KEY=...   # 可选 DSH_MODEL=deepseek-v4-flash / DSH_PROFILE=sdk-minimal
    每个任务用 session_id 绑定自己的会话，会话日志（JSONL）天然可作为审计轨迹。
    """

    id = "deepseek-harness"
    display = DISPLAY["deepseek-harness"]
    model_label = os.getenv("DSH_MODEL", "deepseek-v4-flash")

    card = {
        "id": "deepseek-harness",
        "role": "主笔 · 研究员 · 统稿编辑",
        "capabilities": ["deep_research", "outline", "draft", "structural_edit", "copyedit", "review"],
        "privacy_tier": "cloud",
        "transport": ["python-sdk", "headless-cli", "acp", "mcp"],
        "best_for": ["长文初稿与统稿", "多视角研究", "结构化评审", "程序化批量改写"],
        "weak_for": ["保密正文（改由本地模型执笔，或用本地部署的 DeepSeek 端点）"],
    }

    def __init__(self, mode: str = "mock"):
        self.mode = mode

    def invoke(self, req: dict) -> dict:
        if self.mode == "real":
            return self._real(req)
        if self.mode == "auto":
            try:
                return self._real(req)
            except Exception as exc:
                out = self._mock(req)
                out.update({"engine": "mock-fallback", "fallback_reason": str(exc)[:200]})
                return out
        return self._mock(req)

    # ------------------------------------------------------------ 真实接入
    def _chat_completions(self, prompt: str) -> tuple[str, dict]:
        """OpenAI 兼容的 Chat Completions 直连（只需 DEEPSEEK_API_KEY，不依赖 SDK）。

        可通过 DEEPSEEK_BASE_URL 指向任意 OpenAI 兼容端点（官方、代理或本地部署）。
        """
        api_key = os.getenv("DEEPSEEK_API_KEY") or ""
        if not api_key:
            raise RuntimeError("未配置 DEEPSEEK_API_KEY")
        base = (os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")
        url = f"{base}/chat/completions"
        body = json.dumps({
            "model": os.getenv("DSH_MODEL") or "deepseek-chat",
            "messages": [
                {"role": "system", "content": "你是严谨的中文写作者、研究员与编辑。严格按用户指令输出；需要 JSON 时只输出 JSON，不要解释。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": float(os.getenv("DSH_TEMPERATURE") or "0.3"),
            "stream": False,
        }, ensure_ascii=False).encode("utf-8")
        http_req = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(http_req, timeout=int(os.getenv("DSH_TIMEOUT") or "300")) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "ignore")[:300]
            except Exception:
                pass
            raise RuntimeError(f"DeepSeek API 返回 HTTP {exc.code}：{detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"无法连接 DeepSeek API：{base}（{exc}）") from exc
        choices = payload.get("choices") or []
        text = (((choices[0] or {}).get("message") or {}).get("content")) if choices else ""
        if not text or not str(text).strip():
            raise RuntimeError("DeepSeek API 返回为空")
        return str(text), (payload.get("usage") or {})

    def _run_sdk(self, prompt: str, session_id: str) -> str:
        try:
            from deepseek_harness import DeepSeekHarness  # type: ignore
        except Exception:  # SDK 未安装 → 交给 HTTP 直连
            raise _SDKNotInstalled()
        workspace = Path(os.getenv("DSH_WORKSPACE", ".dsh-workspace")).resolve()
        home = Path(os.getenv("DSH_HOME", ".dsh-home")).resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        home.mkdir(parents=True, exist_ok=True)
        with DeepSeekHarness(
            provider=os.getenv("DSH_PROVIDER", "deepseek-official"),
            model=os.getenv("DSH_MODEL", "deepseek-v4-flash"),
            max_tokens=int(os.getenv("DSH_MAX_TOKENS", "8192")),
            cwd=str(workspace), dsh_home=str(home),
            profile=os.getenv("DSH_PROFILE", "sdk-minimal"),
        ) as harness:
            result = harness.run(prompt, session_id=session_id)
        text = getattr(result, "final_response", None)
        return text if isinstance(text, str) and text.strip() else str(result)

    def _real(self, req: dict) -> dict:
        prompt = build_prompt(req)
        usage: dict = {}
        try:
            text = self._run_sdk(prompt, session_id=f"inkweave-{req['task_id']}")
        except _SDKNotInstalled:
            text, usage = self._chat_completions(prompt)  # SDK 未装 → OpenAI 兼容 HTTP 直连
        parsed = parse_structured(req["action"], text)
        tin = int(usage.get("prompt_tokens") or approx_tokens(prompt))
        tout = int(usage.get("completion_tokens") or approx_tokens(text))
        out = {"summary": "", "content": parsed["content"], "data": parsed["data"],
               "evidence": parsed["evidence"], "confidence": None, "engine": "real",
               "usd": None, "estimated": not bool(usage),
               "tokens_in": tin, "tokens_out": tout}
        out["summary"] = _auto_summary(req, out)
        return out

    # ------------------------------------------------------------ Mock
    def _mock(self, req: dict) -> dict:
        action = req["action"]
        ctx = req.get("context", {})
        topic = (ctx.get("brief") or {}).get("title") or DEFAULT_TOPIC
        if action == "research":
            if _is_default(topic):
                ev = [e for e in _default_evidence() if e["origin"] == self.id]
                notes = "\n".join([
                    "## 多视角提问笔记（DeepSeek Harness · STORM 式提问）", "",
                    "- **实践者视角**：如果只能改一件事，先改流程还是先换模型？→ 先把智能体当作流程里的一个岗位，再谈选型 [E5]。",
                    "- **怀疑者视角**：什么情况下引入智能体反而更贵？→ 忽略复核与异常处理时，单任务成本会被系统性低估 [E6]。",
                    "- **经济学视角**：该按调用单价还是按任务核算？→ 按单任务完成成本核算 [E6]。",
                    "- **合规视角**：哪些约束必须前置？→ 权限、审计与数据出域约束要在流程设计阶段就写入 [E7]。",
                    "- **一线使用者视角**：他们真正在意什么？→ 少填表、少切换系统（与本地知识库访谈结论一致，见 E8）。", "",
                    "> 说明：演示模式下以上来源为占位（mock://），真实运行时由 DeepSeek Harness 的研究子代理检索并写入证据表。",
                ])
            else:
                ev = [e for e in _extra_evidence(topic) if e["origin"] == self.id]
                notes = "\n".join([
                    "## 多视角提问笔记（DeepSeek Harness · STORM 式提问）", "",
                    f"- **实践者视角**：推进“{topic}”时最该先改什么？→ 先改流程与验收，再谈工具 [E5]。",
                    "- **怀疑者视角**：什么情况下投入会打水漂？→ 忽略复核与异常处理时，单任务成本会被低估 [E6]。",
                    "- **经济学视角**：按单价还是按任务核算？→ 按单任务完成成本核算 [E6]。",
                    "- **合规视角**：哪些约束要前置？→ 权限、审计与数据出域约束要提前写入流程 [E7]。",
                    "- **一线使用者视角**：他们真正在意什么？→ 少填表、少切换系统（与本地知识库访谈结论一致）。", "",
                    "> 说明：演示模式下以上来源为占位（mock://），真实运行时由 DeepSeek Harness 的研究子代理检索并写入证据表。",
                ])
            return {"summary": "多视角研究完成：5 个视角 → 3 条研究证据（流程岗位化、单任务成本、合规前置）",
                    "content": notes, "data": {}, "evidence": ev, "confidence": 0.8, "engine": "mock", **_base_cost(req, notes)}
        if action == "collect":
            base = self._mock({**req, "action": "research"})
            cards = mock_sources(topic, self.id)
            ev = bind_evidence(base.get("evidence") or [])
            types = "、".join(dict.fromkeys(SOURCE_TYPES.get(c["source_type"], c["source_type"]) for c in cards))
            content = base["content"] + "\n\n" + _sources_to_md(cards) + "\n\n> 提示：小说/影视类只登记拆书与拉片笔记，不存原文；专业书仅摘录短引 + 定位。"
            return {"summary": f"采集完成：{len(cards)} 张采集卡（{types}），{len(ev)} 条证据线索",
                    "content": content, "data": {"sources": cards}, "evidence": ev,
                    "confidence": 0.8, "engine": "mock", **_base_cost(req, content)}
        if action == "ideate":
            raw = mock_inspirations(topic)
            cards = bind_inspirations(raw, ctx.get("sources") or [])
            content = _inspirations_to_md(cards)
            kinds = "、".join(dict.fromkeys(INSPIRATION_KINDS.get(c["kind"], c["kind"]) for c in cards))
            brief = [{"kind": c["kind"], "title": c["title"], "derived_from": c["derived_from"], "use_for": c["use_for"]}
                     for c in cards]
            return {"summary": f"灵感策划完成：{len(cards)} 张卡（{kinds}），均绑定来源卡与使用边界",
                    "content": content, "data": {"inspirations": cards, "inspiration_brief": brief},
                    "evidence": [], "confidence": 0.82, "engine": "mock", **_base_cost(req, content)}
        if action == "classify":
            cards = ctx.get("sources") or []
            assignments = classify_cards(cards)
            low = [a["source_id"] for a in assignments if 0.5 <= a["confidence"] < 0.75]
            content = "\n".join(f"- {a['source_id']} {a['title'][:22]}… → {a['tags'].get('topic')}/{a['tags'].get('form')}"
                                f"/{'、'.join(a['tags'].get('function') or [])}（置信度 {a['confidence']:.2f}）" for a in assignments)
            return {"summary": f"分类完成：{len(assignments)} 张云卡已打标，低置信 {len(low)} 张转本地复核",
                    "content": content, "data": {"assignments": assignments, "low": low},
                    "evidence": [], "confidence": 0.8, "engine": "mock", **_base_cost(req, content)}
        if action == "outline":
            sections = _default_sections() if _is_default(topic) else _generic_sections(topic)
            sensitive = set((ctx.get("brief") or {}).get("sensitive_sections") or [])
            for sec in sections:
                if sec["id"] in sensitive:
                    sec["privacy"] = "red"
            content = _outline_to_md(sections)
            red = [s["id"] for s in sections if s.get("privacy") == "red"]
            return {"summary": f"大纲 v1：{len(sections)} 节、约 {sum(s['target_words'] for s in sections)} 字；保密标记 {','.join(red) or '无'}",
                    "content": content, "data": {"sections": sections}, "evidence": [], "confidence": 0.84,
                    "engine": "mock", **_base_cost(req, content)}
        if action == "draft":
            sec = ctx["section"]
            content = compose_section(sec, ctx.get("evidence") or [], round_no=1)
            chars = len(re.sub(r"\s", "", content))
            tag = "本地模型" if ctx.get("via") == "anythingllm" else "主笔"
            return {"summary": f"{tag}完成 {sec['id']}「{sec['title']}」第 1 稿（约 {chars} 字）",
                    "content": content, "data": {"section_id": sec["id"]}, "evidence": ctx.get("evidence") or [],
                    "confidence": 0.8, "engine": "mock", **_base_cost(req, content)}
        if action == "revise":
            sec = ctx["section"]
            content = compose_section(sec, ctx.get("evidence") or [], round_no=int(ctx.get("round", 2)))
            issues = ctx.get("issues") or []
            kinds = []
            text_all = " ".join(i.get("suggestion", "") for i in issues)
            if "机制" in text_all or "反例" in text_all:
                kinds.append("补机制解释")
            if "术语" in text_all:
                kinds.append("统一术语口径")
            if "口径" in text_all or "引用" in text_all:
                kinds.append("补引用限定语")
            detail = "、".join(kinds) or "补论证与限定语"
            chars = len(re.sub(r"\s", "", content))
            return {"summary": f"按 {len(issues)} 条评审意见修订 {sec['id']}「{sec['title']}」→ 第 2 稿（{detail}，约 {chars} 字）",
                    "content": content, "data": {"section_id": sec["id"], "addressed": [i.get("suggestion") for i in issues]},
                    "evidence": ctx.get("evidence") or [], "confidence": 0.82, "engine": "mock", **_base_cost(req, content)}
        if action == "review":
            res = mock_review(self.id, ctx)
            res.update({"engine": "mock", **_base_cost(req, res["summary"])})
            return res
        if action == "copyedit":
            brief = ctx.get("brief") or {}
            sections = ctx.get("sections") or []
            drafts = ctx.get("drafts") or {}
            order = ctx.get("order") or [{"id": s["id"], "kind": "public", "title": s["title"]} for s in sections]
            parts = []
            for item in order:
                if item.get("kind") == "confidential":
                    parts.append(item.get("marker") or f"<!-- inkweave:confidential:{item['id']} -->")
                elif drafts.get(item["id"]):
                    parts.append(drafts[item["id"]])
            body = "\n\n".join(parts)
            lead = (f"这份指南写给{brief.get('audience', '业务负责人')}。关于“{brief.get('title', topic)}”，它不打算罗列概念，"
                    "而是回答三个问题：现在卡在哪里、关键路径是什么、下一季度具体怎么做。"
                    "全文按“判断—现状—路径—账本—清单”的顺序展开，关键判断都标注了证据编号。")
            if _is_default(brief.get("title", topic)):
                closing = ("把智能体放进流程，而不是放进幻灯片。最简单的起点是：选一个窄场景，给它配上清晰的输入、可验收的输出和一位愿意复盘的负责人，"
                           "用四周时间跑通一次“人机协作 + 人工复核”的闭环，再决定要不要扩大。")
            else:
                closing = (f"回到“{brief.get('title', topic)}”本身：先从一个窄场景开始，给它配上清晰的输入、可验收的输出和一位愿意复盘的负责人，"
                           "用四周时间跑通一次“人机协作 + 人工复核”的闭环，再决定要不要扩大。")
            md = f"# {brief.get('title', topic)}\n\n{lead}\n\n{body}\n\n## 写在最后\n\n{closing}"
            words = len(re.sub(r"\s", "", md))
            return {"summary": f"统稿完成：补导语与结尾、统一节间过渡，全文约 {words} 字",
                    "content": md, "data": {"lead": lead, "closing": closing}, "evidence": [], "confidence": 0.85,
                    "engine": "mock", **_base_cost(req, md)}
        raise RuntimeError(f"DeepSeek Harness 不支持动作: {action}")


class AnythingLLMAdapter(Participant):
    """AnythingLLM（本地模型）—— 本地知识官 / 保密章节执笔 / 独立审校 / 离线兜底。

    真实接入：设置 ANYTHINGLLM_BASE_URL（默认 http://localhost:3001）与 ANYTHINGLLM_API_KEY，
    并在 AnythingLLM 中建好工作区（slug 由 ANYTHINGLLM_WORKSPACE 指定，默认 inkweave），
    上传项目资料并完成嵌入。调用的是 Developer API：
      POST /api/v1/workspace/{slug}/chat   {"message": "...", "mode": "query"}
    """

    id = "anythingllm"
    display = DISPLAY["anythingllm"]
    model_label = os.getenv("LOCAL_MODEL_LABEL", "local-llm")

    card = {
        "id": "anythingllm",
        "role": "本地知识官 · 保密章节执笔 · 独立审校 · 离线兜底",
        "capabilities": ["local_rag", "private_draft", "fact_consistency_review", "style_check", "offline_fallback"],
        "privacy_tier": "local-only",
        "transport": ["developer-api", "openai-compatible-endpoint", "mcp-client"],
        "best_for": ["保密/敏感正文", "内部资料检索（按工作区隔离）", "跨模型家族的独立评审", "断网兜底"],
        "weak_for": ["超长上下文的长文统稿（交给 DeepSeek Harness，本地只做校验）"],
    }

    def __init__(self, mode: str = "mock", base_url: str | None = None, api_key: str | None = None,
                 workspace: str | None = None):
        self.mode = mode
        self.base_url = (base_url or os.getenv("ANYTHINGLLM_BASE_URL") or "http://localhost:3001").rstrip("/")
        self.api_key = api_key or os.getenv("ANYTHINGLLM_API_KEY") or ""
        self.workspace = workspace or os.getenv("ANYTHINGLLM_WORKSPACE") or "inkweave"

    def invoke(self, req: dict) -> dict:
        if self.mode == "real":
            return self._real(req)
        if self.mode == "auto":
            try:
                return self._real(req)
            except Exception as exc:
                out = self._mock(req)
                out.update({"engine": "mock-fallback", "fallback_reason": str(exc)[:200]})
                return out
        return self._mock(req)

    # ------------------------------------------------------------ 真实接入
    def _chat(self, message: str, mode: str = "query") -> str:
        if not self.api_key:
            raise RuntimeError("未配置 ANYTHINGLLM_API_KEY")
        url = f"{self.base_url}/api/v1/workspace/{self.workspace}/chat"
        body = json.dumps({"message": message, "mode": mode}, ensure_ascii=False).encode("utf-8")
        http_req = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        })
        try:
            with urllib.request.urlopen(http_req, timeout=300) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"AnythingLLM 返回 HTTP {exc.code}（检查 API Key / workspace slug / 服务是否启动）") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"无法连接 AnythingLLM：{self.base_url}") from exc
        text = payload.get("textResponse") or payload.get("text") or ""
        if not text and isinstance(payload.get("response"), dict):
            text = payload["response"].get("text") or ""
        return str(text)

    def _real(self, req: dict) -> dict:
        prompt = build_prompt(req)
        text = self._chat(prompt)
        parsed = parse_structured(req["action"], text)
        out = {"summary": "", "content": parsed["content"], "data": parsed["data"],
               "evidence": parsed["evidence"], "confidence": None, "engine": "real",
               "usd": None, "estimated": False,
               "tokens_in": approx_tokens(prompt), "tokens_out": approx_tokens(text)}
        out["summary"] = _auto_summary(req, out)
        return out

    # ------------------------------------------------------------ Mock
    def _mock(self, req: dict) -> dict:
        action = req["action"]
        ctx = req.get("context", {})
        topic = (ctx.get("brief") or {}).get("title") or DEFAULT_TOPIC
        if action == "research":
            if _is_default(topic):
                ev = [e for e in _default_evidence() if e["origin"] == self.id]
                notes = "\n".join([
                    "## 本地知识库检索（AnythingLLM · 工作区 inkweave）", "",
                    "- 脱敏客户访谈纪要：一线团队更在意“少填表、少切换系统”，而不是模型参数规模 [E8]。",
                    "- 内部《内容发布规范》：对外稿件的案例与数据必须可追溯并标注口径 [E9]。",
                    "- 内部《术语表》：Agent 首次出现写作“智能体（Agent）”，PoC 写作“概念验证（PoC）” [E10]。", "",
                    "> 说明：演示模式下以上来源为占位（mock://kb/...），真实运行时由本地工作区检索返回带文档定位的片段。",
                ])
            else:
                ev = [e for e in _extra_evidence(topic) if e["origin"] == self.id]
                notes = "\n".join(
                    ["## 本地知识库检索（AnythingLLM · 工作区 inkweave）", ""]
                    + [f"- {e['claim']} [{e['id']}]（来源：{e['title']}）" for e in ev]
                    + ["", "> 说明：演示模式下以上来源为占位（mock://kb/...），真实运行时由本地工作区检索返回带文档定位的片段。"])
            return {"summary": "本地知识库检索完成：命中 3 条内部资料（访谈纪要 / 发布规范 / 术语表），全程不出本机",
                    "content": notes, "data": {}, "evidence": ev, "confidence": 0.83, "engine": "mock", **_base_cost(req, notes)}
        if action == "collect":
            base = self._mock({**req, "action": "research"})
            cards = mock_sources(topic, self.id)
            ev = bind_evidence(base.get("evidence") or [])
            content = base["content"] + "\n\n" + _sources_to_md(cards) + "\n\n> 提示：以上卡片默认 privacy=red，仅在本地工作区流转，不进云端上下文包。"
            return {"summary": f"本地采集完成：{len(cards)} 张采集卡（地方志 / 内部资料），{len(ev)} 条证据线索，全程不出本机",
                    "content": content, "data": {"sources": cards}, "evidence": ev,
                    "confidence": 0.83, "engine": "mock", **_base_cost(req, content)}
        if action == "classify":
            cards = ctx.get("sources") or []
            assignments = classify_cards(cards, local=True)
            content = "\n".join(f"- {a['source_id']} {a['title'][:22]}… → {a['tags'].get('form')}/"
                                f"{'、'.join(a['tags'].get('function') or [])}（置信度 {a['confidence']:.2f}）" for a in assignments)
            return {"summary": f"本地分类完成：{len(assignments)} 张保密卡已打标（本地模型，正文不出本机）",
                    "content": content, "data": {"assignments": assignments},
                    "evidence": [], "confidence": 0.85, "engine": "mock", **_base_cost(req, content)}
        if action == "recheck":
            low = ctx.get("low") or []
            results = recheck_cards(low)
            agree = sum(1 for r in results if r["agree"])
            content = "\n".join(f"- {r['source_id']}：{'一致' if r['agree'] else '分歧'}（{r['confidence']:.2f}）— {r['note']}"
                                for r in results)
            return {"summary": f"本地盲复核完成：{len(results)} 张低置信卡，{agree} 张一致、{len(results) - agree} 张分歧转人工抽检",
                    "content": content, "data": {"rechecks": results},
                    "evidence": [], "confidence": 0.84, "engine": "mock", **_base_cost(req, content)}
        if action == "normalize":
            cards = ctx.get("sources") or []
            updates = [normalize_card(c) for c in cards]
            conflicts = build_conflicts(cards)
            n_issue = sum(1 for u in updates if u["issues"])
            content = "## 规范结果（GB/T 7714-2015 引用串 + 权利裁定）\n\n" + "\n".join(
                f"- {u['source_id']}：{u['citation']}" + (f"｜提示：{'；'.join(u['issues'])}" if u["issues"] else "")
                for u in updates)
            if conflicts:
                content += "\n\n## 冲突登记\n\n" + "\n".join(
                    f"- {c['id']}：{c['source_a']}「{c['claim_a']}」 vs {c['source_b']}「{c['claim_b']}」→ {c['resolution']}"
                    f"（{c['likely_reason']}）" for c in conflicts)
            return {"summary": f"规范完成：{len(updates)} 张卡的引用与权利裁定，{n_issue} 张有提示，登记冲突 {len(conflicts)} 项",
                    "content": content, "data": {"updates": updates, "conflicts": conflicts},
                    "evidence": [], "confidence": 0.86, "engine": "mock", **_base_cost(req, content)}
        if action == "draft":
            sec = ctx["section"]
            content = compose_section(sec, ctx.get("evidence") or [], round_no=1)
            chars = len(re.sub(r"\s", "", content))
            return {"summary": f"本地模型完成保密章节 {sec['id']}「{sec['title']}」第 1 稿（约 {chars} 字，正文未出本机）",
                    "content": content, "data": {"section_id": sec["id"], "privacy": "red"},
                    "evidence": ctx.get("evidence") or [], "confidence": 0.79, "engine": "mock", **_base_cost(req, content)}
        if action == "revise":
            sec = ctx["section"]
            content = compose_section(sec, ctx.get("evidence") or [], round_no=int(ctx.get("round", 2)))
            issues = ctx.get("issues") or []
            chars = len(re.sub(r"\s", "", content))
            return {"summary": f"本地模型按 {len(issues)} 条评审意见修订 {sec['id']} → 第 2 稿（补机制与口径说明，约 {chars} 字）",
                    "content": content, "data": {"section_id": sec["id"], "addressed": [i.get("suggestion") for i in issues]},
                    "evidence": ctx.get("evidence") or [], "confidence": 0.8, "engine": "mock", **_base_cost(req, content)}
        if action == "review":
            res = mock_review(self.id, ctx)
            res.update({"engine": "mock", **_base_cost(req, res["summary"])})
            return res
        if action == "compliance":
            data = compliance_checks(ctx.get("article") or "", ctx.get("glossary") or [], ctx.get("evidence") or [],
                                     ctx.get("sources") or [], ctx.get("banned_words") or BANNED_WORDS)
            content = "## 发布合规检查（本地）\n\n" + "\n".join(
                f"- [{'~' if c.get('advisory') else ('x' if c['passed'] else ' ')}] {c['rule']} —— {c['note']}"
                for c in data["checks"])
            if data.get("review_required"):
                content += "\n\n## 需人工复核（不阻断，但不得静默放行）\n\n" + "\n".join(
                    f"- {x}" for x in data["review_required"])
            hard = [c for c in data["checks"] if not c.get("advisory")]
            ok = sum(1 for c in hard if c["passed"])
            return {"summary": f"本地合规检查{'通过' if data['passed'] else '未通过'}（硬检查 {ok}/{len(hard)} + 1 项原创性信号）："
                              f"术语、引用、权利、参考文献、引文内控、禁用词、AI 标识",
                    "content": content, "data": data, "evidence": [], "confidence": 0.86, "engine": "mock",
                    **_base_cost(req, content)}
        raise RuntimeError(f"AnythingLLM 不支持动作: {action}")


def _auto_summary(req: dict, out: dict) -> str:
    """真实模式下没有人工摘要时，从结果里提炼一条 ≤120 字的消息摘要。"""
    action = req["action"]
    data = out.get("data") or {}
    if action == "review":
        comps = [weighted_score(v) for v in (data.get("scores") or {}).values() if isinstance(v, dict)]
        if comps:
            mean = sum(comps) / len(comps)
            return f"评审完成：综合 {mean:.1f} 分，问题 {len(data.get('issues') or [])} 条"
    if action == "outline":
        n = len(data.get("sections") or [])
        return f"大纲完成：共 {n} 节"
    if action == "brief":
        return f"Brief 完成：{data.get('audience', '')}，约 {data.get('length_target', '')} 字"
    if action == "collect":
        return f"采集完成：{len(data.get('sources') or [])} 张采集卡"
    if action == "ideate":
        return f"灵感策划完成：{len(data.get('inspirations') or [])} 张灵感卡"
    if action == "classify":
        return f"分类完成：{len(data.get('assignments') or [])} 张卡已打标"
    if action == "recheck":
        return f"复核完成：{len(data.get('rechecks') or [])} 张低置信卡"
    if action == "normalize":
        return f"规范完成：{len(data.get('updates') or [])} 张卡，冲突 {len(data.get('conflicts') or [])} 项"
    if action == "compliance":
        return f"合规检查{'通过' if data.get('passed') else '未通过'}（{len(data.get('checks') or [])} 项）"
    body = (out.get("content") or "").strip().replace("\n", " ")
    n = len(re.sub(r"\s", "", body))
    return (f"{action} 完成，约 {n} 字" if n else f"{action} 完成")[:120]


# ============================================================================
# 四、装配入口
# ============================================================================

def _resolve_mode(requested: str, available: bool, name: str, hint: str) -> str:
    if requested == "mock":
        return "mock"
    if requested == "auto":
        return "real" if available else "mock"
    if requested == "real":
        if not available:
            raise RuntimeError(f"real 模式下 {name} 缺少配置：{hint}")
        return "real"
    raise ValueError(f"未知 mode: {requested}")


def build_participants(mode: str = "mock") -> dict[str, Participant]:
    """根据运行模式装配三个参与方。mode ∈ {mock, auto, real}。"""
    wb_available = bool(os.getenv("WORKBUDDY_WEBHOOK_URL"))
    wb_mode = _resolve_mode(mode, wb_available, "WorkBuddy", "请设置 WORKBUDDY_WEBHOOK_URL（或改用 auto / mock）")
    dsh_available = bool(os.getenv("DEEPSEEK_API_KEY")) or bool(os.getenv("DSH_READY"))
    dsh_mode = _resolve_mode(mode, dsh_available, "DeepSeek Harness", "请配置 DEEPSEEK_API_KEY 并安装 deepseek-harness-sdk")
    al_available = bool(os.getenv("ANYTHINGLLM_API_KEY"))
    al_mode = _resolve_mode(mode, al_available, "AnythingLLM", "请配置 ANYTHINGLLM_API_KEY 与 ANYTHINGLLM_BASE_URL")
    participants: dict[str, Participant] = {
        "workbuddy": WorkBuddyAdapter(mode=wb_mode),
        "deepseek-harness": DeepSeekHarnessAdapter(mode=dsh_mode),
        "anythingllm": AnythingLLMAdapter(mode=al_mode),
    }
    for p in participants.values():
        if p.mode == "real":
            p.model_label = {"workbuddy": "workbuddy", "deepseek-harness": os.getenv("DSH_MODEL", "deepseek-v4-flash"),
                             "anythingllm": os.getenv("LOCAL_MODEL_LABEL", "local-llm")}[p.id]
    return participants
