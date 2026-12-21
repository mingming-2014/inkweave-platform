/* ==========================================================================
   InkWeave 合笔 · 小说工坊 3.0 —— 流水线层：选题会 → 采风灵感 → 创作圣经 →
   逐章写作（初稿→责编审读→改稿→验收→润色）→ 三方会审 → 付印
   - 每一步都是真实的多轮智能体对话；每完成一步落状态，可中断续跑
   - 所有编辑都“看过前一位同事的发言”，不是一个人分饰六角的独白
   ========================================================================== */
'use strict';

/* ---------- 小工具 ---------- */
function arr(v) { return Array.isArray(v) ? v : []; }
function s(v) { return v == null ? '' : String(v); }
function safePick(v, len, fallback) {
  var n = Number(v);
  if (!isFinite(n)) return fallback == null ? 0 : fallback;
  n = Math.round(n);
  if (n < 0 || n >= len) return fallback == null ? Math.max(0, Math.min(len - 1, n)) : fallback;
  return n;
}
function normIssue(it) {
  if (typeof it === 'string') return { quote: '', problem: it, fix: '' };
  it = it || {};
  return { quote: s(it.quote), problem: s(it.problem || it.issue || it.point), fix: s(it.fix || it.suggestion) };
}

/* ---------- 上下文拼装 ---------- */
function projCtx() {
  var p = S.project, b = (p && p.brief) || {};
  var L = ['【书稿档案】', '书名：' + (p.title || '未定'), '类型/流派：' + (b.genre || '未定'),
    '计划：' + chapterCount() + ' 章，每章约 ' + targetWords() + ' 字',
    '运行方式：' + (b.mode === 'manual' ? '圆桌拍板（关键决定由写作者本人拍板）' : '自动导播（总编可代决）'),
    '故事种子：' + (b.seed || '')];
  if (b.notes) L.push('写作者补充要求：' + b.notes);
  if (b.tone) L.push('配方调性：' + b.tone);
  return L.join('\n');
}
function seedBlock() {
  var st = S.studio, sd = st.seed || {};
  if (!sd.title && !sd.logline) return '';
  return '【已定选题】\n书名：' + (st.titleFinal || S.project.title) + '\n故事核：' + (sd.title ? '《' + sd.title + '》 ' : '') + (sd.logline || '') +
    '\n钩子：' + (sd.hook || '') + '\n核心冲突：' + (sd.conflict || '') + '\n结尾余味：' + (sd.ending || '') + (st.toneLine ? '\n调性：' + st.toneLine : '');
}
function bibleBlock() {
  var b = S.studio.bible; if (!b) return '';
  return '【创作圣经】\n主题：' + (b.theme || '') + '\n调性：' + (b.tone || '') +
    '\n世界/叙事规则：' + (b.rules || []).join('；') +
    '\n人物：' + (b.characters || []).map(function (c) {
      return c.name + '（' + (c.role || '') + '，想要' + (c.want || '—') + '，秘密' + (c.secret || '—') + '，说话方式：' + (c.voice || '—') + '）';
    }).join('；') +
    '\n母题意象：' + (b.motifs || []).join('、') +
    '\n必须避开的坑：' + (b.avoid || []).join('；') +
    '\n章节规划：\n' + (b.chapters || []).map(function (c) {
      return '第' + c.no + '章《' + (c.title || '') + '》：' + (c.purpose || '') + '；钩子：' + (c.hook || '') + '；视角：' + (c.pov || '');
    }).join('\n');
}
function sourcesBrief() {
  var list = (S.sources || []).filter(function (x) { return x.privacy !== 'red'; });
  if (!list.length) return '（暂无素材，凭你的知识储备与叙事直觉来写，不要编造具体统计数字）';
  var total = 0; var out = [];
  for (var i = 0; i < S.sources.length; i++) {
    var x = S.sources[i]; if (x.privacy === 'red') continue;
    var tags = (x.tags_json && x.tags_json.tags) || [];
    var nv = !!(x.tags_json && (x.tags_json.need_verify || tags.indexOf('待核实') >= 0));
    var line = '[' + (i + 1) + '] 《' + (x.title || '') + '》' + (x.creator ? ' / ' + x.creator : '') + (x.year ? '（' + x.year + '）' : '') +
      (x.quote ? ' 引文：“' + s(x.quote).slice(0, 60) + '”' : '') +
      ' ｜ ' + s(x.summary || '').slice(0, 96) +
      ' ｜ 权利:' + (x.rights || 'cite-only') + ' 可信度:C' + (Number(x.credibility) || 3) + (nv ? ' 需核实' : '');
    if (total + line.length > 2800) break;
    total += line.length; out.push(line);
  }
  return out.join('\n');
}
function sparksText() {
  return (S.studio.sparks || []).map(function (sp, i) {
    return '火花' + (i + 1) + '：' + (sp.image || '') + '｜母题：' + (sp.motif || '') + '｜来自：' + (sp.from || '') + '｜种在：' + (sp.where || '') + '｜为什么：' + (sp.why || '');
  }).join('\n') || '（暂无）';
}
function twistsText() {
  return (S.studio.twists || []).map(function (t, i) { return (i + 1) + '. ' + t; }).join('\n') || '（暂无）';
}
function transcript(limit, opts) {
  opts = opts || {};
  var msgs = (S.rt || []).filter(function (m) { return m.kind === 'say' && m.content; }).slice(-(limit || 10));
  return msgs.map(function (m) {
    var nm = m.sp === 'human' ? '写作者' : (ag(m.sp).name + '（' + ag(m.sp).role + '）');
    return nm + '：' + s(m.content).replace(/\s+/g, ' ').slice(0, opts.maxLen || 320);
  }).join('\n') || '（还没有人发言）';
}
function fullManuscriptText() {
  var out = [];
  for (var no = 1; no <= chapterCount(); no++) {
    var ch = (S.studio.chapters && S.studio.chapters[no]) || {};
    if (ch.content) out.push(ch.content);
  }
  return out.join('\n\n').slice(0, 16000);
}
function planOf(no) {
  var list = (S.studio.bible && S.studio.bible.chapters) || [];
  for (var i = 0; i < list.length; i++) if (Number(list[i].no) === Number(no)) return list[i];
  return { no: Number(no), title: '第' + no + '章', purpose: '', hook: '', pov: '' };
}
function chapterInfo(no) {
  var st = S.studio; if (!st.chapters) st.chapters = {};
  var plan = planOf(no);
  if (!st.chapters[no]) st.chapters[no] = { no: Number(no), title: plan.title || ('第' + no + '章'), content: '', words: 0, stage: 'pending' };
  if (!st.chapters[no].title && plan.title) st.chapters[no].title = plan.title;
  return st.chapters[no];
}
function priorBlock(no) {
  var st = S.studio; var lines = [];
  for (var k = 1; k < no; k++) {
    var ch = (st.chapters && st.chapters[k]) || {}; var plan = planOf(k);
    if (ch.content) {
      lines.push('第' + k + '章《' + (ch.title || plan.title) + '》— 本章任务：' + (plan.purpose || ''));
      lines.push('本章结尾原文（接住这段的情绪、场景与悬念往下写，不要复述）：\n……' + s(ch.content).replace(/\s+/g, ' ').slice(-700));
    } else {
      lines.push('第' + k + '章（前情）：' + (plan.purpose || ''));
    }
  }
  return lines.join('\n') || '（这是全书第一章，没有前情。）';
}

/* ---------- 结构化产物归一化 ---------- */
function normalizeBible(b, brief) {
  b = b || {}; var N = chapterCount();
  var chs = arr(b.chapters).slice(0, N);
  var outCh = [];
  for (var i = 1; i <= N; i++) {
    var c = chs[i - 1] || {};
    outCh.push({ no: i, title: s(c.title || ('第' + i + '章')).replace(/^第\s*\d+\s*章\s*/, '') || ('第' + i + '章'), purpose: s(c.purpose || c.summary || ''), hook: s(c.hook || ''), pov: s(c.pov || '') });
  }
  var chars = arr(b.characters).filter(function (c) { return c && (c.name || c.role); }).slice(0, 6).map(function (c) {
    return { name: s(c.name || '无名'), role: s(c.role || ''), want: s(c.want || ''), secret: s(c.secret || ''), voice: s(c.voice || c.speech || ''), arc: s(c.arc || '') };
  });
  return {
    theme: s(b.theme || ''), tone: s(b.tone || brief.tone || ''), chapters: outCh,
    characters: chars.length ? chars : [{ name: '主角', role: '故事中心', want: '', secret: '', voice: '', arc: '' }],
    rules: arr(b.rules).map(s).slice(0, 5), motifs: arr(b.motifs).map(s).slice(0, 6), avoid: arr(b.avoid).map(s).slice(0, 5)
  };
}
function normalizeChapterReview(d, ch) {
  d = d || {};
  var score = Number(d.score); if (!isFinite(score) || !score) score = 80;
  score = Math.max(0, Math.min(100, Math.round(score)));
  var issues = arr(d.issues).map(normIssue).filter(function (it) { return it.problem || it.quote || it.fix; }).slice(0, 4);
  var must = s(d.must_fix || d.mustFix || (issues[0] && issues[0].problem) || '');
  if (!issues.length && must) issues.push({ quote: '', problem: must, fix: '' });
  return { score: score, bright: s(d.bright || d.brightest || ''), issues: issues, must_fix: must, at: new Date().toISOString() };
}
function normalizeEditor(d, speech) {
  d = d || {};
  var pass = d.pass !== false && d.pass !== 'false';
  return { pass: pass, verdict: s(d.verdict || (pass ? '准予付印' : '退回修订')), editor_note: s(d.editor_note || d.editorNote || ''), blurb: s(d.blurb || ''), speech: speech || '' };
}

