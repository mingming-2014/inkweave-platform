"""输出渲染：阅读版文章 HTML、协作复盘报告 HTML、落盘导出。全部标准库实现。"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from .library import INSPIRATION_KINDS, RIGHTS, SOURCE_LEVEL, SOURCE_TYPES

SENDER_META = {
    "director": ("导演", "s-dir"),
    "workbuddy": ("WorkBuddy", "s-wb"),
    "deepseek-harness": ("DeepSeek Harness", "s-dsh"),
    "anythingllm": ("AnythingLLM · 本地", "s-al"),
    "human": ("人类主编", "s-human"),
}
KIND_LABEL = {
    "task.assigned": "派活", "proposal": "提交", "critique": "评审", "patch": "修订",
    "vote": "表决", "question": "提问", "answer": "答复", "decision": "裁决",
    "artifact.published": "发布", "handoff": "交接", "heartbeat": "心跳",
    "source.registered": "资料入库", "insight.proposed": "灵感", "norm.flagged": "规范",
}
KIND_CLASS = {
    "task.assigned": "k-task", "proposal": "k-prop", "critique": "k-crit", "patch": "k-patch",
    "vote": "k-vote", "decision": "k-dec", "artifact.published": "k-art", "handoff": "k-handoff",
    "question": "k-q", "answer": "k-a", "heartbeat": "k-hb",
    "source.registered": "k-src", "insight.proposed": "k-ins", "norm.flagged": "k-norm",
}
SOURCE_TYPE_ORDER = ["novel", "film_tv", "forum", "newspaper", "magazine", "local_gazetteer",
                     "professional_book", "web", "internal"]


# --------------------------------------------------------------------------- Markdown 极简渲染
def _inline(text: str) -> str:
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\[(E\d+)\]", r'<sup class="cite">[\1]</sup>', t)
    return t


def md_to_html(md: str) -> str:
    blocks = [b.strip() for b in re.split(r"\n\s*\n", md or "") if b.strip()]
    out: list[str] = []
    in_list = False
    for b in blocks:
        if b.strip() == "---":
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append("<hr>")
            continue
        if b.startswith("- ") or b.startswith("* "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            for ln in b.split("\n"):
                ln = ln.strip()
                if ln:
                    out.append(f"<li>{_inline(re.sub(r'^[-*]\s+', '', ln))}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if b.startswith("### "):
            out.append(f"<h3>{_inline(b[4:])}</h3>")
        elif b.startswith("## "):
            out.append(f"<h2>{_inline(b[3:])}</h2>")
        elif b.startswith("# "):
            out.append(f"<h1>{_inline(b[2:])}</h1>")
        elif b.startswith("> "):
            out.append(f"<blockquote>{_inline(b[2:])}</blockquote>")
        else:
            out.append(f"<p>{_inline(b)}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


# --------------------------------------------------------------------------- 文章页
def article_html(manifest: dict, final_md: str) -> str:
    body = md_to_html(final_md)
    rounds = manifest.get("rounds") or []
    overall = rounds[-1]["overall"] if rounds else "—"
    writers = sorted({s["writer"] for s in manifest.get("sections", []) if s.get("writer")})
    writer_txt = " / ".join(SENDER_META.get(w, (w, ""))[0] for w in writers)
    smap = manifest.get("source_map") or {}
    n_refs = len(manifest.get("references") or [])
    mock_note = ""
    if any("mock" in e for e in manifest.get("engines_used", [])):
        mock_note = " · 演示模式：正文由占位生成器产出，证据与来源为 mock 占位，仅用于验证协作链路"
    footer = (f"本文由 InkWeave 多模型协同流水线生成：资料 {len(manifest.get('sources') or [])} 张卡"
              f"（外部来源覆盖 {smap.get('type_coverage', '—')}）· 灵感卡 {len(manifest.get('inspirations') or [])} 张 · "
              f"参考文献 {n_refs} 条（GB/T 7714-2015）· 执笔 {writer_txt} · 统稿 DeepSeek Harness · "
              f"合规检查 AnythingLLM（本地）· 调研与交付 WorkBuddy。评审 {len(rounds)} 轮，综合 {overall} 分{mock_note}。")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(manifest.get('title', ''))}</title>
<style>
  :root {{ --paper:#f1ede4; --card:#fffdf8; --ink:#1f2328; --muted:#6b6558; --accent:#9a3412; --cite:#1d4ed8; --line:#e7e0d2; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--paper); color:var(--ink);
    font-family:"Songti SC","Noto Serif SC","Source Han Serif SC",Georgia,"Times New Roman",serif; }}
  .wrap {{ max-width:760px; margin:0 auto; padding:56px 22px 80px; }}
  article {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:52px 56px 44px;
    box-shadow:0 12px 40px rgba(60,40,10,.08); }}
  h1 {{ font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; font-size:30px; line-height:1.35;
    margin:0 0 22px; letter-spacing:.5px; }}
  h1::after {{ content:""; display:block; width:56px; height:3px; background:var(--accent); margin-top:16px; border-radius:2px; }}
  h2 {{ font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; font-size:21px; margin:38px 0 14px;
    padding-left:12px; border-left:4px solid var(--accent); line-height:1.4; }}
  h3 {{ font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; font-size:17px; margin:26px 0 10px; }}
  p {{ font-size:17.5px; line-height:1.95; margin:0 0 18px; text-align:justify; }}
  strong {{ font-weight:700; }}
  .cite {{ color:var(--cite); font-size:11px; font-family:ui-monospace,Menlo,monospace; margin-left:2px; }}
  blockquote {{ margin:0 0 18px; padding:10px 16px; border-left:3px solid #c9bda6; color:var(--muted); background:#faf6ec; }}
  ul {{ margin:0 0 18px; padding-left:22px; }} li {{ font-size:17px; line-height:1.9; }}
  code {{ font-family:ui-monospace,Menlo,monospace; font-size:.9em; background:#f3ecdd; padding:1px 5px; border-radius:4px; }}
  hr {{ border:none; border-top:1px solid var(--line); margin:34px 0 22px; }}
  .meta {{ max-width:760px; margin:18px auto 0; color:var(--muted); font-size:12.5px; line-height:1.7;
    font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif; padding:0 24px; text-align:center; }}
  .meta b {{ color:var(--accent); font-weight:600; }}
  @media (max-width:600px) {{ article {{ padding:30px 22px; }} h1 {{ font-size:24px; }} p {{ font-size:16px; }} }}
</style>
</head>
<body>
<article>
{body}
</article>
<div class="meta">
  <div><b>InkWeave · 合笔</b> ｜ 协同写作产物 · 项目 <code>{html.escape(manifest.get('project_id', ''))}</code></div>
  <div>{html.escape(footer)}</div>
</div>
</body>
</html>
"""