/* ---------- 文档落库 ---------- */
async function saveBibleDocs() {
  var st = S.studio, bb = st.bible || {};
  var bibleMd = '# 创作圣经\n\n**主题**：' + (bb.theme || '—') + '\n\n**调性**：' + (bb.tone || '—') +
    '\n\n## 人物\n\n' + (bb.characters || []).map(function (c) {
      return '### ' + c.name + '（' + (c.role || '') + '）\n- 想要：' + (c.want || '—') + '\n- 秘密：' + (c.secret || '—') + '\n- 说话：' + (c.voice || '—') + '\n- 弧光：' + (c.arc || '—');
    }).join('\n\n') +
    '\n\n## 世界与叙事规则\n\n' + (bb.rules || []).map(function (r) { return '- ' + r; }).join('\n') +
    '\n\n## 母题意象\n\n' + (bb.motifs || []).map(function (m) { return '- ' + m; }).join('\n') +
    '\n\n## 要避开的坑\n\n' + (bb.avoid || []).map(function (a) { return '- ' + a; }).join('\n');
  var outlineMd = '# 章节规划\n\n' + (bb.chapters || []).map(function (c) {
    return '## 第' + c.no + '章 ' + c.title + '\n- 本章任务：' + (c.purpose || '—') + '\n- 章末钩子：' + (c.hook || '—') + '\n- 视角：' + (c.pov || '—');
  }).join('\n\n');
  try {
    var bv = ((latestDoc('bible') || {}).version || 0) + 1;
    var ov = ((latestDoc('outline') || {}).version || 0) + 1;
    await IWCloud.db.addDocument({ project_id: S.pid, kind: 'bible', title: '创作圣经', content: bibleMd, version: bv, words: wordCount(bibleMd), note: '编辑部集体创作', author: '墨衡' });
    await IWCloud.db.addDocument({ project_id: S.pid, kind: 'outline', title: '章节规划', content: outlineMd, version: ov, words: wordCount(outlineMd), note: '章节章程', author: '墨衡' });
    S.docs = (await IWCloud.db.listDocuments(S.pid)) || S.docs;
  } catch (e) { if (!S._docWarned) { S._docWarned = true; toast('设定文档保存失败：' + IWCloud.errMsg(e), 'bad'); } }
}
async function saveChapterDoc(no, ch, note, author) {
  var docs = chapterDocs(no); var latest = docs[docs.length - 1];
  var version = (latest ? Number(latest.version) || 0 : 0) + 1;
  try {
    await IWCloud.db.addDocument({ project_id: S.pid, kind: 'chapter', title: ('第' + no + '章 ' + (ch.title || '')).trim().slice(0, 80), content: ch.content || '', version: version, words: wordCount(ch.content || ''), note: note || '', author: author || '合笔' });
    S.docs = (await IWCloud.db.listDocuments(S.pid)) || S.docs;
  } catch (e) { if (!S._docWarned) { S._docWarned = true; toast('章节版本保存失败：' + IWCloud.errMsg(e), 'bad'); } }
  return version;
}
async function saveReviewDoc(no, rv) {
  var md = '## 第 ' + no + ' 章 责编审读\n\n评分：**' + rv.score + '**\n\n' + (rv.bright ? '**最亮的地方**：' + rv.bright + '\n\n' : '') +
    '**必改**：' + (rv.must_fix || '—') + '\n\n' +
    (rv.issues || []).map(function (it, i) {
      return '### ' + (i + 1) + '. ' + (it.quote ? '“' + it.quote + '”' : '（整体）') + '\n- 问题：' + (it.problem || '') + '\n- 改法：' + (it.fix || '') + (it.quote ? '\n- 原文：' + it.quote : '');
    }).join('\n\n');
  try {
    var v = S.docs.filter(function (d) { return d.kind === 'review'; }).length + 1;
    await IWCloud.db.addDocument({ project_id: S.pid, kind: 'review', title: '第' + no + '章 · 责编审读', content: md, version: v, words: wordCount(md), note: 'chapter:' + no + ' score:' + rv.score, author: '白露' });
    S.docs = (await IWCloud.db.listDocuments(S.pid)) || S.docs;
  } catch (e) { if (!S._docWarned) { S._docWarned = true; toast('审读记录保存失败：' + IWCloud.errMsg(e), 'bad'); } }
}
async function saveFinalReviewDoc() {
  var fr = S.studio.reviews.final || {}; var c = fr.critic || {}, mu = fr.muse || {}, sc = fr.scout || {}, ed = fr.editor || {};
  var md = '## 终审会 · 三方会审\n\n### 责编白露\n综合评分：**' + (c.score != null ? c.score : '—') + '**\n\n' +
    Object.keys(c.scores || {}).map(function (k) { return '- ' + k + '：' + c.scores[k]; }).join('\n') +
    '\n\n判断：' + (c.verdict || '—') + '\n\n最亮的一句：' + (c.best_line || '—') + '\n\n仍可打磨之处：\n' +
    (c.top_issues || []).map(function (it, i) { return (i + 1) + '. ' + (it.quote ? '“' + it.quote + '” ' : '') + (it.problem || '') + (it.fix ? ' → ' + it.fix : ''); }).join('\n') +
    '\n\n### 灵感师星野\n原创与惊喜：**' + (mu.originality != null ? mu.originality : '—') + '**\n\n惊喜之处：' + (mu.delight || '—') + '\n\n遗憾之处：' + (mu.regret || '—') +
    '\n\n### 采风员闻汐\n事实风险：**' + (sc.risk || '—') + '**\n\n需核实：\n' + ((sc.unverified || []).map(function (x) { return '- ' + x; }).join('\n') || '- 无') +
    '\n\n素材使用提醒：\n' + ((sc.misused || []).map(function (x) { return '- ' + x; }).join('\n') || '- 无') +
    '\n\n### 主笔沈砚回应\n' + ((fr.author && fr.author.speech) || '—') +
    '\n\n### 总编墨衡终审\n' + (ed.verdict || '—') + '\n\n编辑手记：' + (ed.editor_note || '—') + '\n\n腰封：' + (ed.blurb || '—');
  try {
    var v = S.docs.filter(function (d) { return d.kind === 'review'; }).length + 1;
    await IWCloud.db.addDocument({ project_id: S.pid, kind: 'review', title: '终审会 · 三方会审', content: md, version: v, words: wordCount(md), note: 'final score:' + (c.score != null ? c.score : ''), author: '编辑部' });
    S.docs = (await IWCloud.db.listDocuments(S.pid)) || S.docs;
  } catch (e) { /* 非致命 */ }
}

/* ---------- 素材入库（采风员卡片 → sources 表，编号沿用 createdAt 顺序） ---------- */
async function addScoutSources(cards) {
  var added = 0;
  for (var i = 0; i < (cards || []).length; i++) {
    var c = cards[i] || {}; if (!c.title) continue;
    var type = TYPE_LABEL[c.type] ? c.type : 'other';
    var privacy = ['green', 'amber', 'red'].indexOf(c.privacy) >= 0 ? c.privacy : 'green';
    var rights = RIGHTS_META[c.rights] ? c.rights : 'cite-only';
    var cred = Math.max(1, Math.min(5, Number(c.credibility) || 3));
    try {
      await IWCloud.db.addSource({
        project_id: S.pid, card_id: 'scout-' + uid(), source_type: type, title: s(c.title).slice(0, 120),
        creator: c.creator ? s(c.creator).slice(0, 60) : null, year: c.year ? s(c.year).slice(0, 20) : null,
        summary: s(c.summary).slice(0, 400), quote: c.quote ? s(c.quote).slice(0, 300) : null,
        credibility: cred, rights: rights, privacy: privacy, origin: 'agent-scout',
        tags_json: { tags: arr(c.tags).slice(0, 5).map(s), need_verify: !!c.need_verify }
      });
      added++;
    } catch (e) { /* 单卡失败跳过，不阻塞会议 */ }
  }
  try { S.sources = (await IWCloud.db.listSources(S.pid)) || []; } catch (e) { /* ignore */ }
  return added;
}

/* ==========================================================================
   启动 / 停止（调度器）
   ========================================================================== */
async function startStudio() {
  if (!S.project || !S.pid) return;
  if (S.running) { toast('编辑部正在开会中，稍等', ''); return; }
  if (S.chatBusy) { toast('等这位编辑回应完再继续', ''); return; }
  if (!IWCloud.available()) { toast('云服务未连接，无法调用 AI', 'bad'); return; }
  if (S.studio.phase === 'done') { switchTab('deliver'); return; }
  S.running = true; S.abort = new AbortController(); S.presence = {}; S.pendingDecision = null; S.chapterLive = null;
  S.phase = (S.studio.phase && S.studio.phase !== 'idle') ? S.studio.phase : 'kickoff';
  S.project.status = 'writing';
  try { await IWCloud.db.updateProject(S.pid, { status: 'writing' }); } catch (e) { /* ignore */ }
  try {
    await ensureModels(); S.agentModels = computeAgentModels();
    if (!S.studio.models || !Object.keys(S.studio.models).length) S.studio.models = Object.assign({}, S.agentModels);
    if (!Object.keys(S.studio.models).length) S.studio.models = Object.assign({}, S.agentModels);
  } catch (e) { /* ignore */ }
  renderProject();
  try {
    await runStudio();
  } catch (e) {
    S.chapterLive = null;
    if (e && e.name === 'AbortError') {
      toast('已停止。进度已保存，可点「继续未完成的会」', '');
      try { await pushEvent('editor', '会议暂停：写作者叫停了这一轮。已完成的发言与产物都已保存，随时可以接着开。', { tag: '中止' }); } catch (e2) { /* ignore */ }
    } else {
      var info = IWCloud.llmErrorInfo(e);
      toast(info.title + '：' + info.message, 'bad');
      try { await pushEvent('editor', '会议中断：' + info.title + ' — ' + info.message + '（进度已保存，可稍后继续）', { tag: '中止' }); } catch (e3) { /* ignore */ }
    }
    try { await IWCloud.db.updateProject(S.pid, { status: 'draft' }); S.project.status = 'draft'; } catch (e4) { /* ignore */ }
  } finally {
    S.running = false; S.abort = null; S.pendingDecision = null; S.presence = {}; S.chapterLive = null; S.phase = 'idle';
    try { await loadProjectData(); } catch (e) { /* ignore */ }
    if (S.project) renderProject(); else route();
  }
}
function stopStudio() {
  if (!S.running) return;
  S.composerDraft = '';
  if (S.abort) { try { S.abort.abort(); } catch (e) { /* ignore */ } }
  if (S.pendingDecision && S.pendingDecision.resolve) { try { S.pendingDecision.resolve(null); } catch (e2) { /* ignore */ } }
  toast('正在停下…', '');
}

async function runStudio() {
  var st = S.studio;
  if (!st.done.kickoff) { await setPhase('kickoff'); await runKickoff(); st.done.kickoff = true; await saveStudio(); }
  if (!st.bible) {
    await setPhase('fieldwork');
    if (!st.done.cards) { await stepCards(); st.done.cards = true; await saveStudio(); }
    if (!st.done.sparks) { await stepSparks(); st.done.sparks = true; await saveStudio(); }
    if (!st.done.debate) { await stepDebate(); st.done.debate = true; await saveStudio(); }
    await setPhase('bible');
    if (!st.done.bible) { await stepBible(); st.done.bible = true; await saveStudio(); }
  }
  await setPhase('writing');
  var N = chapterCount();
  for (var no = 1; no <= N; no++) {
    if (!st.done['ch' + no + '_draft']) { await stepChapterDraft(no); st.done['ch' + no + '_draft'] = true; await saveStudio(); }
    if (!st.done['ch' + no + '_review']) { await stepChapterReview(no); st.done['ch' + no + '_review'] = true; await saveStudio(); }
    if (!st.done['ch' + no + '_revise']) { await stepChapterRevise(no); st.done['ch' + no + '_revise'] = true; await saveStudio(); }
    if (!st.done['ch' + no + '_verdict']) { await stepChapterVerdict(no); st.done['ch' + no + '_verdict'] = true; await saveStudio(); }
    if (!st.done['ch' + no + '_polish']) { await stepChapterPolish(no); st.done['ch' + no + '_polish'] = true; await saveStudio(); }
    await updateProgressAfterChapter(no);
  }
  await setPhase('review');
  if (!st.done.finalCritic) { await stepFinalCritic(); st.done.finalCritic = true; await saveStudio(); }
  if (!st.done.finalMuse) { await stepFinalMuse(); st.done.finalMuse = true; await saveStudio(); }
  if (!st.done.finalScout) { await stepFinalScout(); st.done.finalScout = true; await saveStudio(); }
  if (!st.done.finalAuthor) { await stepFinalAuthor(); st.done.finalAuthor = true; await saveStudio(); }
  if (!st.done.decision) { await stepFinalDecision(); st.done.decision = true; await saveStudio(); }
  if (!st.done.revisePass && st.needRevision) { await stepRevisionPass(); st.done.revisePass = true; st.needRevision = false; await saveStudio(); }
  if (!st.done.finalEditor) { await setPhase('review'); await stepFinalEditor(); st.done.finalEditor = true; await saveStudio(); }
  await setPhase('delivery');
  await stepDelivery(); st.done.delivery = true; st.phase = 'done'; await saveStudio();
}

/* ==========================================================================
   第一幕 · 选题会（5 次调用，多轮接话）
   ========================================================================== */
async function runKickoff() {
  var st = S.studio, b = S.project.brief || {};
  if (!st.done.cuts) {
    var m1 = await agentSpeak('scout', {
      tag: '提案', json: true, limit: 150, note: '正在找题材切口…', node: 'seed',
      user: projCtx() + '\n\n【你的任务｜选题会·第一步】\n你第一个发言。看完这个种子，凭你跑过的地方、见过的行当，提出 3 个能挖到真东西的「采风切口」：每个要落到具体的地点、职业、器物、行当规矩或时代细节，并给 1–2 个你确信存在的典故/现象/细节（拿不准的标 need_verify，不要编页码和网址）。发言里用你的口吻点评最值得走哪一条。\n\n发言后输出 <data>，schema：\n{"cuts":[{"title":"切口名（8字内）","angle":"从哪切入（一句话）","details":"具体的地点/职业/器物/细节，40–80字","need_verify":["需要作者核实的具体点"]}]}（cuts 恰好 3 条）'
    });
    st.cuts = arr(m1.data && m1.data.cuts).slice(0, 3);
    if (!st.cuts.length) st.cuts = [{ title: '种子的核心冲突', angle: s(b.seed).slice(0, 40), details: '围绕种子最反常的那一点往下挖', need_verify: [] }];
    st.done.cuts = true; await saveStudio(); refreshActiveTab();
  }
  if (!st.done.seeds) {
    var cutsText = st.cuts.map(function (c, i) { return (i + 1) + '. ' + (c.title || '') + '：' + (c.angle || '') + '（' + (c.details || '') + '）'; }).join('\n');
    var m2 = await agentSpeak('muse', {
      tag: '提案', json: true, limit: 170, note: '正在抛三颗故事种子…', node: 'seed', temperature: 0.95,
      user: projCtx() + '\n【闻汐刚提的采风切口】\n' + cutsText + '\n\n【前面的话】\n' + transcript(4) +
        '\n\n【你的任务｜选题会·第二步】\n星野，看完闻汐的切口，抛出 3 个完全不同方向的故事核（高概念），不要三个都一个路数。每个包含：标题（6–12 字，别用常见网文腔）、一句话故事（logline）、反常识的钩子、核心冲突、结尾的余味。发言里先对闻汐的切口说两句（哪个点燃了你、哪个太正经），再报你最想写的那个。\n\n发言后输出 <data>，schema：\n{"seeds":[{"title":"","logline":"","hook":"","conflict":"","ending":""}]}（恰好 3 个）'
    });
    st.seeds = arr(m2.data && m2.data.seeds).slice(0, 3);
    if (!st.seeds.length) st.seeds = [{ title: '未命名的种子', logline: s(b.seed), hook: '', conflict: '', ending: '' }];
    st.done.seeds = true; await saveStudio(); refreshActiveTab();
  }
  var seedsText = function () {
    return st.seeds.map(function (sd, i) { return '种子' + (i + 1) + '《' + (sd.title || '') + '》\n  一句话：' + (sd.logline || '') + '\n  钩子：' + (sd.hook || '') + '\n  冲突：' + (sd.conflict || '') + '\n  余味：' + (sd.ending || ''); }).join('\n');
  };
  if (!st.done.critique) {
    var m3 = await agentSpeak('critic', {
      tag: '质疑', json: true, limit: 180, note: '正在逐个挑种子的刺…', node: 'seed',
      user: projCtx() + '\n' + seedsText() + '\n\n【前面的话】\n' + transcript(6) +
        '\n\n【你的任务｜选题会·第三步】\n白露，轮到你泼冷水。逐条挑这三个种子的毛病：哪个像旧梗或同质化、哪个撑不起 ' + chapterCount() + ' 章的体量、哪个情感落点虚、哪个有逻辑/伦理雷区。必须点名具体种子，说清理由和能不能救。给出你心里的排名（1 最好），pick 用 0/1/2 表示（种子1对应0）。发言直接对星野说（你可以认可其中某个钩子，但别客气）。\n\n发言后输出 <data>，schema：\n{"pick":0,"rank":[0,1,2],"critique":[{"index":0,"verdict":"俗套|可救|有劲","problem":"具体毛病与怎么救"}],"fatal":"三个里最要命的一条"}'
    });
    var cd = m3.data || {};
    st.critiques = {
      pick: safePick(cd.pick, st.seeds.length, 0),
      rank: arr(cd.rank).map(Number).filter(function (n) { return n >= 0 && n < st.seeds.length; }),
      critique: arr(cd.critique).map(function (c) { return { index: safePick(c.index, st.seeds.length, 0), verdict: s(c.verdict), problem: s(c.problem) }; }),
      fatal: s(cd.fatal)
    };
    if (!st.critiques.rank.length) st.critiques.rank = st.seeds.map(function (x, i) { return i; });
    st.done.critique = true; await saveStudio(); refreshActiveTab();
  }
  var critiqueBlock = function () {
    var c = st.critiques || {};
    return (c.critique || []).map(function (x) { return '种子' + (x.index + 1) + '（' + (x.verdict || '') + '）：' + (x.problem || ''); }).join('\n') + (c.fatal ? '\n最要命：' + c.fatal : '');
  };
  if (!st.done.authorPick) {
    var m4 = await agentSpeak('author', {
      tag: '附议', json: true, limit: 150, note: '正在想最想写哪个…', node: 'seed',
      user: projCtx() + '\n' + seedsText() + '\n\n【白露的挑刺】\n' + critiqueBlock() + '\n\n【前面的话】\n' + transcript(5) +
        '\n\n【你的任务｜选题会·第四步】\n沈砚，白露把三个种子都挑了刺。你只从「能不能写成好看的戏」出发选一个（别管哪个更正确）：选哪个（pick 用 0/1/2）？为什么？你脑子里第一个浮现的具体画面是什么——地点、人物、一个动作或声音（50–90 字）？先发言，直接对白露或星野说，再输出 <data>，schema：\n{"pick":0,"why":"","first_scene":"一个具体的开场画面"}'
    });
    var ad = m4.data || {};
    st.authorPick = { pick: safePick(ad.pick, st.seeds.length, st.critiques.pick), why: s(ad.why), first_scene: s(ad.first_scene) };
    st.done.authorPick = true; await saveStudio(); refreshActiveTab();
  }
  // 写作者拍板（仅圆桌模式）或总编直接定
  var userPick = null;
  if (b.mode === 'manual' && st.userSeedPick == null && !st.done.seedDecided) {
    var rankTxt = (st.critiques.rank || []).map(function (i, k) { return '第' + (k + 1) + '选种子' + (i + 1); }).join('、');
    var opts = st.seeds.map(function (sd, i) {
      var marks = [];
      if (st.critiques.pick === i) marks.push('责编首选');
      if (st.authorPick.pick === i) marks.push('主笔想写');
      return { value: String(i), label: '种子' + (i + 1) + '《' + (sd.title || '') + '》' + (marks.length ? ' · ' + marks.join(' · ') : ''), detail: (sd.logline || '') + '（白露排名：' + rankTxt + '）' };
    });
    opts.push({ value: 'editor', label: '交给总编墨衡定', detail: '综合白露的排名与沈砚的选择，由总编拍板' });
    var chosen = await decide({ key: 'seed', title: '三个故事种子，写哪个？', desc: '白露的排名：' + rankTxt + '；沈砚最想写：种子' + (st.authorPick.pick + 1) + '《' + (st.seeds[st.authorPick.pick].title || '') + '》。', options: opts });
    if (chosen && chosen.value !== 'editor') userPick = Number(chosen.value);
    st.userSeedPick = chosen ? chosen.value : null;
    st.done.seedDecided = true; await saveStudio();
  }
  var fixedPrompt = userPick != null
    ? '\n写作者已经拍板：选种子' + (userPick + 1) + '《' + (st.seeds[userPick].title || '') + '》。你尊重这个选择，请据此给这本书起名、定调，并说清为什么它立得住。'
    : (st.userFinalChoice === 'editor' ? '' : '');
  var m5 = await agentSpeak('editor', {
    tag: '裁决', json: true, limit: 170, note: '正在拍板选题、起书名…', node: 'seed',
    user: projCtx() + '\n' + seedsText() + '\n\n【白露的挑刺】\n' + critiqueBlock() +
      '\n\n【沈砚的选择】\n种子' + (st.authorPick.pick + 1) + '《' + (st.seeds[st.authorPick.pick].title || '') + '》：' + (st.authorPick.why || '') + '｜他脑海里的画面：' + (st.authorPick.first_scene || '') +
      '\n\n【前面的话】\n' + transcript(6) + fixedPrompt +
      '\n\n【你的任务｜选题会·第五步·拍板】\n墨衡，该你定盘子了。综合白露的排名和沈砚的选择（如果两人不一致，说清你站谁、为什么），定下写哪个种子（pick 用 0/1/2）。再给这本书一个书名（6–10 字，别用冒号副标题，要有余味，别用《XX的XX》这种俗套结构）。定一句话调性（≤30 字）。先以总编口吻发言 100–160 字（收束会议，点名回应至少两位同事），再输出 <data>，schema：\n{"pick":0,"book_title":"","tone_line":"","rationale":"为什么是它"}'
  });
  var ed = m5.data || {};
  var pickIdx = userPick != null ? userPick : safePick(ed.pick, st.seeds.length, st.authorPick.pick);
  st.seedIdx = pickIdx; st.seed = st.seeds[pickIdx];
  var editorTitle = s(ed.book_title || '').replace(/[《》]/g, '').trim();
  var origTitle = S.project.title;
  var newTitle = (origTitle && origTitle !== '未命名新书') ? origTitle : (editorTitle || st.seed.title || origTitle || '未命名新书');
  st.titleFinal = newTitle; st.toneLine = s(ed.tone_line || '');
  if (userPick == null) {
    (st.decisions || (st.decisions = [])).push({ key: 'seed', title: '选哪个种子写成这本书', value: String(pickIdx), answerLabel: '种子' + (pickIdx + 1) + '《' + (st.seed.title || '') + '》→ 书名《' + newTitle + '》', chosenReason: s(ed.rationale || ''), at: new Date().toISOString() });
  } else {
    (st.decisions || (st.decisions = [])).push({ key: 'seed-title', title: '总编定书名与调性', value: newTitle, answerLabel: '《' + newTitle + '》 · ' + (st.toneLine || '已定调'), chosenReason: s(ed.rationale || ''), at: new Date().toISOString() });
  }
  st.done.seedDecided = true;
  await saveStudio();
  try {
    var nb = Object.assign({}, b, { seed_obj: st.seed, tone_line: st.toneLine || '', picks: { critic: st.critiques.pick, author: st.authorPick.pick, editor: pickIdx, writer: userPick } });
    await IWCloud.db.updateProject(S.pid, { title: newTitle, brief: nb });
    S.project.title = newTitle; S.project.brief = nb;
  } catch (e) { /* ignore */ }
  refreshActiveTab();
}