# --------------------------------------------------------------------------- 协作复盘报告
def _num(v, digits: int = 1) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.{digits}f}"
    except Exception:
        return html.escape(str(v))


def _pct(v) -> str:
    try:
        return f"{float(v) * 100:.0f}%"
    except Exception:
        return "—"


def _chip(text: str, cls: str = "") -> str:
    return f'<span class="chip {cls}">{html.escape(str(text))}</span>'


def _sender_badge(sender: str) -> str:
    name, cls = SENDER_META.get(sender, (sender, "s-dir"))
    return f'<span class="badge {cls}">{html.escape(name)}</span>'


def run_report_html(manifest: dict, messages: list[dict], artifacts: list[dict], reviews: list[dict]) -> str:
    rounds = manifest.get("rounds") or []
    sections = manifest.get("sections") or []
    cost = manifest.get("cost") or {}
    r1 = rounds[0]["overall"] if rounds else None
    rl = rounds[-1]["overall"] if rounds else None
    delta = (rl - r1) if (rounds and len(rounds) > 1) else None
    engines = manifest.get("engines_used") or []
    is_mock = any("mock" in e for e in engines)

    srcs = manifest.get("sources") or []
    smap = manifest.get("source_map") or {}
    classification = manifest.get("classification") or {}
    cmet = classification.get("metrics") or {}
    human_queue = classification.get("human_queue") or []
    rechecks = classification.get("rechecks") or []
    inspirations = manifest.get("inspirations") or []
    conflicts = manifest.get("conflicts") or []
    catalog = manifest.get("catalog") or {}
    comp = manifest.get("compliance") or {}
    refs = manifest.get("references") or []
    retro = manifest.get("retrospective") or {}

    # ---- 参与者卡片
    p_cards = []
    for pid, p in (manifest.get("participants") or {}).items():
        card = p.get("card") or {}
        mode_cls = "m-real" if p.get("mode") == "real" else "m-mock"
        caps = "".join(_chip(c, "chip-soft") for c in (card.get("capabilities") or [])[:6])
        p_cards.append(f"""
        <div class="pcard">
          <div class="phead">{_sender_badge(pid)}<span class="mode {mode_cls}">{html.escape(str(p.get('mode')))}</span></div>
          <div class="prole">{html.escape(card.get('role', ''))}</div>
          <div class="plabel">模型 / 端点</div>
          <div class="pval mono">{html.escape(str(p.get('model', '')))}</div>
          <div class="plabel">接入面</div>
          <div class="pval">{html.escape(' · '.join(card.get('transport') or []))}</div>
          <div class="plabel">能力</div><div class="caps">{caps}</div>
        </div>""")

    # ---- 资料板：来源覆盖 / 权利 / 可信度
    by_type = smap.get("by_type") or {}
    cov_cells = []
    for k in SOURCE_TYPE_ORDER:
        n = int(by_type.get(k, 0))
        cov_cells.append(f'<div class="cov {"cov-on" if n else "cov-off"}"><div class="cov-n">{n}</div>'
                         f'<div class="cov-t">{html.escape(SOURCE_TYPES[k])}</div></div>')
    gaps = smap.get("gaps") or []
    gaps_html = (f'<div class="small muted">缺口：{html.escape("；".join(gaps))}</div>' if gaps
                 else '<div class="small" style="color:#166534;">覆盖缺口：无（八类外部来源均已覆盖）</div>')
    by_rights = smap.get("by_rights") or {}
    rights_chips = "".join(
        _chip(f"{RIGHTS.get(k, k)} {v}", "priv-red" if k in ("forbidden", "inspiration-only") else "priv-green")
        for k, v in by_rights.items())
    cred_hist = smap.get("credibility_hist") or {}
    cred_txt = " · ".join(f"C{k}×{v}" for k, v in cred_hist.items())
    conf_rows = []
    for c in conflicts:
        conf_rows.append(
            f"<tr><td class='mono'>{html.escape(c.get('id', ''))}</td>"
            f"<td class='small'>“{html.escape(c.get('claim_a', ''))}”（{html.escape(c.get('source_a', ''))} {html.escape(c.get('title_a', ''))}）"
            f"<br>vs<br>“{html.escape(c.get('claim_b', ''))}”（{html.escape(c.get('source_b', ''))} {html.escape(c.get('title_b', ''))}）</td>"
            f"<td class='small muted'>{html.escape(c.get('likely_reason', ''))}<br>建议：{html.escape(c.get('suggestion', ''))}</td>"
            f"<td>{_chip(c.get('resolution', ''), 'verdict-rev')}</td></tr>")
    conflicts_html = (f"""<table><thead><tr><th>编号</th><th>冲突双方</th><th>可能原因与处理建议</th><th>状态</th></tr></thead>
        <tbody>{''.join(conf_rows)}</tbody></table>""" if conf_rows
        else '<div class="small muted">未发现需要登记的冲突。</div>')
    queue_rows = []
    for q in human_queue:
        init = q.get("initial") or {}
        queue_rows.append(f"<tr><td class='mono'>{html.escape(q.get('source_id', ''))}</td><td>{html.escape(q.get('title', ''))}</td>"
                          f"<td class='small'>{html.escape(str(init.get('function')))}（{_num(q.get('initial_confidence'), 2)}）</td>"
                          f"<td class='small'>{html.escape(str((q.get('local') or {}).get('function')))}（{_num(q.get('local_confidence'), 2)}）</td>"
                          f"<td class='small muted'>{html.escape(q.get('note', ''))}</td></tr>")
    queue_html = (f"""<table><thead><tr><th>卡片</th><th>标题</th><th>初判用途（置信度）</th><th>本地复核用途（置信度）</th><th>分歧说明</th></tr></thead>
        <tbody>{''.join(queue_rows)}</tbody></table>""" if queue_rows
        else '<div class="small muted">本次无人工抽检项。</div>')
    recheck_txt = "；".join(f"{r.get('source_id')}：{'一致' if r.get('agree') else '分歧'}" for r in rechecks) or "无"

    # ---- 灵感卡
    insp_rows = []
    for i in inspirations:
        insp_rows.append(
            f"<tr><td class='mono'>{html.escape(i.get('id', ''))}</td>"
            f"<td>{_chip(INSPIRATION_KINDS.get(i.get('kind'), i.get('kind')), 'chip-soft')}</td>"
            f"<td><b>{html.escape(i.get('title', ''))}</b><div class='small muted'>{html.escape(i.get('statement', ''))}</div>"
            f"<div class='small'>别这么用：{html.escape(i.get('caution', ''))}</div></td>"
            f"<td class='mono small'>{html.escape('、'.join(i.get('derived_from') or []))}</td>"
            f"<td class='small'>{html.escape('、'.join(i.get('use_for') or []))}</td>"
            f"<td class='num'>{_num(i.get('originality_distance'), 2)}</td></tr>")

    # ---- 评分卡
    score_rows = []
    n_rounds = len(rounds)
    for s in sections:
        cells = ""
        for r in range(n_rounds):
            v = s["score_by_round"][r] if r < len(s["score_by_round"]) else None
            cells += f'<td class="num">{_num(v)}</td>'
        if n_rounds == 1:
            cells += '<td class="num muted">—</td>'
        elif n_rounds == 2:
            cells += f'<td class="num up">{_num(s["score_by_round"][1] - s["score_by_round"][0])}</td>'
        else:
            cells += '<td class="num muted">—</td>'
        writer = SENDER_META.get(s.get("writer", ""), (s.get("writer", ""), ""))[0]
        priv = "保密 · 仅本地" if s.get("privacy") == "red" else "公开可上云"
        priv_cls = "priv-red" if s.get("privacy") == "red" else "priv-green"
        irefs = "、".join(s.get("inspiration_refs") or []) or "—"
        score_rows.append(f"""<tr>
          <td><span class="mono sid">{html.escape(s['id'])}</span> {html.escape(s['title'])}</td>
          <td>{html.escape(writer)}</td>
          <td>{_chip(priv, priv_cls)}</td>
          <td class="small mono">{html.escape(irefs)}</td>
          <td class="num">{s.get('words', '—')}</td>{cells}
        </tr>""")
    round_headers = "".join(f"<th class='num'>第 {r['round']} 轮</th>" for r in rounds) or "<th class='num'>初评</th>"
    if n_rounds == 1:
        round_headers += "<th class='num'>复评</th>"
    elif n_rounds == 2:
        round_headers += "<th class='num'>提升</th>"

    # ---- 评审团明细
    rev_rows = []
    for r in rounds:
        for rv in r.get("reviewers", []):
            rev_rows.append(f"""<tr><td>第 {r['round']} 轮</td><td>{_sender_badge(rv['reviewer'])}</td>
              <td class="num">{_num(rv['composite'])}</td><td>{_chip(rv['verdict'], 'verdict-ok' if rv['verdict'] == '通过' else 'verdict-rev')}</td>
              <td class="num">{rv['issues']}</td></tr>""")

    # ---- 消息时间线
    tl_rows = []
    for m in messages:
        sender = m.get("from", "")
        c = m.get("cost") or {}
        refs_html = "".join(f'<code class="ref">{html.escape(r)}</code>' for r in (m.get("artifact_refs") or []))
        cost_txt = ""
        if c:
            est = "≈" if c.get("estimated") else ""
            usd = f" · ${c['usd']:.4f}" if isinstance(c.get("usd"), (int, float)) and c.get("usd") else ""
            cost_txt = f'<span class="cost">{est}{c.get("tokens_in", 0)}→{c.get("tokens_out", 0)} tok{usd}</span>'
        payload = m.get("payload") or {}
        detail = html.escape(json.dumps(payload, ensure_ascii=False, indent=1)[:1400])
        to_txt = " → " + "、".join(SENDER_META.get(t, (t, ""))[0] for t in (m.get("to") or [])) if m.get("to") else ""
        priv_chip = _chip("red", "priv-red") if m.get("privacy") == "red" else ""
        tl_rows.append(f"""<div class="tl-row">
          <div class="tl-seq">{m.get('seq')}</div>
          <div class="tl-main">
            <div class="tl-top">{_sender_badge(sender)}<span class="to">{html.escape(to_txt)}</span>
              {_chip(KIND_LABEL.get(m.get('kind'), m.get('kind')), 'kind ' + KIND_CLASS.get(m.get('kind'), ''))}
              {priv_chip}{cost_txt}</div>
            <div class="tl-sum">{html.escape(m.get('summary', ''))}</div>
            {('<div class="tl-refs">' + refs_html + '</div>') if refs_html else ''}
            {('<details><summary>查看结构化载荷</summary><pre>' + detail + '</pre></details>') if payload else ''}
          </div>
        </div>""")

    # ---- 证据表
    ev_rows = []
    for e in manifest.get("evidence") or []:
        origin = SENDER_META.get(e.get("origin", ""), (e.get("origin", ""), ""))[0]
        priv = _chip("red", "priv-red") if e.get("privacy") == "red" else _chip("green", "priv-green")
        ev_rows.append(f"""<tr><td class="mono">{html.escape(e.get('id', ''))}</td>
          <td>{html.escape(e.get('claim', ''))}</td><td>{html.escape(origin)}</td>
          <td class="mono small">{html.escape(e.get('source_id', '—'))}</td><td>{priv}</td>
          <td class="mono small">{html.escape(e.get('citation') or e.get('source', ''))}</td></tr>""")
    dropped = manifest.get("dropped_evidence") or []
    drop_html = (f'<div class="note">已剔除不可引用线索：{html.escape("；".join(d.get("title", d.get("id", "")) for d in dropped))}</div>'
                 if dropped else "")

    # ---- 参考文献
    ref_rows = "".join(
        f"<tr><td class='mono'>[{r.get('no')}]</td><td class='small'>{html.escape(r.get('citation', ''))}</td>"
        f"<td class='mono small'>{html.escape(r.get('source_id', '—'))}</td>"
        f"<td class='mono small'>{html.escape('、'.join(r.get('evidence_ids') or []))}</td></tr>"
        for r in refs) or "<tr><td colspan='4' class='small muted'>正文未使用外部引用</td></tr>"

    # ---- 合规检查
    comp_rows = "".join(
        f"<tr><td>{'~' if c.get('advisory') else ('✔' if c.get('passed') else '✘')}</td>"
        f"<td>{html.escape(c.get('rule', ''))}</td>"
        f"<td class='small muted'>{html.escape(c.get('note', ''))}</td></tr>" for c in (comp.get("checks") or []))
    comp_ok = bool(comp.get("passed"))
    comp_hard = [c for c in (comp.get("checks") or []) if not c.get("advisory")]
    comp_adv = [c for c in (comp.get("checks") or []) if c.get("advisory")]
    comp_note = (f"硬检查{'通过' if comp_ok else '未通过'}：{sum(1 for c in comp_hard if c.get('passed'))}/{len(comp_hard)} 项"
                 + (f" · 风险信号 {len(comp_adv)} 项（~ 标记，仅提示复核）" if comp_adv else ""))
    review_req = comp.get("review_required") or []
    review_html = ("<div class='note' style='color:#92400e;'>需人工复核（不阻断自动流程，但不得静默放行）："
                   + html.escape("；".join(review_req)) + "</div>") if review_req else ""
    ql = comp.get("quote_ledger") or {}
    ql_html = ""
    if ql:
        th = ql.get("thresholds") or {}
        ql_html = (f"<div class='note'>引文台账（内部风险控制阈值，<b>不构成合法引用判断或安全港</b>；标注 "
                   f"<code>{html.escape(str(ql.get('policy_calibration', '')))}</code> 表示数值待真实样本校准）："
                   f"项目累计 <b>{ql.get('project_chars', 0)}</b> 字；阈值 单条 {th.get('single_char_limit')} / 作品 {th.get('work_char_limit')} "
                   f"/ 权利人 {th.get('holder_char_limit')} / 项目 {th.get('project_char_limit')} 字。</div>")

    # ---- 隐私降级评估（red → 云端）
    declass = manifest.get("declass") or {}
    d_props = declass.get("proposals") or []
    d_rows = "".join(
        f"<tr><td class='mono'>{html.escape(p.get('source_id', ''))}</td>"
        f"<td class='small'>{html.escape('、'.join(f"{f['kind']}「{f['sample']}」" for f in (p.get('findings') or [])) or '未命中敏感实体')}</td>"
        f"<td class='small mono'>{html.escape(json.dumps(p.get('brief') or {}, ensure_ascii=False))}</td>"
        f"<td>{_chip('待人工审批' if p.get('status') == 'pending_human' else p.get('status', ''), 'verdict-rev')}</td></tr>"
        for p in d_props)
    declass_html = (f"""<table><thead><tr><th>red 卡</th><th>重识别风险扫描（摘要/标题/引文）</th><th>最小出域字段（白名单）</th><th>状态</th></tr></thead>
        <tbody>{d_rows}</tbody></table>
        <div class="note">隐私降级规则：red 派生默认继承最高敏感级直到显式降级；降级 = 字段白名单 + 实体/PII 扫描 + <b>人工审批</b>（Agent/模型不能自批）+ 审计 + 可撤销。
        本次已批准 <b>{len(declass.get('approved') or [])}</b> 张；未批准的 red 卡在云端视图中只以匿名占位出现（不暴露卡号、标题、摘要、引文）。</div>"""
        if d_props else '<div class="small muted">无 red 来源，无需降级评估。</div>')

    # ---- 引用追溯链（MVP-A：人工导入卡也能逐条查回采集卡）
    tr_rows = manifest.get("_trace_rows") or []
    def _tr_row(r: dict) -> str:
        g = lambda k: html.escape(str(r.get(k) or ''))  # noqa: E731
        return (f"<tr><td class='mono small'>{g('section_id')}</td>"
                f"<td class='mono small'>[{g('evidence_id')}]</td>"
                f"<td class='mono small'>{g('source_id')}</td>"
                f"<td class='small'>{g('source_title')}<div class='small muted'>"
                f"{g('locator')} · {g('rights')}/{g('privacy')}"
                f"{' · ' + g('origin') if r.get('origin') else ''}</div></td>"
                f"<td class='mono small'>{html.escape(str(r.get('quote_hash') or '—'))}</td></tr>")
    tr_html = "".join(_tr_row(r) for r in tr_rows)
    tr_meta = manifest.get("trace") or {}
    imp_meta = manifest.get("import") or {}
    trace_html = (f"<h3 style='margin-top:14px;'>引用追溯链（正文 [E#] → 证据卡 → 采集卡；{tr_meta.get('rows_count', len(tr_rows))} 条可解析引用，"
                  f"未解析 {len(tr_meta.get('unresolved') or [])}，未被引用证据 {len(tr_meta.get('uncited_evidence') or [])}）</h3>"
                  + (f"<div class='note'>人工导入：新增 {len(imp_meta.get('added') or [])} 张（{'、'.join(imp_meta.get('added') or [])}），"
                     f"重复 {len(imp_meta.get('duplicates') or [])}，无效 {len(imp_meta.get('invalid') or [])} 行，其中 red {imp_meta.get('red', 0)} 张。</div>"
                     if imp_meta else "")
                  + "<table><thead><tr><th>章节</th><th>证据</th><th>来源卡</th><th>题名 / 定位 / 权利·隐私 / 来源</th><th>引文哈希</th></tr></thead>"
                  f"<tbody>{tr_html or '<tr><td colspan=5 class=small muted>无追溯数据</td></tr>'}</tbody></table>"
                  if tr_rows else "")

    # ---- 沉淀资产
    retro_cards = "".join(
        f"<div class='pcard'><div class='prole'>{html.escape(a.get('kind', ''))}</div><ul class='tight'>"
        + "".join(f"<li>{html.escape(str(x))}</li>" for x in a.get("items") or [])
        + "</ul></div>" for a in (retro.get("assets") or []))

    # ---- 决策
    dec_rows = []
    for d in manifest.get("decisions") or []:
        dec_rows.append(f"""<tr><td class="mono">{html.escape(d.get('gate', ''))}</td><td>{html.escape(d.get('question', ''))}</td>
          <td>{_chip(d.get('chosen', ''), 'verdict-ok')}</td><td class="small muted">{html.escape(d.get('rationale', ''))}</td></tr>""")

    # ---- 成本
    cost_rows = []
    for row in cost.get("by_participant") or []:
        cost_rows.append(f"""<tr><td>{_sender_badge(row['participant'])}</td><td class="num">{row['calls']}</td>
          <td class="num">{row['tin']}</td><td class="num">{row['tout']}</td></tr>""")
    tot = cost.get("total") or {}

    unresolved_html = ""
    if manifest.get("unresolved"):
        unresolved_html = f"""<div class="alert">仍有未达标章节：{html.escape(', '.join(manifest['unresolved']))}。建议人工审阅后再发布。</div>"""
    if not comp_ok and comp:
        unresolved_html += """<div class="alert" style="background:#fde8e8;border-color:#f3b4b4;color:#b91c1c;">合规检查未通过：请查看第 09 节的未通过项，修正后再交付。</div>"""

    # ---- 产物清单
    art_rows = "".join(
        f"""<tr><td class="mono small">{html.escape(a['ref'])}</td><td>{html.escape(SENDER_META.get(a['author'], (a['author'], ''))[0])}</td>
        <td class="num">{html.escape(str(a.get('version', '')))}</td><td class="num">{a.get('chars', '')}</td>
        <td class="small">{html.escape(a.get('summary', '') or '')}</td></tr>"""
        for a in artifacts)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>协作复盘报告 · {html.escape(manifest.get('title', ''))}</title>