/* ==========================================================================
   第二幕 · 采风与灵感（素材卡 → 火花 → 三方争论 → 主笔落地）
   ========================================================================== */
async function stepCards() {
  var st = S.studio;
  var cutsText = (st.cuts || []).map(function (c, i) { return (i + 1) + '. ' + (c.title || '') + '：' + (c.angle || '') + '（' + (c.details || '') + '）'; }).join('\n');
  var m = await agentSpeak('scout', {
    tag: '提案', json: true, limit: 160, note: '正在采风，写素材卡…', node: 'sources',
    user: projCtx() + '\n' + seedBlock() + '\n\n【选题会留下的采风切口】\n' + cutsText +
      '\n\n【你的任务｜采风·素材卡】\n闻汐，带着定下来的选题去把这本书的「地方感」采回来：给出 6–8 张能直接给小说道具、场景、行当质感的素材卡。每条字段：\n- type：newspaper / magazine / book / web / forum / novel / film / gazetteer / internal / other\n- title：具体的标题或条目名（别写「某某资料」）\n- creator：作者或机构（不确定写「待考」）\n- year：年份（不确定写「待考」）\n- summary：60–100 字摘要\n- quote：一句可直接放进正文的细节或引文（≤60 字；没把握就留空字符串）\n- credibility：1–5\n- privacy：green / amber / red（涉及真实私人隐私的标 red 或干脆别收）\n- rights：cite-only / licensed / public-domain / inspiration-only / forbidden\n- tags：2–4 个标签\n- need_verify：true/false\n铁律：你只能凭训练知识采风，不能上网，所以不要编造精确页码、网址、DOI、精确统计数字；宁可写「待考」并标 need_verify=true。发言里先说两句你最得意的细节和最没把握的一条，再输出 <data>：\n{"cards":[{"type":"","title":"","creator":"","year":"","summary":"","quote":"","credibility":4,"privacy":"green","rights":"cite-only","tags":[""],"need_verify":false}],"verify_notes":["待作者核实的事项"]}'
  });
  var cards = arr(m.data && m.data.cards).slice(0, 8);
  st.scoutNotes = arr(m.data && m.data.verify_notes).map(s).slice(0, 6);
  var added = await addScoutSources(cards);
  st.sourceAdded = (st.sourceAdded || 0) + added;
  await pushEvent('scout', '采风入库：' + added + ' 张素材卡已进资料库' + (st.scoutNotes.length ? '，另记下 ' + st.scoutNotes.length + ' 条待核实事项' : '') + '。', { tag: '交稿', action: { kind: 'sources', label: '去采风页看卡片' } });
  refreshActiveTab();
}
async function stepSparks() {
  var m = await agentSpeak('muse', {
    tag: '提案', json: true, limit: 170, note: '正在从素材里找火花…', node: 'spark:0', temperature: 0.95,
    user: projCtx() + '\n' + seedBlock() + '\n\n【闻汐采回的素材卡】\n' + sourcesBrief() + '\n\n【前面的话】\n' + transcript(4) +
      '\n\n【你的任务｜灵感碰撞·火花】\n星野，看完闻汐的素材，交出三颗「火花」（一个意象 / 一个母题 / 一个能把人钉在座位上的反转）：每颗要说清从哪条素材长出来（写编号或标题）、准备种在全书的哪个位置（贯穿 / 开头 / 中段 / 结尾）、为什么值得保留。再贡献 2 个反直觉的点子（避开常见套路，具体到能演成一场戏）。发言里先对闻汐的素材说两句（哪张点燃了你、哪张太正经），再输出 <data>，schema：\n{"sparks":[{"image":"核心意象（8–16字）","motif":"它代表什么母题","from":"来自哪条素材（编号或标题）","where":"贯穿/开头/中段/结尾","why":"为什么值得种进小说"}],"twists":["反直觉点子1","反直觉点子2"]}'
  });
  S.studio.sparks = arr(m.data && m.data.sparks).slice(0, 4);
  S.studio.twists = arr(m.data && m.data.twists).map(s).slice(0, 3);
  if (!S.studio.sparks.length) S.studio.sparks = [{ image: '故事种子里最反常的那一点', motif: '待定', from: '种子', where: '贯穿', why: '' }];
  refreshActiveTab();
}
async function stepDebate() {
  // 1) 白露泼冷水
  var m1 = await agentSpeak('critic', {
    tag: '质疑', limit: 160, note: '正在给素材和火花泼冷水…', node: 'spark:0',
    user: projCtx() + '\n' + seedBlock() + '\n\n【闻汐的素材】\n' + sourcesBrief() + '\n\n【星野的火花】\n' + sparksText() + '\n【反转点子】\n' + twistsText() +
      '\n\n【前面的话】\n' + transcript(6, { maxLen: 260 }) +
      '\n\n【你的任务】\n白露，给闻汐和星野泼点冷水：哪些素材像二手货、不可核实、或碰了真实隐私/法律红线（点名具体卡），哪些火花是陈词滥调或跟故事核不贴？哪条你真觉得能用？说 110–170 字，直接对闻汐和星野说，必须具体点名。只发言，不输出 JSON。'
  });
  var criticSpeech = m1.content;
  // 2) 闻汐回应
  var m2 = await agentSpeak('scout', {
    tag: '回应', limit: 110, note: '正在回应白露…', node: 'sources',
    user: projCtx() + '\n' + seedBlock() + '\n\n【白露的质疑】\n' + criticSpeech + '\n\n【前面的话】\n' + transcript(4, { maxLen: 260 }) +
      '\n\n【你的任务】\n闻汐，白露在挑你的刺。别急着全认，也别嘴硬：哪些你认账并当场降级为「待考」（不再当事实用），哪些你有把握并说清理由（行业常识、器物用法、地方俗语），哪条愿意换一个更稳的替代说法？70–110 字，直接回应白露。只发言，不输出 JSON。'
  });
  S.studio.debate = [{ sp: 'critic', text: criticSpeech }, { sp: 'scout', text: m2.content }];
  // 3) 沈砚说怎么写成戏
  var m3 = await agentSpeak('author', {
    tag: '附议', limit: 150, note: '正在想这些怎么变成戏…', node: 'bible',
    user: projCtx() + '\n' + seedBlock() + '\n\n【素材】\n' + sourcesBrief() + '\n\n【火花与反转】\n' + sparksText() + '\n' + twistsText() +
      '\n\n【前面的话】\n' + transcript(7, { maxLen: 240 }) +
      '\n\n【你的任务】\n沈砚，素材和火花都摆桌上了。说 2–3 个你打算怎么用进小说的具体场景（地点＋人＋要发生的事，各 1–2 句）；再明确说哪些素材你坚决不用（不服务于故事就舍）。90–150 字，直接说。只发言，不输出 JSON。'
  });
  S.studio.authorScenes = m3.content;
  refreshActiveTab();
}

/* ==========================================================================
   第三幕 · 创作圣经
   ========================================================================== */
async function stepBible() {
  var N = chapterCount(); var b = S.project.brief || {};
  var m = await agentSpeak('editor', {
    tag: '裁决', json: true, limit: 150, note: '正在收束创作圣经…', node: 'bible',
    user: projCtx() + '\n' + seedBlock() + '\n\n【素材（编号沿用）】\n' + sourcesBrief() + '\n\n【火花与反转】\n' + sparksText() + '\n' + twistsText() +
      '\n\n【会上讨论摘要】\n' + transcript(8, { maxLen: 220 }) +
      '\n\n【你的任务｜创作圣经】\n墨衡，把这场会收束成《创作圣经》，接下来所有章节都按它写。先用总编口吻定调（70–120 字，直接对全组说：这本书写什么、守什么、躲什么），再输出 <data>，schema：\n{"bible":{"theme":"一句话主题","tone":"调性（语气与节奏，30字内）","chapters":[{"no":1,"title":"章节标题","purpose":"这一章要完成什么（情节与人物推进）","hook":"章末钩子","pov":"视角人物"}],"characters":[{"name":"","role":"在故事里的位置","want":"想要什么","secret":"藏着什么","voice":"说话方式/口头禅","arc":"从哪走到哪"}],"rules":["世界规则或叙事规则1","规则2","规则3"],"motifs":["意象/母题1","意象/母题2"],"avoid":["必须避开的坑1","坑2","坑3"]}}\n要求：chapters 恰好 ' + N + ' 章，no 从 1 到 ' + N + '；章节之间层层递进、每章都有钩子；characters 3–5 个，姓名要有辨识度，别用「林深 / 苏晚」这类烂大街的名字；章节标题要像小说，不要「开端 / 发展 / 高潮」。'
  });
  var bible = normalizeBible(m.data && m.data.bible, b);
  if (bible.theme && !bible.characters.length) bible.characters = [{ name: '主角', role: '故事中心', want: '', secret: '', voice: '', arc: '' }];
  S.studio.bible = bible;
  await saveBibleDocs();
  await pushEvent('editor', '《创作圣经》定稿：' + N + ' 章章程 · ' + bible.characters.length + ' 个人物 · ' + (bible.rules || []).length + ' 条规则。接下来按它逐章写。', { tag: '裁决', action: { kind: 'canvas', label: '在画布上看圣经' } });
  refreshActiveTab();
}

/* ==========================================================================
   第四幕 · 逐章写作（交稿 → 责编批注 → 改稿 → 验收 → 润色）
   ========================================================================== */
async function stepChapterDraft(no) {
  var ch = chapterInfo(no); var plan = planOf(no); var W = targetWords();
  var user = projCtx() + '\n' + seedBlock() + '\n\n' + bibleBlock() +
    '\n\n【前情（接住它）】\n' + priorBlock(no) +
    '\n\n【可用素材（只取质感与细节，禁止大段照抄；真实人物隐私与标 red 的细节一律不用）】\n' + sourcesBrief() +
    '\n\n【你的任务｜写第 ' + no + ' 章正文】\n沈砚，动笔写第 ' + no + ' 章《' + ch.title + '》。\n本章要完成：' + (plan.purpose || '推进主线，让人物做一个回不了头的选择') +
    '\n章末钩子：' + (plan.hook || '留下一个让读者想翻下一章的悬念') + '\n视角人物：' + (plan.pov || '选最适合这一章的') +
    '\n目标约 ' + W + ' 字。第一段就要把人按进场景里；让读者看见，别让作者解释。只输出完整本章正文（Markdown，第一行「## 第' + no + '章 ' + ch.title + '」）。';
  var content = await agentWriteChapter('author', no, { title: ch.title, note: '正在写第 ' + no + ' 章初稿…', targetWords: W, user: user });
  ch.content = content; ch.words = wordCount(content); ch.stage = 'drafted';
  await saveChapterDoc(no, ch, '主笔初稿', '沈砚');
  await pushEvent('author', '交稿：第 ' + no + ' 章《' + ch.title + '》，' + fmtNum(ch.words) + ' 字。白露，该你挑刺了。', { tag: '交稿', action: { kind: 'chapter', no: no, label: '在书稿中查看' } });
  refreshActiveTab();
}
async function stepChapterReview(no) {
  var ch = chapterInfo(no);
  var m = await agentSpeak('critic', {
    tag: '批注', json: true, limit: 160, note: '正在读第 ' + no + ' 章并挑刺…', node: 'ch:' + no,
    user: projCtx() + '\n' + seedBlock() + '\n\n' + bibleBlock() + '\n\n【第 ' + no + ' 章 主笔初稿】\n' + ch.content +
      '\n\n【你的任务｜责编审读】\n白露，读完沈砚交来的第 ' + no + ' 章《' + ch.title + '》，按责编标准挑刺（不是夸夸群）。先给本章打分（严格：平庸 72–80，能改 80–86，真正好 87–93）。找 2–3 个最需要改的地方：引用原文短句（或指明段落）＋说清为什么是问题＋给出具体改法（删哪段 / 补哪场戏 / 把哪句独白改成什么动作）。也诚实指出本章最亮、最该守住的地方。\n发言 110–160 字，直接对沈砚说；然后输出 <data>，schema：\n{"score":84,"bright":"本章最亮的一处（可引用原句）","issues":[{"quote":"原文短句","problem":"为什么是问题","fix":"具体怎么改"}],"must_fix":"最关键的 1 条"}'
  });
  var rv = normalizeChapterReview(m.data, ch); rv.verdictSpeech = m.content;
  S.studio.reviews.chapter[no] = rv; ch.score = rv.score; ch.stage = 'reviewed';
  await saveReviewDoc(no, rv);
  refreshActiveTab();
}
async function stepChapterRevise(no) {
  var ch = chapterInfo(no); var rv = S.studio.reviews.chapter[no] || {}; var W = targetWords();
  var issuesText = (rv.issues || []).map(function (it, i) {
    return (i + 1) + '. ' + (it.quote ? '原文“' + it.quote + '” ' : '') + '问题：' + (it.problem || '') + ' 改法：' + (it.fix || '');
  }).join('\n');
  var user = projCtx() + '\n' + seedBlock() + '\n\n' + bibleBlock() +
    '\n\n【责编白露的审读意见】\n本章评分：' + (rv.score != null ? rv.score : '—') + '\n最亮的地方（必须守住，别改没了）：' + (rv.bright || '—') +
    '\n必改：' + (rv.must_fix || '—') + '\n逐条问题：\n' + (issuesText || '（无）') +
    '\n\n【原稿】\n' + ch.content +
    '\n\n【你的任务｜修订】\n沈砚，按白露的意见把第 ' + no + ' 章重写一遍：必须解决必改项，其他问题能对上号的也一起改；不要只做词句微调，该补的戏补上、该删的水删掉；保留原稿最亮的地方。只输出修订后的完整本章正文（Markdown：第一行「## 第' + no + '章 ' + ch.title + '」），约 ' + W + ' 字；不要输出修改说明、不要输出 JSON。';
  var content = await agentWriteChapter('author', no, { title: ch.title, note: '正在按白露的意见改第 ' + no + ' 章…', targetWords: W, user: user, temperature: 0.75 });
  ch.content = content; ch.words = wordCount(content); ch.stage = 'revised';
  await saveChapterDoc(no, ch, '按责编意见改稿', '沈砚（改稿）');
  await pushEvent('author', '改稿完成：第 ' + no + ' 章《' + ch.title + '》，' + fmtNum(ch.words) + ' 字。白露，你再验一遍。', { tag: '交稿', action: { kind: 'chapter', no: no, label: '对比初稿与改稿' } });
  refreshActiveTab();
}
async function stepChapterVerdict(no) {
  var ch = chapterInfo(no); var rv = S.studio.reviews.chapter[no] || {};
  var m = await agentSpeak('critic', {
    tag: '批注', limit: 100, note: '正在验收第 ' + no + ' 章改稿…', node: 'ch:' + no,
    user: projCtx() + '\n' + seedBlock() + '\n\n【你上一轮的意见】\n必改：' + (rv.must_fix || '—') + '\n最亮的：' + (rv.bright || '—') +
      '\n\n【沈砚改后的第 ' + no + ' 章《' + ch.title + '》】\n' + ch.content +
      '\n\n【你的任务】\n白露，对比你上一轮的必改项：改到位了吗？哪里改得比你想的好，还剩什么小毛病值得苏辞润色时顺手清掉（最多两点，要具体）？70–100 字，直接对沈砚和苏辞说。只发言，不输出 JSON。'
  });
  rv.verdict = m.content;
  await saveStudio();
}
async function stepChapterPolish(no) {
  var ch = chapterInfo(no); var rv = S.studio.reviews.chapter[no] || {}; var W = targetWords();
  var user = projCtx() + '\n' + seedBlock() + '\n\n' + bibleBlock() +
    '\n\n【白露验收后留下的提醒】\n' + (rv.verdict || '（无）') +
    '\n\n【待润色的第 ' + no + ' 章】\n' + ch.content +
    '\n\n【你的任务｜润色统稿】\n苏辞，在不改情节走向、不删对白、不增删场景的前提下做文字润色：修节奏、去翻译腔与网文套话、清掉重复的形容词和 AI 腔比喻、统一叙述视角；把开头第一句磨得抓人，最后一句留有余味。只输出润色后的完整本章正文（Markdown，第一行「## 第' + no + '章 ' + ch.title + '」），约 ' + W + ' 字；不输出修改说明。';
  var content = await agentWriteChapter('polisher', no, { title: ch.title, note: '正在润色第 ' + no + ' 章…', targetWords: W, user: user, temperature: 0.55 });
  ch.content = content; ch.words = wordCount(content); ch.stage = 'polished';
  var ver = await saveChapterDoc(no, ch, '润色统稿', '苏辞');
  await pushEvent('polisher', '润色完成：第 ' + no + ' 章《' + ch.title + '》定稿 v' + ver + '，' + fmtNum(ch.words) + ' 字。', { tag: '润色', action: { kind: 'chapter', no: no, label: '读润色稿' } });
  refreshActiveTab();
}
async function updateProgressAfterChapter(no) {
  var total = 0; var N = chapterCount();
  for (var i = 1; i <= N; i++) { var c = (S.studio.chapters && S.studio.chapters[i]) || {}; total += (Number(c.words) || wordCount(c.content || '')); }
  S.project.words = total;
  var m = Object.assign({}, S.project.metrics || {}, { chapters_done: no });
  S.project.metrics = m;
  try { await IWCloud.db.updateProject(S.pid, { words: total, metrics: m }); } catch (e) { /* ignore */ }
}