<style>
  :root {{ --bg:#f5f3ee; --panel:#ffffff; --ink:#1c1917; --muted:#78716c; --line:#e7e2d9;
    --wb:#1d4ed8; --wb-bg:#e8efff; --dsh:#6d28d9; --dsh-bg:#f1eaff; --al:#047857; --al-bg:#e4f6ef;
    --dir:#b45309; --dir-bg:#fdf0dd; --human:#111827; --human-bg:#e9e9ec; --ok:#15803d; --rev:#b91c1c; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink);
    font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif; line-height:1.6; }}
  .wrap {{ max-width:1120px; margin:0 auto; padding:36px 22px 72px; }}
  header.top {{ display:flex; flex-wrap:wrap; justify-content:space-between; gap:16px; align-items:flex-end; margin-bottom:22px; }}
  .eyebrow {{ font-size:12px; letter-spacing:2.5px; color:var(--muted); font-weight:600; }}
  h1 {{ font-size:30px; line-height:1.3; margin:6px 0 8px; }}
  .meta-line {{ color:var(--muted); font-size:13px; display:flex; flex-wrap:wrap; gap:8px; }}
  .panel {{ background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:22px 24px; margin-bottom:18px;
    box-shadow:0 1px 2px rgba(28,25,23,.04); }}
  h2.sec {{ font-size:16px; margin:0 0 14px; display:flex; align-items:center; gap:8px; }}
  h2.sec .no {{ font-size:11px; color:var(--muted); font-family:ui-monospace,Menlo,monospace; font-weight:500; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; margin-bottom:18px; }}
  .kpi {{ background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:16px 18px; }}
  .kpi-label {{ font-size:12px; color:var(--muted); }}
  .kpi-num {{ font-size:30px; font-weight:700; letter-spacing:-.5px; margin-top:2px; }}
  .kpi-sub {{ font-size:12px; color:var(--muted); margin-top:2px; }}
  .badge {{ display:inline-block; font-size:12px; font-weight:600; padding:2px 9px; border-radius:999px; white-space:nowrap; }}
  .s-dir {{ color:var(--dir); background:var(--dir-bg); }} .s-wb {{ color:var(--wb); background:var(--wb-bg); }}
  .s-dsh {{ color:var(--dsh); background:var(--dsh-bg); }} .s-al {{ color:var(--al); background:var(--al-bg); }}
  .s-human {{ color:var(--human); background:var(--human-bg); }}
  .chip {{ display:inline-block; font-size:11.5px; padding:1px 8px; border-radius:999px; border:1px solid var(--line); background:#faf9f6; color:#44403c; white-space:nowrap; }}
  .chip-soft {{ background:#f4f1ea; border-color:transparent; margin:0 4px 4px 0; }}
  .kind {{ border:none; font-weight:600; }}
  .k-task {{ background:#fdf0dd; color:#9a3412; }} .k-prop {{ background:#e8efff; color:#1d4ed8; }}
  .k-crit {{ background:#fde8e8; color:#b91c1c; }} .k-patch {{ background:#f1eaff; color:#6d28d9; }}
  .k-art {{ background:#e4f6ef; color:#047857; }} .k-dec {{ background:#111827; color:#fff; }}
  .k-vote {{ background:#e4f6ef; color:#047857; }} .k-handoff {{ background:#e4f6ef; color:#047857; }}
  .k-q {{ background:#fff7d6; color:#92400e; }} .k-a {{ background:#eef2ff; color:#3730a3; }}
  .k-src {{ background:#e0f2fe; color:#075985; }} .k-ins {{ background:#f3e8ff; color:#6b21a8; }}
  .k-norm {{ background:#fef3c7; color:#92400e; }}
  .pcards {{ display:grid; grid-template-columns:repeat(3,1fr); gap:14px; margin-bottom:18px; }}
  .pcard {{ background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:18px 18px 14px; }}
  .phead {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:8px; }}
  .mode {{ font-size:11px; font-family:ui-monospace,Menlo,monospace; padding:1px 7px; border-radius:6px; }}
  .m-real {{ background:#dcfce7; color:#166534; }} .m-mock {{ background:#f1ede6; color:#78716c; }}
  .prole {{ font-weight:650; font-size:14.5px; margin-bottom:10px; }}
  .plabel {{ font-size:11px; color:var(--muted); margin-top:8px; }}
  .pval {{ font-size:13px; }} .mono {{ font-family:ui-monospace,SFMono-Regular,Menlo,monospace; }}
  .small {{ font-size:12px; }} .muted {{ color:var(--muted); }}
  table {{ width:100%; border-collapse:collapse; font-size:13.5px; }}
  th {{ text-align:left; font-size:12px; color:var(--muted); font-weight:600; padding:8px 10px; border-bottom:1px solid var(--line); white-space:nowrap; }}
  td {{ padding:9px 10px; border-bottom:1px solid #f0ece4; vertical-align:top; }}
  tr:last-child td {{ border-bottom:none; }}
  .num {{ text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }}
  .up {{ color:var(--ok); font-weight:600; }} .sid {{ color:var(--muted); }}
  .priv-red {{ color:#b91c1c; background:#fde8e8; border-color:transparent; }}
  .priv-green {{ color:#166534; background:#e7f6ec; border-color:transparent; }}
  .verdict-ok {{ color:#166534; background:#e7f6ec; border-color:transparent; }}
  .verdict-rev {{ color:#b91c1c; background:#fde8e8; border-color:transparent; }}
  .tl-row {{ display:flex; gap:12px; padding:11px 0; border-bottom:1px solid #f0ece4; }}
  .tl-row:last-child {{ border-bottom:none; }}
  .tl-seq {{ width:34px; flex:none; text-align:right; font-family:ui-monospace,Menlo,monospace; font-size:11.5px; color:#a8a29e; padding-top:4px; }}
  .tl-main {{ flex:1; min-width:0; }}
  .tl-top {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px; }}
  .to {{ font-size:12px; color:var(--muted); }}
  .cost {{ font-size:11px; color:#a8a29e; font-family:ui-monospace,Menlo,monospace; margin-left:auto; white-space:nowrap; }}
  .tl-sum {{ font-size:14px; margin-top:3px; }}
  .tl-refs {{ margin-top:4px; display:flex; flex-wrap:wrap; gap:6px; }}
  code.ref {{ font-size:11px; background:#f5f1e8; color:#57534e; padding:1px 6px; border-radius:5px; word-break:break-all; }}
  details {{ margin-top:5px; }} summary {{ font-size:12px; color:var(--muted); cursor:pointer; }}
  pre {{ background:#faf8f3; border:1px solid var(--line); border-radius:8px; padding:10px 12px; font-size:11.5px; overflow:auto; max-height:300px; margin:6px 0 0; }}
  .cols {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
  .alert {{ background:#fef3c7; border:1px solid #fcd34d; color:#92400e; padding:12px 16px; border-radius:12px; margin-bottom:18px; font-size:14px; }}
  .note {{ background:#faf8f3; border:1px dashed #d6cfc2; border-radius:12px; padding:14px 16px; font-size:12.5px; color:#57534e; margin-top:16px; }}
  .covs {{ display:grid; grid-template-columns:repeat(9,1fr); gap:8px; margin:4px 0 14px; }}
  .cov {{ border:1px solid var(--line); border-radius:10px; padding:8px 6px; text-align:center; }}
  .cov-n {{ font-size:20px; font-weight:700; }}
  .cov-t {{ font-size:11.5px; color:var(--muted); }}
  .cov-off {{ background:#fbf1f1; border-color:#f3d6d6; }} .cov-off .cov-n {{ color:#b91c1c; }}
  .cov-on {{ background:#f4f8f4; }}
  .kv {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:8px 0; font-size:13px; }}
  ul.tight {{ margin:0; padding-left:18px; }} ul.tight li {{ font-size:13px; line-height:1.7; }}
  footer {{ color:var(--muted); font-size:12px; text-align:center; margin-top:26px; }}
  @media (max-width:860px) {{ .pcards {{ grid-template-columns:1fr; }} .cols {{ grid-template-columns:1fr; }} h1 {{ font-size:24px; }}
    .covs {{ grid-template-columns:repeat(3,1fr); }} }}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div>
      <div class="eyebrow">INKWEAVE · 协作复盘报告</div>
      <h1>{html.escape(manifest.get('title', ''))}</h1>
      <div class="meta-line">
        <span>项目 <code>{html.escape(manifest.get('project_id', ''))}</code></span>
        <span>· 生成于 {html.escape(manifest.get('generated_at', ''))}</span>
        <span>· 耗时 {manifest.get('elapsed_sec', '—')} 秒</span>
        <span>· 运行模式 {html.escape(' / '.join(p.get('mode', '') for p in (manifest.get('participants') or {}).values()))}</span>
        {('· <span style="color:#9a3412;font-weight:600;">演示占位数据：正文、证据与来源由 mock 生成器产出</span>') if is_mock else ''}
      </div>
    </div>
  </header>

  <div class="kpis">
    <div class="kpi"><div class="kpi-label">终评综合分</div><div class="kpi-num">{_num(rl)}</div>
      <div class="kpi-sub">{('较初评 +' + _num(delta)) if delta is not None else '单轮评审通过'}</div></div>
    <div class="kpi"><div class="kpi-label">资料 / 灵感</div><div class="kpi-num">{len(srcs)}<span style="font-size:15px;font-weight:500;color:var(--muted);"> 张 · {len(inspirations)} 张</span></div>
      <div class="kpi-sub">来源覆盖 {html.escape(str(smap.get('type_coverage', '—')))} · 冲突 {len(conflicts)} · 抽检 {len(human_queue)}</div></div>
    <div class="kpi"><div class="kpi-label">评审 / 修订</div><div class="kpi-num">{len(rounds)}<span style="font-size:15px;font-weight:500;color:var(--muted);"> 轮评审 · {max(len(rounds) - 1, 0)} 轮修订</span></div>
      <div class="kpi-sub">每轮最多 3 位评审 × 6 维 rubric；保密章节仅本地评审</div></div>
    <div class="kpi"><div class="kpi-label">黑板消息</div><div class="kpi-num">{len(messages)}</div><div class="kpi-sub">{len(manifest.get('decisions') or [])} 个人工门禁 · {len(artifacts)} 个产物版本</div></div>
    <div class="kpi"><div class="kpi-label">终稿字数</div><div class="kpi-num">{manifest.get('final_words', '—')}</div><div class="kpi-sub">{len(sections)} 节 · 证据 {len(manifest.get('evidence') or [])} 条 · 参考文献 {len(refs)} 条</div></div>
    <div class="kpi"><div class="kpi-label">估算 Tokens</div><div class="kpi-num">{tot.get('tokens_total', 0):,}</div><div class="kpi-sub">{tot.get('calls', 0)} 次调用 · 按字数粗估</div></div>
  </div>

  {unresolved_html}

  <h2 class="sec"><span class="no">01</span> 参与方分工与运行模式</h2>
  <div class="pcards">{''.join(p_cards)}</div>

  <h2 class="sec"><span class="no">02</span> 资料板：来源覆盖、可信度、权利与冲突（G2 决策依据）</h2>
  <div class="panel">
    <div class="covs">{''.join(cov_cells)}</div>
    <div class="kv"><span class="muted small">外部类型覆盖</span><b>{html.escape(str(smap.get('type_coverage', '—')))}</b>
      <span class="muted small">· 一手/二手 {smap.get('primary_or_secondary', '—')} 张 · 可信度均值 {smap.get('credibility_avg', '—')}（{html.escape(cred_txt)}）</span></div>
    {gaps_html}
    <div class="kv" style="margin-top:12px;"><span class="muted small">权利分布</span>{rights_chips}</div>
    <div class="kv"><span class="muted small">分类质量</span>
      <span>主标签覆盖 <b>{_pct(cmet.get('primary_tag_coverage'))}</b></span>
      <span>· 置信度 ≥ 0.75 占 <b>{_pct(cmet.get('high_confidence_share'))}</b>（{cmet.get('high_confidence', '—')}/{cmet.get('active', '—')}）</span>
      <span>· 本地盲复核 {cmet.get('low_confidence_rechecked', 0)} 张（{html.escape(recheck_txt)}）</span>
      <span>· 人工抽检队列 <b>{len(human_queue)}</b> 张</span></div>
    <div class="note" style="margin-top:6px;">素材地图：{smap.get('total', 0)} 张卡 · 重复簇 {len(smap.get('duplicate_clusters') or [])} · 禁用来源 {len(smap.get('forbidden') or [])} 张已标 rejected。
      分类由 DeepSeek Harness 对公开卡打标并给置信度（&lt;0.75 转本地盲复核，不一致进人工抽检队列），保密卡由 AnythingLLM 本地打标；规范（引用串、权利裁定、冲突登记）由 AnythingLLM 本地完成。</div>
    <h3 style="margin-top:14px;">隐私降级评估（red → 云端，必须人工审批）</h3>
    {declass_html}
  </div>

  <div class="cols">
    <div>
      <h2 class="sec"><span class="no">03</span> 冲突登记册</h2>
      <div class="panel">{conflicts_html}</div>
    </div>
    <div>
      <h2 class="sec"><span class="no">04</span> 人工抽检队列（分类分歧）</h2>
      <div class="panel">{queue_html}</div>
    </div>
  </div>

  <h2 class="sec"><span class="no">05</span> 灵感卡：只借方法，不借文字</h2>
  <div class="panel">
    <table>
      <thead><tr><th>编号</th><th>类别</th><th>写法与边界（title / statement / caution）</th><th>来源卡</th><th>用在哪</th><th class="num">原创距离</th></tr></thead>
      <tbody>{''.join(insp_rows) or "<tr><td colspan='6' class='small muted'>无灵感卡</td></tr>"}</tbody>
    </table>
    <div class="note">灵感卡不直接充当论据：正文不出现 [I#]，只通过写法体现；成稿与 inspiration-only 来源原文做 8-gram 重合率检测（只作风险信号、非合规结论；对短文、跨语言与语义改写不敏感，见第 09 节）。</div>
  </div>

  <h2 class="sec"><span class="no">06</span> 评分卡：每节初评 → 复评</h2>
  <div class="panel">
    <table>
      <thead><tr><th>章节</th><th>执笔</th><th>隐私路由</th><th>采用灵感</th><th class="num">字数</th>{round_headers}</tr></thead>
      <tbody>{''.join(score_rows)}</tbody>
    </table>
    <div class="note">阈值 {manifest.get('threshold')} 分（待校准假设）；任一节存在 major / blocking 意见或低于阈值即进入定点修订；最多修订 {manifest.get('max_revise_rounds')} 轮。评分由评审团在同一 rubric 下独立给出（DeepSeek Harness 看结构与论证、AnythingLLM 看事实一致与文风、WorkBuddy 看证据与交付），综合分为该节各评审加权分的均值。<b>隐私路由</b>：red 章节正文与 red 证据不下发云端，只由 AnythingLLM 本地执笔、评审与修订。</div>
  </div>

  <div class="cols">
    <div>
      <h2 class="sec"><span class="no">07</span> 评审团明细</h2>
      <div class="panel">
        <table>
          <thead><tr><th>轮次</th><th>评审者</th><th class="num">综合分</th><th>结论</th><th class="num">问题数</th></tr></thead>
          <tbody>{''.join(rev_rows)}</tbody>
        </table>
      </div>
    </div>
    <div>
      <h2 class="sec"><span class="no">08</span> 人工门禁与裁决记录</h2>
      <div class="panel">
        <table>
          <thead><tr><th>门禁</th><th>问题</th><th>裁决</th><th>说明</th></tr></thead>
          <tbody>{''.join(dec_rows)}</tbody>
        </table>
      </div>
    </div>
  </div>

  <h2 class="sec"><span class="no">09</span> 发布合规检查（AnythingLLM · 本地规则引擎 + 模型；硬检查与风险信号分开）</h2>
  <div class="panel">
    <div class="kv"><span class="muted small">结论</span>{_chip(comp_note, 'verdict-ok' if comp_ok else 'verdict-rev')}</div>
    <table>
      <thead><tr><th style="width:34px;"></th><th>检查项</th><th>结果说明</th></tr></thead>
      <tbody>{comp_rows or "<tr><td colspan='3' class='small muted'>无合规检查结果</td></tr>"}</tbody>
    </table>
    {review_html}
    {ql_html}
    <div class="note">AI 生成内容标识（已写入文末；渠道模板：{html.escape(str((manifest.get('ai_label_config') or {}).get('channel_label', '默认')))}，{html.escape(str((manifest.get('ai_label_config') or {}).get('status', '')))}）：{html.escape(manifest.get('ai_label', ''))}</div>
  </div>

  <h2 class="sec"><span class="no">10</span> 参考文献（GB/T 7714-2015 顺序编码制，按正文首次出现排序）</h2>
  <div class="panel">
    <table>
      <thead><tr><th>序号</th><th>引用串</th><th>来源卡</th><th>正文标注</th></tr></thead>
      <tbody>{ref_rows}</tbody>
    </table>
    <div class="note">同一来源被多条证据引用时合并为一条；正文以 [E#] 标注证据编号，与上表“正文标注”列一一对应。</div>
    {trace_html}
  </div>

  <h2 class="sec"><span class="no">11</span> 消息时间线（黑板 bus.jsonl 同源）</h2>
  <div class="panel" style="padding-top:8px;padding-bottom:8px;">{''.join(tl_rows)}</div>

  <div class="cols">
    <div>
      <h2 class="sec"><span class="no">12</span> 证据表</h2>
      <div class="panel">
        <table>
          <thead><tr><th>编号</th><th>结论 / 依据</th><th>来源方</th><th>来源卡</th><th>隐私</th><th>引用（GB/T 7714）</th></tr></thead>
          <tbody>{''.join(ev_rows)}</tbody>
        </table>
        {drop_html}
        <div class="note">{html.escape(manifest.get('evidence_note', ''))}</div>
      </div>
    </div>
    <div>
      <h2 class="sec"><span class="no">13</span> 成本台账（按参与方）</h2>
      <div class="panel">
        <table>
          <thead><tr><th>参与方</th><th class="num">调用</th><th class="num">输入 tok</th><th class="num">输出 tok</th></tr></thead>
          <tbody>{''.join(cost_rows)}</tbody>
        </table>
        <div class="note">{html.escape(manifest.get('cost_note', ''))}</div>
      </div>
    </div>
  </div>

  <h2 class="sec"><span class="no">14</span> 沉淀资产（S12：让下一个项目更省力）</h2>
  <div class="pcards" style="grid-template-columns:repeat(auto-fit,minmax(220px,1fr));">{retro_cards or '<div class="small muted">无沉淀资产</div>'}</div>

  <h2 class="sec"><span class="no">15</span> 产物版本清单（内容寻址 + provenance）</h2>
  <div class="panel">
    <table>
      <thead><tr><th>引用</th><th>作者</th><th class="num">版本</th><th class="num">字符</th><th>摘要</th></tr></thead>
      <tbody>{art_rows}</tbody>
    </table>
  </div>

  <footer>InkWeave 合笔 · 多模型协同写作平台原型 v0.4 · 本报告由 13 阶段协作流水线自动生成，与 bus.jsonl / manifest.json 同源 · mock 数据仅验证链路，不代表真实效果或合规结论</footer>
</div>
</body>
</html>
"""


# --------------------------------------------------------------------------- 落盘
def export_outputs(store, manifest: dict, out_root: str | Path) -> dict:
    out_dir = Path(out_root) / manifest["project_id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    final_art = store.get_artifact(manifest["final_ref"])
    final_md = final_art["content"] if final_art else ""
    (out_dir / "final.md").write_text(final_md, encoding="utf-8")
    (out_dir / "article.html").write_text(article_html(manifest, final_md), encoding="utf-8")

    messages = store.messages(manifest["project_id"])
    artifacts = store.list_artifacts(manifest["project_id"])
    trace_ref = (manifest.get("trace") or {}).get("ref")
    if trace_ref:
        try:
            manifest["_trace_rows"] = (json.loads(store.get_artifact(trace_ref).get("content") or "{}") or {}).get("rows") or []
        except Exception:
            manifest["_trace_rows"] = []
    manifest["stats"] = {
        "messages": len(messages),
        "artifacts": len(artifacts),
        "decisions": len(manifest.get("decisions") or []),
        "evidence": len(manifest.get("evidence") or []),
        "sources": len(manifest.get("sources") or []),
        "inspirations": len(manifest.get("inspirations") or []),
        "references": len(manifest.get("references") or []),
        "revision_rounds": max(len(manifest.get("rounds") or []) - 1, 0),
    }
    (out_dir / "run_report.html").write_text(
        run_report_html(manifest, messages, artifacts, store.list_reviews(manifest["project_id"])), encoding="utf-8")
    store.dump_messages_jsonl(manifest["project_id"], out_dir / "bus.jsonl")
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "dir": str(out_dir),
        "final_md": str(out_dir / "final.md"),
        "article_html": str(out_dir / "article.html"),
        "report_html": str(out_dir / "run_report.html"),
        "bus": str(out_dir / "bus.jsonl"),
        "manifest": str(out_dir / "manifest.json"),
    }