/* ==========================================================================
   第五幕 · 会审与改稿
   ========================================================================== */
async function stepFinalCritic() {
  var full = fullManuscriptText();
  var m = await agentSpeak('critic', {
    tag: '批注', json: true, limit: 180, note: '正在终审全书…', node: 'review',
    user: projCtx() + '\n' + seedBlock() + '\n\n' + bibleBlock() + '\n\n【全书定稿（各章经主笔改稿与苏辞润色）】\n' + full +
      '\n\n【你的任务｜终审会·责编总评】\n白露，通读全书，给出终审评分（六维各 0–100，严格：平庸 72–80，能改 80–86，好稿 87–93）：结构、人物、语言、张力、原创、克制；综合分取六维平均（四舍五入到 0.1）。指出全书最亮的一句原文，以及 2–3 处「若还有时间最该再改」的地方（具体到章节与句子）。先发言 120–170 字（对全组说，点名回应至少两位同事），再输出 <data>，schema：\n{"scores":{"结构":84,"人物":83,"语言":85,"张力":82,"原创":84,"克制":86},"score":84.0,"verdict":"总体判断，40字内","best_line":"全书最亮的一句原文","top_issues":[{"quote":"原文短句或章节","problem":"问题","fix":"改法"}]}'
  });
  var d = m.data || {}; var keys = ['结构', '人物', '语言', '张力', '原创', '克制']; var sc = {};
  keys.forEach(function (k) { var v = Number((d.scores || {})[k]); sc[k] = isFinite(v) && v > 0 ? Math.max(0, Math.min(100, Math.round(v))) : 80; });
  var avg = Math.round(keys.reduce(function (a, k) { return a + sc[k]; }, 0) / keys.length * 10) / 10;
  var score = Number(d.score); if (!isFinite(score) || Math.abs(score - avg) > 6) score = avg; score = Math.round(score * 10) / 10;
  S.studio.reviews.final = S.studio.reviews.final || { muse: {}, scout: {}, editor: {} };
  S.studio.reviews.final.critic = { scores: sc, score: score, verdict: s(d.verdict), best_line: s(d.best_line), top_issues: arr(d.top_issues).map(normIssue).slice(0, 3), speech: m.content };
  S.studio.reviews.final.chapter = S.studio.reviews.chapter;
  refreshActiveTab();
}
async function stepFinalMuse() {
  var full = fullManuscriptText(); var fr = S.studio.reviews.final = S.studio.reviews.final || {};
  var m = await agentSpeak('muse', {
    tag: '附议', json: true, limit: 140, note: '正在找这本书的灵魂…', node: 'review', temperature: 0.85,
    user: projCtx() + '\n' + seedBlock() + '\n\n【全书定稿】\n' + full +
      '\n\n【你的任务｜终审会·灵感师视角】\n星野，别管错别字，只回答一个问题：这本书有没有灵魂、有没有让人想转述给朋友的段落？给原创性/惊喜度打分 0–100；指出全书最让你坐直的一处（引用原文或指明章节）；再诚实说一个遗憾：哪一章本来可以更野、更不客气，怎么改。先发言 100–150 字，再输出 <data>，schema：\n{"originality":85,"delight":"最让你坐直的地方（引用原文）","regret":"最遗憾的一处与更野的改法"}'
  });
  var d = m.data || {}; var o = Number(d.originality); if (!isFinite(o) || !o) o = 82; o = Math.max(0, Math.min(100, Math.round(o)));
  fr.muse = { originality: o, delight: s(d.delight), regret: s(d.regret), speech: m.content };
  refreshActiveTab();
}
async function stepFinalScout() {
  var full = fullManuscriptText(); var fr = S.studio.reviews.final = S.studio.reviews.final || {};
  var m = await agentSpeak('scout', {
    tag: '附议', json: true, limit: 140, note: '正在核查事实与素材…', node: 'review',
    user: projCtx() + '\n' + seedBlock() + '\n\n【全书定稿】\n' + full + '\n\n【资料库】\n' + sourcesBrief() +
      '\n\n【你的任务｜终审会·采风核查】\n闻汐，检查书稿里的地方、行当、器物、年代与风俗细节有没有硬伤；有没有把真实人物隐私或需授权的内容写进正文；有没有该注明来源却没注明的大段直接引文。给出风险等级（低 / 中 / 高），列出需作者核实的具体点（最多 4 条），以及被误用或越界的素材（最多 3 条）。没有就说没有，给空数组与低风险。先发言 90–140 字，再输出 <data>，schema：\n{"risk":"低","unverified":["具体细节：为什么需核实"],"misused":["哪条素材/哪处使用有问题"]}'
  });
  var d = m.data || {}; var risk = ['低', '中', '高'].indexOf(s(d.risk)) >= 0 ? s(d.risk) : '低';
  fr.scout = { risk: risk, unverified: arr(d.unverified).map(s).slice(0, 5), misused: arr(d.misused).map(s).slice(0, 4), speech: m.content };
  refreshActiveTab();
}
async function stepFinalAuthor() {
  var fr = S.studio.reviews.final || {};
  var m = await agentSpeak('author', {
    tag: '回应', limit: 140, note: '正在回应会审意见…', node: 'review',
    user: projCtx() + '\n' + seedBlock() +
      '\n\n【终审会上的意见】\n白露（责编，' + ((fr.critic && fr.critic.score) || '—') + ' 分）：' + ((fr.critic && fr.critic.verdict) || '') + '\n' +
      ((fr.critic && fr.critic.top_issues || []).map(function (it, i) { return '  ' + (i + 1) + '. ' + (it.problem || ''); }).join('\n')) +
      '\n星野（灵感师）：' + ((fr.muse && fr.muse.regret) || '') + '\n闻汐（采风员，风险 ' + ((fr.scout && fr.scout.risk) || '—') + '）：' + ((fr.scout && (fr.scout.unverified || []).join('；')) || '无') +
      '\n\n【前面的话】\n' + transcript(6, { maxLen: 260 }) +
      '\n\n【你的任务】\n沈砚，听了三位同事的终审意见，你认哪些、对哪些有不同看法？如果还要再改，你会先动哪一处？90–140 字，直接回应他们。只发言，不输出 JSON。'
  });
  fr.author = { speech: m.content };
  refreshActiveTab();
}
async function stepFinalDecision() {
  var fr = S.studio.reviews.final || {}; var st = S.studio; var b = S.project.brief || {};
  if (b.mode === 'manual') {
    var opt = await decide({
      key: 'final', title: '这本书现在付印，还是退回主笔再改一轮？',
      desc: '责编终评 ' + ((fr.critic && fr.critic.score) || '—') + ' 分 · 灵感师原创 ' + ((fr.muse && fr.muse.originality) || '—') + ' · 采风核查风险 ' + ((fr.scout && fr.scout.risk) || '—'),
      options: [
        { value: 'print', label: '按现稿付印', detail: '把现在的定稿装帧成书，不再折腾' },
        { value: 'revise', label: '退回主笔再改一轮', detail: '主笔按会审意见把每一章再修一遍（约 ' + chapterCount() + ' 次模型调用）' }
      ]
    });
    st.userFinalChoice = opt ? String(opt.value) : 'print';
    st.needRevision = st.userFinalChoice === 'revise';
    if (st.needRevision) await pushEvent('editor', '写作者拍板：退回主笔再改一轮。沈砚，按会审意见逐章再过一遍。', { tag: '裁决' });
    else await pushEvent('editor', '写作者拍板：按现稿付印。墨衡，写编辑手记吧。', { tag: '裁决' });
  } else {
    var m = await agentSpeak('editor', {
      tag: '裁决', json: true, limit: 160, note: '正在终审定调…', node: 'review',
      user: projCtx() + '\n' + seedBlock() +
        '\n\n【责编终评】' + ((fr.critic && fr.critic.score) || '—') + ' 分 · ' + ((fr.critic && fr.critic.verdict) || '') + '\n最亮的一句：' + ((fr.critic && fr.critic.best_line) || '—') +
        '\n【灵感师】原创 ' + ((fr.muse && fr.muse.originality) || '—') + '，遗憾：' + ((fr.muse && fr.muse.regret) || '—') +
        '\n【采风核查】风险 ' + ((fr.scout && fr.scout.risk) || '—') + '，需核实：' + ((fr.scout && (fr.scout.unverified || []).join('；')) || '无') +
        '\n【主笔回应】' + ((fr.author && fr.author.speech) || '') + '\n\n【你的任务｜终审拍板】\n墨衡，该你定调了：这本书现在能不能付印？若责编评分 ≥ 80 且没有严重事实风险，通常准予付印；否则让主笔针对最要命的一两处再做一轮修订（pass=false）。先用总编口吻发言 90–140 字（回应团队、说清理由），再输出 <data>，schema：\n{"pass":true,"verdict":"准予付印","editor_note":"编辑手记，80–140字，写给读者：这本书写的是什么、最值得看哪一处、还有什么遗憾","blurb":"腰封推荐语，25–45字，有钩子不吹牛，不写震撼/史诗这类大词"}'
    });
    var ed = normalizeEditor(m.data, m.content);
    ed.pass = !(m.data && m.data.pass === false);
    ed.verdict = ed.verdict || (ed.pass ? '准予付印' : '退回修订');
    fr.editor = ed;
    st.editorNote = ed.editor_note || ''; st.blurb = ed.blurb || '';
    st.needRevision = !ed.pass;
    (st.decisions || (st.decisions = [])).push({ key: 'final', title: '付印与否（总编拍板）', value: ed.pass ? 'print' : 'revise', answerLabel: ed.pass ? '准予付印' : '退回主笔再改一轮', chosenReason: ed.verdict || '', at: new Date().toISOString() });
    await saveStudio();
    if (ed.pass) await pushEvent('editor', '总编定调：准予付印。' + (ed.editor_note || ''), { tag: '裁决' });
    else await pushEvent('editor', '总编定调：还差一口气，退回主笔再改一轮。（' + ed.verdict + '）', { tag: '裁决' });
    refreshActiveTab();
  }
}
async function stepRevisionPass() {
  var fr = S.studio.reviews.final || {}; var st = S.studio; var N = chapterCount();
  var issues = (fr.critic && fr.critic.top_issues) || [];
  var issuesText = issues.map(function (it, i) {
    return (i + 1) + '. ' + (it.quote ? '原文“' + it.quote + '” ' : '') + '问题：' + (it.problem || '') + ' 改法：' + (it.fix || '');
  }).join('\n') || ('总体意见：' + ((fr.critic && fr.critic.verdict) || '把最弱的地方补强'));
  for (var no = 1; no <= N; no++) {
    if (st.done['revpass' + no]) continue;
    var ch = chapterInfo(no); if (!ch.content) continue;
    var W = targetWords();
    var user = projCtx() + '\n' + seedBlock() + '\n\n' + bibleBlock() +
      '\n\n【会审最该改的几处（能对上号才改，对不上不要乱改）】\n' + issuesText +
      '\n\n【待修订的第 ' + no + ' 章】\n' + ch.content +
      '\n\n【你的任务｜终审修订】\n沈砚，结合会审意见把第 ' + no + ' 章再修一遍：保留全章最亮的地方，落实能对上号的问题。只输出修订后的完整本章正文（Markdown，第一行「## 第' + no + '章 ' + ch.title + '」），约 ' + W + ' 字，不输出修改说明。';
    var content = await agentWriteChapter('author', no, { title: ch.title, note: '正在终审修订第 ' + no + ' 章…', targetWords: W, user: user, temperature: 0.75 });
    ch.content = content; ch.words = wordCount(content); ch.stage = 'revised';
    var ver = await saveChapterDoc(no, ch, '终审修订', '沈砚');
    st.done['revpass' + no] = true; await saveStudio();
    await pushEvent('author', '终审修订完成：第 ' + no + ' 章《' + ch.title + '》，' + fmtNum(ch.words) + ' 字（v' + ver + '）。', { tag: '交稿', action: { kind: 'chapter', no: no, label: '看修订稿' } });
    refreshActiveTab();
  }
}
async function stepFinalEditor() {
  var fr = S.studio.reviews.final || {}; var st = S.studio; var b = S.project.brief || {};
  if (b.mode === 'manual') {
    var choice = st.userFinalChoice === 'revise' ? '写作者拍板：退回主笔再改一轮，主笔已完成一轮终审修订。' : '写作者拍板：按现稿付印。';
    var m = await agentSpeak('editor', {
      tag: '裁决', json: true, limit: 140, note: '正在终审定调、写编辑手记…', node: 'final',
      user: projCtx() + '\n' + seedBlock() +
        '\n\n【责编终评】' + ((fr.critic && fr.critic.score) || '—') + ' 分 · ' + ((fr.critic && fr.critic.verdict) || '') +
        '\n【灵感师】原创 ' + ((fr.muse && fr.muse.originality) || '—') + '，遗憾：' + ((fr.muse && fr.muse.regret) || '—') +
        '\n【采风核查】风险 ' + ((fr.scout && fr.scout.risk) || '—') + '\n【主笔回应】' + ((fr.author && fr.author.speech) || '') +
        '\n\n【写作者的决定】' + choice +
        '\n\n【你的任务｜终审定调】\n墨衡，尊重写作者的决定，为这本书写：一句终审判断（verdict）、一段写给读者的编辑手记（editor_note，80–140 字：这本书写的是什么、最值得看哪一处、还有什么遗憾）、一句腰封推荐语（blurb，25–45 字，有钩子不吹牛，不写「震撼」「史诗」这类大词）。先发言 60–100 字收束全书，再输出 <data>，schema：\n{"verdict":"准予付印","editor_note":"","blurb":""}'
    });
    var ed = normalizeEditor(m.data, m.content); ed.pass = true;
    fr.editor = ed;
    st.editorNote = ed.editor_note || ''; st.blurb = ed.blurb || '';
    await saveStudio();
    await pushEvent('editor', '总编定调：' + ed.verdict + '。' + (ed.editor_note || ''), { tag: '裁决' });
    await saveFinalReviewDoc();
    refreshActiveTab();
    return;
  }
  if (st.needRevision === false && fr.editor && fr.editor.editor_note) {
    st.editorNote = fr.editor.editor_note || st.editorNote || ''; st.blurb = fr.editor.blurb || st.blurb || '';
    await saveStudio();
    await saveFinalReviewDoc(); return;
  }
  // 自动导播且被总编退回：修订后再定一次调
  if (st.done.revisePass) {
    var m2 = await agentSpeak('editor', {
      tag: '裁决', json: true, limit: 120, note: '修订后再次定调…', node: 'final',
      user: projCtx() + '\n' + seedBlock() +
        '\n\n【主笔已完成一轮终审修订】\n【责编终评】' + ((fr.critic && fr.critic.score) || '—') + ' 分 · ' + ((fr.critic && fr.critic.verdict) || '') +
        '\n【灵感师】遗憾：' + ((fr.muse && fr.muse.regret) || '—') + '\n【上一版编辑手记】' + ((fr.editor && fr.editor.editor_note) || '') +
        '\n\n【你的任务】\n墨衡，修订做完了，再定一次调：判断（verdict）、更新后的编辑手记（80–140 字）、腰封推荐语（25–45 字）。先简短说 50–90 字，再输出 <data>，schema：\n{"pass":true,"verdict":"修订后准予付印","editor_note":"","blurb":""}'
    });
    var old = fr.editor || {}; var ed2 = normalizeEditor(m2.data, m2.content); ed2.pass = true;
    fr.editor = { pass: true, verdict: ed2.verdict || '修订后准予付印', editor_note: ed2.editor_note || old.editor_note || '', blurb: ed2.blurb || old.blurb || '', speech: m2.content };
    st.editorNote = fr.editor.editor_note || ''; st.blurb = fr.editor.blurb || '';
    (st.decisions || (st.decisions = [])).push({ key: 'final2', title: '修订后终审', value: 'print', answerLabel: fr.editor.verdict, chosenReason: '', at: new Date().toISOString() });
    await saveStudio();
    await pushEvent('editor', '总编再定调：' + fr.editor.verdict + '。' + (fr.editor.editor_note || ''), { tag: '裁决' });
  }
  await saveFinalReviewDoc();
  refreshActiveTab();
}

/* ==========================================================================
   第六幕 · 付印：编译成书 + 确定性合规核验
   ========================================================================== */
function labelTextFor() {
  var ch = (S.settings && S.settings.label_channel) || 'default';
  if (ch === 'public_account') return '本文由 AI 辅助生成，已经人工审阅校对。';
  if (ch === 'internal') return '（内部资料）本稿含 AI 辅助生成内容。';
  return '（AI 辅助生成）本书由 InkWeave 合笔编辑部协助完成，人物与情节为虚构，事实与引文请以原始来源为准。';
}
function compileBook(labelText) {
  var st = S.studio, p = S.project, b = p.brief || {};
  var N = chapterCount(); var totalWords = 0; var toc = [];
  for (var no = 1; no <= N; no++) {
    var ch = (st.chapters && st.chapters[no]) || {};
    totalWords += Number(ch.words) || wordCount(ch.content || '');
    toc.push('- 第 ' + no + ' 章　' + (ch.title || planOf(no).title || ''));
  }
  var md = '# ' + (p.title || '未命名') + '\n\n';
  if (st.blurb) md += '> ' + st.blurb + '\n\n';
  md += '**类型**：' + (b.genre || '小说') + ' ｜ **篇章**：' + N + ' 章 ｜ **字数**：约 ' + fmtNum(totalWords) + ' 字\n\n';
  md += '**署名**：' + ((S.settings && S.settings.pen_name) || '合笔工坊') + '\n\n';
  if (st.bible && st.bible.theme) md += '**主题**：' + st.bible.theme + '\n\n';
  md += '---\n\n## 目录\n\n' + toc.join('\n') + '\n\n---\n\n';
  if (st.editorNote) md += '## 编辑手记\n\n' + st.editorNote + '\n\n---\n\n';
  for (var i = 1; i <= N; i++) {
    var c = (st.chapters && st.chapters[i]) || {};
    md += (c.content || ('## 第' + i + '章 ' + (c.title || '') + '\n\n（本章缺失）')) + '\n\n---\n\n';
  }
  md += '## 采风手记与素材致谢\n\n';
  if ((S.sources || []).length) {
    md += S.sources.map(function (x, i) {
      if (x.privacy === 'red') return '- [' + (i + 1) + '] （一条保密素材，未进入正文，此处略）';
      var tags = (x.tags_json && x.tags_json.tags) || [];
      var nv = !!(x.tags_json && (x.tags_json.need_verify || tags.indexOf('待核实') >= 0));
      return '- [' + (i + 1) + '] 《' + (x.title || '') + '》' + (x.creator && x.creator !== '待考' ? ' — ' + x.creator : '') + (x.year && x.year !== '待考' ? '（' + x.year + '）' : '') +
        ' · ' + (TYPE_LABEL[x.source_type] || '资料') + ' · 可信度 C' + (Number(x.credibility) || 3) + (nv ? ' · 待作者核实' : '') + (x.origin === 'agent-scout' ? ' · 闻汐采风' : ' · 作者提供');
    }).join('\n');
  } else md += '（本书未使用外部采风素材，纯属虚构。）';
  var notes = (st.scoutNotes || []).concat((st.reviews.final && st.reviews.final.scout && st.reviews.final.scout.unverified) || []);
  if (notes.length) {
    var uniq = []; notes.forEach(function (n) { n = s(n).trim(); if (n && uniq.indexOf(n) < 0) uniq.push(n); });
    md += '\n\n### 待作者核实的事项\n\n' + uniq.slice(0, 8).map(function (n) { return '- ' + n; }).join('\n');
  }
  md += '\n\n---\n\n*' + labelText + '*\n';
  return md;
}
function complianceChecks(finalMd, labelText) {
  var st = S.studio, b = S.project.brief || {}; var N = chapterCount(); var checks = [];
  var wc = wordCount(finalMd || '');
  // H1 AI 标识
  var hasLabel = !!(labelText && finalMd.indexOf(labelText) >= 0 && /AI/.test(labelText));
  checks.push({ id: 'ai_label', name: 'AI 生成标识', passed: hasLabel, detail: hasLabel ? '终稿末尾含渠道对应的 AI 生成标识：' + labelText : '终稿缺少 AI 生成标识，请检查标识渠道设置' });
  // H2 字数
  var targetTotal = N * targetWords(); var minWords = Math.round(targetTotal * 0.55);
  var w1 = wc >= minWords;
  checks.push({ id: 'word_count', name: '篇幅达标', passed: w1, detail: '成书 ' + fmtNum(wc) + ' 字（含说明文字）；计划 ' + N + ' 章 × 约 ' + targetWords() + ' 字，最低期望 ' + fmtNum(minWords) + ' 字' });
  // H3 章节齐全
  var missing = [];
  for (var i = 1; i <= N; i++) { var c = (st.chapters && st.chapters[i]) || {}; if (!c.content || wordCount(c.content) < 120) missing.push('第' + i + '章'); }
  checks.push({ id: 'chapters_complete', name: '章节齐全', passed: missing.length === 0, detail: missing.length ? ('缺章或内容过少：' + missing.join('、')) : (N + ' 章正文齐全，均有独立成篇的篇幅') });
  // H4 素材边界：禁用 / 保密 / 仅灵感的引文不得原样进正文
  var violated = [];
  (S.sources || []).forEach(function (x, idx) {
    var q = s(x.quote).trim();
    if (!q || q.length < 12) return;
    var problematic = x.privacy === 'red' || x.rights === 'forbidden' || x.rights === 'inspiration-only';
    if (problematic && finalMd.indexOf(q) >= 0) violated.push('[' + (idx + 1) + ']《' + (x.title || '') + '》引文被原样写入正文');
  });
  checks.push({ id: 'source_boundary', name: '素材边界', passed: violated.length === 0, detail: violated.length ? (violated.join('；') + '。请改写或删除后再付印') : '未发现把「禁用 / 保密 / 仅灵感」素材的引文原样搬进正文' });
  // 提示项（advisory）：不构成合规结论
  var fr = st.reviews.final || {};
  var muse = fr.muse || {}, scout = fr.scout || {}, critic = fr.critic || {};
  checks.push({ id: 'adv_originality', name: '原创与惊喜度', passed: true, advisory: true, detail: '灵感师评分 ' + (muse.originality != null ? muse.originality : '—') + ' / 100' + (muse.regret ? '；遗憾：' + muse.regret : '') });
  var unv = (scout.unverified || []).slice(0, 6);
  checks.push({ id: 'adv_facts', name: '待作者核实的事实', passed: true, advisory: true, detail: unv.length ? unv.join('；') : '采风员未标出需要核实的事实细节（不代表全部无误）' });
  checks.push({ id: 'adv_sources', name: '素材使用提醒', passed: true, advisory: true, detail: (scout.misused || []).length ? scout.misused.join('；') : '采风员未发现越界使用素材；成书附「采风手记」列出全部来源与可信度' });
  checks.push({ id: 'adv_sensitive', name: '敏感情节人工复核', passed: true, advisory: true, detail: '如正文涉及暴力、性、未成年人或其他敏感情节，请作者与编辑人工复核后再公开发布' });
  return checks;
}
async function stepDelivery() {
  var p = S.project, st = S.studio, b = p.brief || {};
  var labelText = labelTextFor();
  var finalMd = compileBook(labelText);
  var checks = complianceChecks(finalMd, labelText);
  var hard = checks.filter(function (c) { return !c.advisory; });
  var passed = hard.every(function (c) { return c.passed; });
  var wc = wordCount(finalMd);
  var prev = latestDoc('final'); var ver = (prev ? Number(prev.version) || 0 : 0) + 1;
  await IWCloud.db.addDocument({ project_id: S.pid, kind: 'final', title: p.title || '成书', content: finalMd, version: ver, words: wc, note: '编辑部付印终稿', author: '合笔工坊' });
  S.docs = (await IWCloud.db.listDocuments(S.pid)) || S.docs;
  var critic = (st.reviews.final && st.reviews.final.critic) || {};
  var metrics = Object.assign({}, p.metrics || {}, {
    score: Number(critic.score) || 0, scores: critic.scores || {}, originality: (st.reviews.final && st.reviews.final.muse && st.reviews.final.muse.originality) || 0,
    chapters: chapterCount(), chapters_done: chapterCount(), tokens: S.tokens || 0,
    compliance_checks: checks, compliance_passed: passed, revise_rounds: st.done.revisePass ? 1 : 0,
    references: (S.sources || []).slice(0, 20).map(function (x) { return x.title; })
  });
  st.checks = checks;
  var newStatus = passed ? 'done' : 'review';
  try { await IWCloud.db.updateProject(S.pid, { title: p.title, status: newStatus, words: wc, metrics: metrics }); } catch (e) { /* ignore */ }
  p.status = newStatus; p.words = wc; p.metrics = metrics;
  await saveStudio();
  await pushEvent('editor', '付印' + (passed ? '完成' : '暂缓（有硬检查未过，请复核）') + '：《' + (p.title || '') + '》共 ' + chapterCount() + ' 章 · 约 ' + fmtNum(wc) + ' 字 · 终稿 v' + ver + '。' + (passed ? '可以拿去读了。' : '硬检查还有未过项，请看「付印」页。'), { tag: '裁决', action: { kind: 'deliver', label: '查看成书' } });
  toast(passed ? '付印完成，成书已装帧' : '成书已生成，但有核验项待复核', passed ? 'ok' : '');
  refreshActiveTab();
}

/* ==========================================================================
   采风页「请闻汐再采一批」：会后的追加协作
   ========================================================================== */
async function scoutMore() {
  if (!S.project) return;
  if (S.running) { toast('编辑部正在开会，等这一轮结束再请闻汐', ''); return; }
  if (!IWCloud.available()) { toast('云服务未连接，无法调用 AI', 'bad'); return; }
  S.running = true; S.abort = new AbortController(); S.presence = {};
  renderProject();
  try {
    await ensureModels(); S.agentModels = computeAgentModels();
    var existing = (S.sources || []).slice(0, 20).map(function (x, i) { return '[' + (i + 1) + '] 《' + (x.title || '') + '》'; }).join('\n') || '（暂无）';
    var user = projCtx() + '\n' + (S.studio.seed ? '\n' + seedBlock() + '\n' : '\n') +
      '\n【已有素材（别重复）】\n' + existing +
      '\n\n【前面的话】\n' + transcript(6, { maxLen: 220 }) +
      '\n\n【你的任务｜再采一批】\n闻汐，写作者想让你就这个题材再去采风一次。请给出 3–4 张新的素材卡（不要跟已有素材重复）：要有具体的地点、行当、器物、俗语、职业细节，能直接给小说道具和场景质感。字段：type(newspaper/magazine/book/web/forum/novel/film/gazetteer/internal/other), title, creator, year, summary(60–100字), quote(≤60字，可直接进正文的细节；没把握留空), credibility(1–5), privacy(green/amber/red), rights(cite-only/licensed/public-domain/inspiration-only/forbidden), tags[], need_verify(true/false)。只能凭训练知识，不编页码网址；不确定标待考并标 need_verify=true。先发言两句你最想把哪张交给写作者，再输出 <data>：\n{"cards":[{"type":"","title":"","creator":"","year":"","summary":"","quote":"","credibility":4,"privacy":"green","rights":"cite-only","tags":[""],"need_verify":false}],"verify_notes":[""]}';
    var m = await agentSpeak('scout', { tag: '提案', json: true, limit: 150, note: '正在再采一批…', node: 'sources', user: user });
    var cards = arr(m.data && m.data.cards).slice(0, 4);
    var notes = arr(m.data && m.data.verify_notes).map(s);
    if (notes.length) S.studio.scoutNotes = (S.studio.scoutNotes || []).concat(notes).slice(-12);
    var added = await addScoutSources(cards);
    await saveStudio();
    await pushEvent('scout', '又采回 ' + cards.length + ' 张新卡片，' + added + ' 张已入库（编号续在资料库末尾）。标了「需核实」的细节请作者核对。', { tag: '交稿', action: { kind: 'sources', label: '看新卡片' } });
    toast('新增 ' + added + ' 张素材卡', 'ok');
  } catch (e) {
    if (!(e && e.name === 'AbortError')) { var info = IWCloud.llmErrorInfo(e); toast(info.title + '：' + info.message, 'bad'); }
  } finally {
    S.running = false; S.abort = null; S.presence = {};
    try { await loadProjectData(); } catch (e2) { /* ignore */ }
    if (S.project) renderProject();
  }
}
